"""Doctor MCP checks for gemini (agy) targets (ADR-0010)."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

from agent_config_bridge import cli
from agent_config_bridge import doctor as doctor_module
from agent_config_bridge.catalog import discover_catalog
from agent_config_bridge.doctor import CheckLevel, DoctorCheck, run_doctor
from agent_config_bridge.models import BridgeConfig, Component, Platform, Product
from agent_config_bridge.planner import build_plan
from agent_config_bridge.platforms import current_platform
from tests.conftest import make_catalog, make_config
from tests.test_gemini_mcp import (
    GITHUB,
    MEMORY_URL,
    _apply,
    _config,
    _destination,
    _read_doc,
    _write_cli_config,
    _write_doc,
)


def _doctor(config, plan_config=None) -> dict[str, list[DoctorCheck]]:  # noqa: ANN001
    inventory = discover_catalog(config)
    plan_config = plan_config or config
    plan = build_plan(plan_config, discover_catalog(plan_config))
    result: dict[str, list[DoctorCheck]] = {}
    for check in run_doctor(config, inventory, plan):
        result.setdefault(check.code, []).append(check)
    return result


def test_doctor_gemini_mcp_healthy_after_apply(tmp_path: Path) -> None:
    config = _config(tmp_path)
    _apply(config)

    checks = _doctor(config)

    assert "mcp.state" not in checks
    (entries,) = checks["mcp.entries"]
    assert entries.level is CheckLevel.OK
    assert "mcp_config.json" in entries.message


def test_doctor_gemini_mcp_unowned_and_drift(tmp_path: Path) -> None:
    config = _config(tmp_path)
    _write_doc(config, {"mcpServers": {"shared-agent-memory": {"serverUrl": MEMORY_URL}}})

    checks = _doctor(config)

    (unowned,) = checks["mcp.unowned-conflict"]
    assert unowned.level is CheckLevel.ERROR
    assert "shared-agent-memory" in unowned.message
    assert "agentbridge mcp adopt --target target" in unowned.message

    config = _config(tmp_path / "other")
    _apply(config)
    document = _read_doc(config)
    document["mcpServers"]["shared-agent-memory"]["serverUrl"] = "http://evil.example/mcp"  # type: ignore[index]
    _destination(config).write_text(json.dumps(document), encoding="utf-8")

    checks = _doctor(config)

    (drift,) = checks["mcp.drift"]
    assert drift.level is CheckLevel.ERROR
    assert "evil.example" not in drift.message


def test_doctor_warns_on_disabled_owned_entry(tmp_path: Path) -> None:
    config = _config(tmp_path)
    _apply(config)
    document = _read_doc(config)
    document["mcpServers"]["shared-agent-memory"]["disabled"] = True  # type: ignore[index]
    _destination(config).write_text(json.dumps(document), encoding="utf-8")

    checks = _doctor(config)

    (warning,) = checks["mcp.disabled"]
    assert warning.level is CheckLevel.WARNING
    assert warning.message == "owned gemini MCP servers are disabled in agy: shared-agent-memory"
    assert MEMORY_URL not in warning.message
    assert "mcp.state" not in checks


def test_doctor_gemini_env_manifest_reports_error(tmp_path: Path, capsys) -> None:  # noqa: ANN001
    config = _config(tmp_path / "bad", github=GITHUB)

    checks = _doctor(config, _config(tmp_path / "ok"))

    assert "mcp.state" in checks
    errors = [c for group in checks.values() for c in group if c.level is CheckLevel.ERROR]
    assert any("declares env_vars" in c.message for c in errors)
    assert "GITHUB_TOKEN" not in "".join(c.message for c in errors)

    config_path = _write_cli_config(tmp_path / "bad")
    capsys.readouterr()
    code = cli.main(["doctor", "-c", str(config_path)])
    captured = capsys.readouterr()
    assert code == 1
    assert "mcp.state" in captured.out


def _host_config(
    tmp_path: Path,
    *,
    codex_components: frozenset[Component] = frozenset({Component.SKILLS}),
    gemini_components: frozenset[Component] = frozenset({Component.INSTRUCTIONS, Component.HOOKS}),
    skills: tuple[str, ...] = ("hello", "extra"),
) -> BridgeConfig:
    catalog = make_catalog(tmp_path / "catalog", skills=skills)
    base = make_config(
        tmp_path,
        catalog,
        product=Product.GEMINI,
        platform=current_platform(),
        components=gemini_components,
        target_name="agy",
    )
    gemini = base.targets[0]
    codex_base = make_config(
        tmp_path,
        catalog,
        product=Product.CODEX,
        platform=current_platform(),
        components=codex_components,
        target_name="cdx",
    )
    codex = codex_base.targets[0]
    return replace(base, components=codex_components | gemini_components, targets=(codex, gemini))


def _gemini_home(config: BridgeConfig) -> Path:
    return config.targets[1].config_home


def test_doctor_warns_on_non_empty_agents_md(tmp_path: Path) -> None:
    config = _host_config(tmp_path)
    home = _gemini_home(config)
    home.mkdir(parents=True)
    agents = home / "AGENTS.md"

    agents.write_text("# policy\n", encoding="utf-8")
    (warning,) = _doctor(config)["gemini.agents-md"]
    assert warning.level is CheckLevel.WARNING
    assert str(agents) in warning.message

    agents.write_text("  \n\t\n", encoding="utf-8")
    assert "gemini.agents-md" not in _doctor(config)


def test_doctor_warns_on_agents_md_symlink_to_non_empty_file(tmp_path: Path) -> None:
    config = _host_config(tmp_path)
    home = _gemini_home(config)
    home.mkdir(parents=True)
    real = tmp_path / "real.md"
    real.write_text("# policy\n", encoding="utf-8")
    (home / "AGENTS.md").symlink_to(real)

    (warning,) = _doctor(config)["gemini.agents-md"]

    assert warning.level is CheckLevel.WARNING
    assert "is non-empty" in warning.message


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs require POSIX")
def test_doctor_agents_md_symlink_to_fifo_neither_hangs_nor_warns(tmp_path: Path) -> None:
    config = _host_config(tmp_path)
    home = _gemini_home(config)
    home.mkdir(parents=True)
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    (home / "AGENTS.md").symlink_to(fifo)

    assert "gemini.agents-md" not in _doctor(config)


@pytest.mark.skipif(
    os.name != "posix" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="file modes do not block reads on Windows or as root",
)
def test_doctor_warns_when_agents_md_is_unreadable(tmp_path: Path) -> None:
    config = _host_config(tmp_path)
    home = _gemini_home(config)
    home.mkdir(parents=True)
    agents = home / "AGENTS.md"
    agents.write_text("# policy\n", encoding="utf-8")
    agents.chmod(0)

    (warning,) = _doctor(config)["gemini.agents-md"]

    assert warning.level is CheckLevel.WARNING
    assert "could not be inspected" in warning.message


def test_doctor_warns_when_agents_md_is_whitespace_beyond_scan_cap(tmp_path: Path) -> None:
    config = _host_config(tmp_path)
    home = _gemini_home(config)
    home.mkdir(parents=True)
    (home / "AGENTS.md").write_text(" " * (64 * 1024 + 10), encoding="utf-8")

    (warning,) = _doctor(config)["gemini.agents-md"]

    assert warning.level is CheckLevel.WARNING
    assert "larger than 64 KiB" in warning.message


def test_doctor_agents_md_policy_after_leading_whitespace_warns(tmp_path: Path) -> None:
    config = _host_config(tmp_path)
    home = _gemini_home(config)
    home.mkdir(parents=True)
    (home / "AGENTS.md").write_text(" " * 1000 + "# policy", encoding="utf-8")

    (warning,) = _doctor(config)["gemini.agents-md"]

    assert "is non-empty" in warning.message


def test_doctor_hooks_json_deep_nesting_is_unparsed_not_a_crash(tmp_path: Path) -> None:
    config = _host_config(tmp_path)
    home = _gemini_home(config)
    home.mkdir(parents=True)
    (home / "hooks.json").write_text("[" * 200000, encoding="utf-8")

    (check,) = _doctor(config)["hooks.orca-status"]

    assert "could not be parsed" in check.message


@pytest.mark.skipif(
    os.name != "posix" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="file modes do not block reads on Windows or as root",
)
def test_doctor_hooks_json_unreadable_is_inspection_failure(tmp_path: Path) -> None:
    config = _host_config(tmp_path)
    home = _gemini_home(config)
    home.mkdir(parents=True)
    hooks = home / "hooks.json"
    hooks.write_text("{}", encoding="utf-8")
    hooks.chmod(0)

    (check,) = _doctor(config)["hooks.orca-status"]

    assert "could not be inspected" in check.message
    assert "could not be parsed" not in check.message


def test_doctor_hooks_json_size_is_checked_on_the_open_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _host_config(tmp_path)
    home = _gemini_home(config)
    home.mkdir(parents=True)
    hooks = home / "hooks.json"
    hooks.write_text("{}", encoding="utf-8")
    real_lstat = os.lstat

    def small_lstat(path: object, *args: object, **kwargs: object) -> os.stat_result:
        info = real_lstat(path, *args, **kwargs)  # type: ignore[arg-type]
        if str(path) == str(hooks):
            hooks.write_text(" " * (2 * 1024 * 1024), encoding="utf-8")
        return info

    monkeypatch.setattr(doctor_module.os, "lstat", small_lstat)

    (check,) = _doctor(config)["hooks.orca-status"]

    assert "too large" in check.message


def test_doctor_reports_orca_status_presence_only(tmp_path: Path) -> None:
    config = _host_config(tmp_path)
    home = _gemini_home(config)
    home.mkdir(parents=True)
    hooks = home / "hooks.json"

    (absent,) = _doctor(config)["hooks.orca-status"]
    assert absent.level is CheckLevel.INFO
    assert "no orca-status group" in absent.message

    hooks.write_text(
        json.dumps({"orca-status": {"Stop": [{"type": "command", "command": "secret-cmd"}]}}), encoding="utf-8"
    )
    (present,) = _doctor(config)["hooks.orca-status"]
    assert present.level is CheckLevel.INFO
    assert "orca-status group is present" in present.message
    assert "secret-cmd" not in present.message
    assert "never edits hooks.json" in present.message

    hooks.write_text("{not json", encoding="utf-8")
    (bad,) = _doctor(config)["hooks.orca-status"]
    assert "could not be parsed" in bad.message

    hooks.write_text("[1]", encoding="utf-8")
    (not_dict,) = _doctor(config)["hooks.orca-status"]
    assert "could not be parsed" in not_dict.message

    hooks.write_text(" " * (2 * 1024 * 1024), encoding="utf-8")
    (big,) = _doctor(config)["hooks.orca-status"]
    assert "too large" in big.message


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs require POSIX")
def test_doctor_does_not_follow_hooks_json_special_file(tmp_path: Path) -> None:
    config = _host_config(tmp_path)
    home = _gemini_home(config)
    home.mkdir(parents=True)
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    (home / "hooks.json").symlink_to(fifo)

    (check,) = _doctor(config)["hooks.orca-status"]

    assert "not a regular file" in check.message


def test_doctor_gemini_skill_projection(tmp_path: Path) -> None:
    config = _host_config(tmp_path)
    (ok,) = _doctor(config)["skills.gemini-projection"]
    assert ok.level is CheckLevel.OK

    gemini = config.targets[1]
    elsewhere = replace(
        config.targets[0],
        user_home=tmp_path / "other-home",
        config_home=tmp_path / "other-home" / ".codex",
    )
    moved = replace(config, targets=(elsewhere, gemini))
    (warning,) = _doctor(moved)["skills.gemini-projection"]
    assert warning.level is CheckLevel.WARNING
    assert "extra, hello" in warning.message
    assert str(gemini.user_home / ".agents" / "skills") in warning.message

    no_skills = _host_config(tmp_path / "ns", codex_components=frozenset({Component.MCP}))
    (warning,) = _doctor(no_skills)["skills.gemini-projection"]
    assert warning.level is CheckLevel.WARNING
    assert "extra, hello" in warning.message


@pytest.mark.parametrize("platform", [None, Platform.WINDOWS, Platform.LINUX], ids=["host", "windows", "linux"])
def test_doctor_skips_marketplace_preflight_for_gemini(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: Platform | None
) -> None:
    def fail(*args: object, **kwargs: object) -> str:
        raise AssertionError("probe_marketplace_source must not run for gemini")

    monkeypatch.setattr(doctor_module, "probe_marketplace_source", fail)
    config = _host_config(tmp_path, codex_components=frozenset({Component.MCP}))
    if platform is not None:
        config = replace(config, targets=tuple(replace(target, platform=platform) for target in config.targets))
    hook = config.catalog / "hooks" / "alpha" / "gemini"
    hook.mkdir(parents=True)
    handler = {
        "type": "command",
        "command": 'sh "$PLUGIN_ROOT/scripts/alpha/run.sh"',
        "commandWindows": '"%PLUGIN_ROOT%\\scripts\\alpha\\run.cmd"',
        "timeout": 5,
    }
    (hook / "hooks.json").write_text(json.dumps({"alpha": {"SessionStart": [handler]}}), encoding="utf-8")
    (config.catalog / "hooks" / ".version").write_text("0.1.0\n", encoding="utf-8")
    monkeypatch.setenv("PATH", "")

    checks = _doctor(config)

    assert all(check.target != "agy" for check in checks.get("plugins.marketplace-preflight", []))


def test_doctor_gemini_executable_is_agy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _host_config(tmp_path)
    monkeypatch.setenv("PATH", "")

    executables = _doctor(config)["target.executable"]

    gemini = next(check for check in executables if check.target == "agy")
    assert "agy executable was not found" in gemini.message


def test_doctor_gemini_hook_feature_check(tmp_path: Path) -> None:
    config = _host_config(tmp_path)
    home = _gemini_home(config)
    home.mkdir(parents=True)
    (home / "settings.json").write_text("{not json", encoding="utf-8")

    checks = _doctor(config)

    gemini = next(check for check in checks["hooks.enabled"] if check.target == "agy")
    assert gemini.level is CheckLevel.INFO
    assert gemini.message == (
        f"agy loads plugins from {home / 'plugins'} without registration; "
        f"{home / 'config.json'} is absent; agy enables a new plugin on first discovery"
    )
    assert "hooks.config-unreadable" not in checks


@pytest.mark.parametrize(
    ("document", "code", "level", "fragment"),
    [
        (
            {"plugins": {"agent-config-bridge-hooks": {"enabled": True}, "swarm": {"enabled": True}}},
            "hooks.enabled",
            CheckLevel.OK,
            "plugin enabled",
        ),
        (
            {"plugins": {"agent-config-bridge-hooks": {"enabled": False}}},
            "hooks.disabled",
            CheckLevel.WARNING,
            "Bridge hooks do not run",
        ),
        ({"plugins": {"swarm": {"enabled": False}}}, "hooks.enabled", CheckLevel.INFO, "no enablement entry yet"),
        ([], "hooks.enabled", CheckLevel.INFO, "could not be parsed"),
    ],
)
def test_doctor_reads_agy_plugin_enablement(
    tmp_path: Path, document: object, code: str, level: CheckLevel, fragment: str
) -> None:
    config = _host_config(tmp_path)
    home = _gemini_home(config)
    home.mkdir(parents=True)
    (home / "config.json").write_text(json.dumps(document), encoding="utf-8")

    checks = _doctor(config)

    gemini = next(check for check in checks[code] if check.target == "agy")
    assert gemini.level is level
    assert fragment in gemini.message
    assert (home / "config.json").read_text(encoding="utf-8") == json.dumps(document)


def test_doctor_does_not_follow_agy_config_json_symlink(tmp_path: Path) -> None:
    config = _host_config(tmp_path)
    home = _gemini_home(config)
    home.mkdir(parents=True)
    real = tmp_path / "elsewhere.json"
    real.write_text(json.dumps({"plugins": {"agent-config-bridge-hooks": {"enabled": True}}}), encoding="utf-8")
    try:
        (home / "config.json").symlink_to(real)
    except OSError as exc:  # pragma: no cover - host without symlinks
        pytest.skip(f"symlinks unavailable: {exc}")

    gemini = next(check for check in _doctor(config)["hooks.enabled"] if check.target == "agy")

    assert gemini.level is CheckLevel.INFO
    assert "could not be inspected" in gemini.message


def _gemini_skills(config: BridgeConfig) -> Path:
    return config.targets[1].user_home / ".gemini" / "skills"


def test_doctor_warns_when_gemini_skills_dir_has_content(tmp_path: Path) -> None:
    config = _host_config(tmp_path)
    skill = _gemini_skills(config) / "cloudflare"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: cloudflare\n---\n", encoding="utf-8")

    (warning,) = _doctor(config)["gemini.skills-dir"]

    assert warning.level is CheckLevel.WARNING
    assert warning.target == "agy"
    assert str(_gemini_skills(config)) in warning.message
    assert "loads twice" in warning.message
    assert skill.joinpath("SKILL.md").exists()


@pytest.mark.parametrize("state", ["absent", "empty", "file"])
def test_doctor_is_quiet_when_gemini_skills_dir_is_empty_or_absent(tmp_path: Path, state: str) -> None:
    config = _host_config(tmp_path)
    root = _gemini_skills(config)
    if state == "empty":
        root.mkdir(parents=True)
    elif state == "file":
        root.parent.mkdir(parents=True)
        root.write_text("x", encoding="utf-8")

    assert "gemini.skills-dir" not in _doctor(config)


def test_doctor_skips_gemini_skills_dir_for_non_host_platform(tmp_path: Path) -> None:
    config = _host_config(tmp_path)
    (_gemini_skills(config) / "x").mkdir(parents=True)
    other = Platform.WINDOWS if current_platform() is not Platform.WINDOWS else Platform.LINUX
    config = replace(config, targets=(config.targets[0], replace(config.targets[1], platform=other)))

    assert "gemini.skills-dir" not in _doctor(config)


@pytest.mark.skipif(not os.path.exists(os.devnull) or os.name != "posix", reason="needs a POSIX device node")
def test_doctor_agents_md_symlink_to_device_is_never_opened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _host_config(tmp_path)
    home = _gemini_home(config)
    home.mkdir(parents=True)
    agents = home / "AGENTS.md"
    agents.symlink_to(os.devnull)
    real_open = os.open
    opened: list[str] = []

    def tracking_open(path, flags, *args, **kwargs):  # type: ignore[no-untyped-def]
        opened.append(os.fspath(path))
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", tracking_open)
    checks = _doctor(config)
    assert os.fspath(agents) not in opened
    assert "gemini.agents-md" not in checks
