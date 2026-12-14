"""Drive the real agentbridge CLI end to end against a throwaway sandbox.

The sandbox holds the catalog, the state directory, and every target home below
one fresh temporary root. The script refuses to apply if any resolved path or
planned destination falls outside that root, writes a JSON evidence summary to
the path given with --evidence, exits non-zero on any unexpected result, and
always removes the sandbox.

Run it with an interpreter that has the project dependencies, for example:

    uv run python .agents/skills/verify-bridge/scripts/verify_bridge.py --evidence /tmp/verify-bridge.json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[4]
SOURCE_ROOT = REPO_ROOT / "src"

CONFIG = """\
schema_version = 1

[bridge]
catalog = "catalog"
state_dir = "state"
link_mode = "copy"
components = ["skills", "instructions"]

[[targets]]
name = "sandbox-codex"
product = "codex"
platform = "auto"
user_home = "homes/codex"
surfaces = ["cli"]
enabled = true

[[targets]]
name = "sandbox-claude"
product = "claude-code"
platform = "auto"
user_home = "homes/claude"
surfaces = ["cli"]
enabled = true
"""

CATALOG_FILES = {
    "skills/demo/SKILL.md": "---\nname: demo\ndescription: Sandbox verification skill.\n---\n\n# Demo\n\nSay hi.\n",
    "instructions/demo-policy/claude-code/rules/demo.md": "# Demo rule\n\nBe concise.\n",
    "instructions/demo-policy/codex/AGENTS.md": "# Demo agents\n\nBe concise.\n",
}
EXTRA_SKILL = "---\nname: extra\ndescription: Second sandbox verification skill.\n---\n\n# Extra\n"
UNMANAGED_CONTENT = "user-owned content that Bridge must not overwrite\n"
DRIFT_LINE = "local edit after install\n"

# Resolves the loaded config with the source under test and reports every path it will touch.
PROBE = """\
import json, sys
import agent_config_bridge
from pathlib import Path
from agent_config_bridge.config import load_config
config = load_config(Path(sys.argv[1]))
paths = {"catalog": config.catalog, "state_dir": config.state_dir}
for target in config.targets:
    paths[f"{target.name}.user_home"] = target.user_home
    paths[f"{target.name}.config_home"] = target.config_home
    if target.executable is not None:
        paths[f"{target.name}.executable"] = target.executable
