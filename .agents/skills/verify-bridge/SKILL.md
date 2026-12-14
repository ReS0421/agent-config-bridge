---
name: verify-bridge
description: Verify a Bridge behavior change end to end by running the real agentbridge CLI on a sandbox catalog and sandbox homes, before reporting done or publishing.
---

# Verify Bridge

Prove a change works through the real CLI, not only through unit tests. Run it
from the repository root of the checkout under test.

## Boundary

- Every catalog, `state_dir`, and target `user_home`/`config_home` lives under
  one fresh `mktemp -d` root. Never point a run at a real product home, a real
  Bridge state directory, or an installed Bridge runtime.
- Run the source under test (`PYTHONPATH=src` or the checkout's `uv run`), not
  an installed `agentbridge`.
- Run `apply` only after `plan --json` shows every `destination` inside the
  sandbox. Never run `register`; it calls product CLIs.
- Keep evidence outside the repository.

## Launch

The helper does all of this; use it unless you need a custom scenario.

```console
uv run python .agents/skills/verify-bridge/scripts/verify_bridge.py --evidence "$EVIDENCE_DIR/verify-bridge.json"
```

It exits 0 only when every step passes and the sandbox is gone. By hand:

```console
S="$(mktemp -d)"
mkdir -p "$S/catalog/skills/demo" "$S/catalog/instructions/demo-policy/codex" \
  "$S/catalog/instructions/demo-policy/claude-code/rules" "$S/homes/codex" "$S/homes/claude"
printf -- '---\nname: demo\ndescription: Demo.\n---\n\n# Demo\n' > "$S/catalog/skills/demo/SKILL.md"
printf '# Agents\n' > "$S/catalog/instructions/demo-policy/codex/AGENTS.md"
printf '# Rule\n'   > "$S/catalog/instructions/demo-policy/claude-code/rules/demo.md"
```

`$S/bridge.toml` (paths resolve relative to the file):

```toml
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
```

Scrub the environment so nothing resolves to a real home. `uv sync --extra dev`
first if the checkout has no `.venv`:

```console
REPO="$PWD"; PY="$REPO/.venv/bin/python"
export HOME="$S/fakehome" PYTHONPATH="$REPO/src"; unset CODEX_HOME CLAUDE_CONFIG_DIR; mkdir -p "$HOME"
bridge() { (cd "$S" && "$PY" -P -m agent_config_bridge "$@" -c "$S/bridge.toml" --json); }
```

## Doctor

`bridge doctor` must exit 0 with no `"level": "error"` check. Expect `ok` for
`catalog.valid`, `plan.conflicts`, `target.home`, and `target.config-home`, and
`info` for `skills.provenance` before the first apply. `target.executable` runs
the product's `--version` from `PATH`; a missing product is not a Bridge
failure for Skills and Instructions. A `codex.home-mismatch` warning means
`CODEX_HOME` leaked into the environment: stop and scrub it.

## Drive

1. `bridge validate`: exit 0, `valid: true`, expected `skills`/`instructions` counts.
2. `bridge plan`: exit 0, `has_changes: true`, `has_conflicts: false`, one
   `create` action per artifact and target; check every `destination` is under `$S`.
3. `bridge apply --yes`: exit 0, `applied` equals the create count, files exist
   under `homes/*/.agents/skills`, `homes/*/.claude/{skills,rules}`, `homes/codex/.codex`.
4. `bridge plan`: exit 0, `has_changes: false`, every action `noop`.
5. Drift: append a line to `homes/claude/.claude/skills/demo/SKILL.md`.
   Unmanaged destination: add `catalog/skills/extra/SKILL.md` and pre-create
   `homes/codex/.agents/skills/extra/SKILL.md` with other content.
6. `bridge plan`: exit 1, `has_conflicts: true`; the drifted action detail is
   `managed copy was modified after installation`, the collision detail is
   `existing copy destination has no matching target ownership state`.
7. `bridge apply --yes`: exit 2, stderr `resolve conflicts before applying`;
   both files keep their bytes and no other `extra` copy was installed.
8. Restore the original bytes and remove the collision: `plan` exits 0 with
   only the two `extra` creates.

For a change in another component, add its catalog input and assert the same
plan, apply, noop, conflict cycle on its destinations.

## Evidence

Write JSON outside the repository. The helper's summary has `result`,
`sandbox_removed`, and one entry per step with `ok`, `exit_code`, and the
fields below; a failure adds `failure` naming the step and observed values.

| Claim | Proof |
| --- | --- |
| Source under test, sandbox only | `containment.module_under_test` under `src/`, `containment.outside` empty, `plan-destinations-contained.outside` empty |
| Catalog valid | `validate.valid`, counts |
| Targets healthy | `doctor.errors` empty |
| Apply converges | `apply.applied`, `apply.missing` empty, then `plan-after-apply-is-noop.has_changes` false |
| Drift and unmanaged files are conflicts | `plan-reports-conflicts.drift` and `.unmanaged` dispositions `conflict` |
| Apply refuses, writes nothing | `apply-refuses-conflicts.exit_code` 2, `*_preserved` and `no_partial_apply` true |

To prove the check can fail, rerun with `--wrong-expectation`: it must exit 1
with `result: fail` at `plan-after-apply-is-noop`.

## Cleanup

The helper removes its sandbox in `finally`, including on SIGTERM, and reports `sandbox_removed`. By
hand: `rm -rf "$S"` and confirm it is gone. Nothing outside `$S` and the
evidence file changes.

## Feature map

The helper covers validation, diagnostics, copy install, idempotence, drift,
and unmanaged protection; drive the other rows by hand in the same sandbox.

| Feature | Drive | Observable proof |
| --- | --- | --- |
| Catalog validation | `validate` | exit 0, `valid`, counts |
| Target diagnostics | `doctor` | exit 0, no `error` check |
| Read-only plan | `plan` twice, compare homes | same output, no new files |
| Skill copy install | `apply` with `link_mode = "copy"` | `SKILL.md` plus `.agent-config-bridge.json` per Skill, `AGENTBRIDGE-MANAGED.json` in the Skill root |
| Instruction install | `apply` with a product overlay | `homes/codex/.codex/AGENTS.md`, `homes/claude/.claude/rules/*.md` |
| Ownership state | `apply` | `state/targets/<target>/{skills,instructions}.json` |
| Idempotence | `plan` after `apply` | `has_changes: false`, all `noop` |
| Drift detection | edit an installed copy | `conflict`, plan exit 1 |
| Unmanaged protection | pre-create a destination | `conflict`, apply exit 2, bytes unchanged |
| Link mode | `link_mode = "symlink"` | destination is a symlink into `catalog/` |
| Removal | delete a catalog artifact, `plan`/`apply` | `remove` action, destination gone |
| Settings, MCP, Plugins, Hooks, Schedules | add the catalog input and component | plan actions and files under the sandbox homes/state; never `register` |