print(json.dumps({"module": agent_config_bridge.__file__, "paths": {k: str(v) for k, v in paths.items()}}))
"""


class VerificationError(Exception):
    """An observed result did not match its expectation."""


def _inside(path: str | Path, root: Path) -> bool:
    resolved = Path(path).resolve()
    return resolved == root or root in resolved.parents


def _environment(root: Path) -> dict[str, str]:
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in {"CODEX_HOME", "CLAUDE_CONFIG_DIR", "PYTHONHOME"} and not key.startswith("AGENTBRIDGE_")
    }
    fake_home = root / "fakehome"
    fake_home.mkdir(exist_ok=True)
    for key in ("HOME", "USERPROFILE"):
        environment[key] = str(fake_home)
    for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
        environment[key] = str(fake_home / key.lower())
    environment["PYTHONPATH"] = str(SOURCE_ROOT)
    return environment


class Sandbox:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.config = root / "bridge.toml"
        self.environment = _environment(root)
        self.steps: list[dict[str, Any]] = []

    def build(self) -> None:
        for relative, content in CATALOG_FILES.items():
            self.write(f"catalog/{relative}", content)
        for home in ("homes/codex", "homes/claude"):
            (self.root / home).mkdir(parents=True)
        self.config.write_text(CONFIG, encoding="utf-8")

    def write(self, relative: str, content: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def python(self, *argv: str) -> subprocess.CompletedProcess[str]:
        # -P keeps the sandbox cwd off sys.path; PYTHONPATH pins the source under test.
        return subprocess.run(
            [sys.executable, "-P", *argv],
            cwd=self.root,
            env=self.environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def bridge(self, *argv: str) -> tuple[int, Any]:
        completed = self.python("-m", "agent_config_bridge", *argv, "-c", str(self.config))
        try:
            payload: Any = json.loads(completed.stdout) if completed.stdout.strip() else None
        except json.JSONDecodeError:
            payload = {"text": completed.stdout}
        if completed.stderr.strip():
            payload = {"stdout": payload, "stderr": completed.stderr.strip()}
        return completed.returncode, payload

    def record(self, name: str, ok: bool, **facts: Any) -> None:
        self.steps.append({"step": name, "ok": ok, **facts})
        if not ok:
            raise VerificationError(f"{name}: {json.dumps(facts, default=str)}")

    def assert_contained(self) -> None:
        completed = self.python("-c", PROBE, str(self.config))
        if completed.returncode != 0:
            raise VerificationError(f"containment probe failed: {completed.stderr.strip()}")
        probe = json.loads(completed.stdout)
        outside = {key: value for key, value in probe["paths"].items() if not _inside(value, self.root)}
        module = Path(probe["module"])
        module_inside = _inside(module, SOURCE_ROOT)
        self.record(
            "containment",
            not outside and module_inside,
            module_under_test=str(module.relative_to(REPO_ROOT)) if module_inside else str(module),
            checked=sorted(probe["paths"]),
            outside=outside,
        )


def _actions(plan: Any) -> list[dict[str, Any]]:
    return list(plan.get("actions", [])) if isinstance(plan, dict) else []


def _action(plan: Any, target: str, name: str) -> dict[str, Any]:
    for action in _actions(plan):
        if action["target"] == target and action["name"] == name:
            return action
    return {}


def _plan_destinations_contained(box: Sandbox, plan: Any) -> None:
    outside = [a["destination"] for a in _actions(plan) if not _inside(a["destination"], box.root)]
    box.record("plan-destinations-contained", not outside, outside=outside)


def run(box: Sandbox, wrong_expectation: bool) -> None:
    box.build()
    box.assert_contained()

    code, payload = box.bridge("validate", "--json")
    box.record(
        "validate",
        code == 0 and payload.get("valid") is True and payload["skills"] == 1 and payload["instructions"] == 1,
        exit_code=code,
        valid=payload.get("valid"),
        skills=payload.get("skills"),
        instructions=payload.get("instructions"),
    )

    code, payload = box.bridge("doctor", "--json")
    levels = {
        check["code"] + (f"[{check['target']}]" if check["target"] else ""): check["level"]
        for check in payload["checks"]
    }
    errors = [key for key, level in levels.items() if level == "error"]
    box.record("doctor", code == 0 and not errors, exit_code=code, errors=errors, checks=levels)

    code, plan = box.bridge("plan", "--json")
    _plan_destinations_contained(box, plan)
    creates = sorted(f"{a['target']}:{a['name']}" for a in _actions(plan) if a["disposition"] == "create")
    box.record(
        "plan-initial",
        code == 0 and plan["has_changes"] and not plan["has_conflicts"] and len(creates) == 4,
        exit_code=code,
        has_changes=plan["has_changes"],
        has_conflicts=plan["has_conflicts"],
        creates=creates,
    )

    code, payload = box.bridge("apply", "--yes", "--json")
    installed = [
        "homes/codex/.agents/skills/demo/SKILL.md",
        "homes/codex/.codex/AGENTS.md",
        "homes/claude/.claude/skills/demo/SKILL.md",
        "homes/claude/.claude/rules/demo.md",
    ]
    missing = [path for path in installed if not (box.root / path).is_file()]
    box.record(
        "apply",
        code == 0 and payload["applied"] == 4 and not missing,
        exit_code=code,
        applied=payload["applied"],
        missing=missing,
    )

    code, plan = box.bridge("plan", "--json")
    expected_changes = wrong_expectation
    dispositions = sorted({a["disposition"] for a in _actions(plan)})
    box.record(
        "plan-after-apply-is-noop",
        code == 0
        and plan["has_changes"] is expected_changes
        and not plan["has_conflicts"]
        and dispositions == ["noop"],
        exit_code=code,
        has_changes=plan["has_changes"],
        expected_has_changes=expected_changes,
        has_conflicts=plan["has_conflicts"],
        dispositions=dispositions,
    )

    # Drift: a managed copy is edited after installation.
    drifted = box.root / "homes/claude/.claude/skills/demo/SKILL.md"
    original = drifted.read_bytes()
    drifted.write_bytes(original + DRIFT_LINE.encode())
    # Unmanaged destination: a new catalog Skill collides with a user-owned directory.
    box.write("catalog/skills/extra/SKILL.md", EXTRA_SKILL)
    unmanaged = box.write("homes/codex/.agents/skills/extra/SKILL.md", UNMANAGED_CONTENT)

    code, plan = box.bridge("plan", "--json")
    _plan_destinations_contained(box, plan)
    drift = _action(plan, "sandbox-claude", "demo")
    collision = _action(plan, "sandbox-codex", "extra")
    box.record(
        "plan-reports-conflicts",
        code == 1
        and plan["has_conflicts"]
        and drift.get("disposition") == "conflict"
        and collision.get("disposition") == "conflict",
        exit_code=code,
        has_conflicts=plan["has_conflicts"],
        drift=[drift.get("disposition"), drift.get("detail")],
        unmanaged=[collision.get("disposition"), collision.get("detail")],
    )

    code, payload = box.bridge("apply", "--yes", "--json")
    stderr = payload.get("stderr", "") if isinstance(payload, dict) else ""
    preserved_drift = drifted.read_bytes() == original + DRIFT_LINE.encode()
    preserved_unmanaged = unmanaged.read_text(encoding="utf-8") == UNMANAGED_CONTENT
    nothing_partial = not (box.root / "homes/claude/.claude/skills/extra").exists()
    box.record(
        "apply-refuses-conflicts",
        code == 2 and "resolve conflicts" in stderr and preserved_drift and preserved_unmanaged and nothing_partial,
        exit_code=code,
        stderr=stderr,
        drifted_copy_preserved=preserved_drift,
        unmanaged_preserved=preserved_unmanaged,
        no_partial_apply=nothing_partial,
    )

    # Recovery: restoring the exact bytes and removing the collision returns to a clean plan.
    drifted.write_bytes(original)
    shutil.rmtree(unmanaged.parent)
    code, plan = box.bridge("plan", "--json")
    creates = sorted(f"{a['target']}:{a['name']}" for a in _actions(plan) if a["disposition"] == "create")
    box.record(
        "plan-after-recovery",
        code == 0 and not plan["has_conflicts"] and creates == ["sandbox-claude:extra", "sandbox-codex:extra"],
        exit_code=code,
        has_conflicts=plan["has_conflicts"],
        creates=creates,
    )


def _raise_interrupt(signum: int, frame: object) -> None:
    raise KeyboardInterrupt(f"signal {signum}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--evidence", required=True, type=Path, help="JSON evidence path outside the repository")
    parser.add_argument(
        "--wrong-expectation",
        action="store_true",
        help="deliberately expect changes after apply to prove that a mismatch fails the run",
    )
    args = parser.parse_args(argv)
    evidence_path = args.evidence.resolve()
    if _inside(evidence_path, REPO_ROOT):
        parser.error("--evidence must be outside the repository")

    root = Path(tempfile.mkdtemp(prefix="verify-bridge-")).resolve()
    signal.signal(signal.SIGTERM, _raise_interrupt)
    box = Sandbox(root)
    summary: dict[str, Any] = {"repository_source": "src", "python": sys.version.split()[0]}
    try:
        run(box, args.wrong_expectation)
        summary["result"] = "pass"
    except (VerificationError, KeyError, TypeError, AttributeError, ValueError, json.JSONDecodeError) as exc:
        summary["result"] = "fail"
        summary["failure"] = f"{type(exc).__name__}: {exc}".replace(str(root), "<sandbox>")
    finally:
        shutil.rmtree(root, ignore_errors=True)
        summary["sandbox_removed"] = not root.exists()

    summary["steps"] = json.loads(json.dumps(box.steps, default=str).replace(str(root), "<sandbox>"))
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    evidence_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{summary['result']}: {len(box.steps)} steps; evidence: {evidence_path}")
    if summary.get("failure"):
        print(summary["failure"], file=sys.stderr)
    return 0 if summary["result"] == "pass" and summary["sandbox_removed"] else 1


if __name__ == "__main__":
    sys.exit(main())
