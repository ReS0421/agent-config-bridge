"""Gemini (agy) hook schema, catalog validation, and package rendering."""

from __future__ import annotations

import builtins
import json
import os
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from agent_config_bridge import applier as applier_module
from agent_config_bridge import renderer
from agent_config_bridge.applier import ApplyError, apply_plan
from agent_config_bridge.catalog import CatalogError, discover_catalog
from agent_config_bridge.filesystem import MANAGED_MARKER, FilesystemError, read_managed_marker, tree_digest
from agent_config_bridge.gemini_hooks import GEMINI_HOOK_PLUGIN_NAME, GEMINI_HOOK_SOURCE_ID
from agent_config_bridge.governance import resolve_inventory
from agent_config_bridge.models import Component, LinkMode, Platform, Product, RetentionConfig, Surface
from agent_config_bridge.planner import Disposition, Operation, build_plan
from agent_config_bridge.renderer import RenderError, gemini_hook_package_digest, render_gemini_hook_package
from agent_config_bridge.retention import build_retention_plan
from agent_config_bridge.state import (
    BridgeStateError,
    HookPluginState,
    SettingsState,
    SettingStateEntry,
    desired_plugin_names,
    find_orphaned_target_states,
    hook_plugin_state_path,
    read_hook_plugin_state,
    write_hook_plugin_state,
    write_registered_plugins,
    write_settings_state,
)
from tests.conftest import make_catalog, make_config


def _gemini_hook(
    catalog: Path,
    name: str,
    document: object,
    *,
    scripts: dict[str, str] | None = None,
) -> None:
    root = catalog / "hooks" / name / "gemini"
    root.mkdir(parents=True, exist_ok=True)
    (root / "hooks.json").write_text(json.dumps(document), encoding="utf-8")
    for relative, content in (scripts or {}).items():
        script = root / "scripts" / relative
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(content, encoding="utf-8")
    (catalog / "hooks" / ".version").write_text("0.1.0\n", encoding="utf-8")


def _valid(name: str = "alpha") -> dict[str, object]:
    return {
        name: {
            "SessionStart": [
                {
                    "type": "command",
                    "command": f'sh "$PLUGIN_ROOT/scripts/{name}/run.sh"',
                    "commandWindows": f'"%PLUGIN_ROOT%\\scripts\\{name}\\run.cmd"',
                    "timeout": 5,
                }
            ]
        }
    }


def _rendered(name: str, *, windows: bool) -> dict[str, object]:
    handler = _valid(name)[name]["SessionStart"][0]  # type: ignore[index]
    command = handler["commandWindows"] if windows else handler["command"]
    return {"SessionStart": [{"type": "command", "command": command, "timeout": 5}]}


def _config(tmp_path: Path, catalog: Path):
    return make_config(
        tmp_path,
        catalog,
        product=Product.GEMINI,
        components=frozenset({Component.HOOKS}),
    )


def test_catalog_accepts_gemini_only_hook(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _gemini_hook(catalog, "alpha", _valid())

    inventory = discover_catalog(_config(tmp_path, catalog))

    assert [hook.name for hook in inventory.hooks] == ["alpha"]


def _handler(**overrides: object) -> dict[str, object]:
    handler: dict[str, object] = {"type": "command", "command": "/usr/bin/true", "timeout": 5}
    handler.update(overrides)
    return handler


@pytest.mark.parametrize(
    ("document", "match"),
    [
        ({"hooks": {"SessionStart": [_handler()]}}, "group name must equal the hook artifact name"),
        ({"alpha": {"SessionStart": [_handler()]}, "beta": {"SessionStart": [_handler()]}}, "exactly one group"),
        ({"alpha": {"OnStart": [_handler()]}}, "unsupported agy hook event 'OnStart'"),
        ({"alpha": {"SessionStart": []}}, "non-empty array"),
        ({"alpha": {"SessionStart": [_handler(type="http")]}}, "type must be 'command'"),
        ({"alpha": {"SessionStart": [_handler(matcher="x")]}}, "unsupported handler keys: matcher"),
        ({"alpha": {"SessionStart": [_handler(timeout=0)]}}, "positive number"),
        ({"alpha": {"SessionStart": [_handler(timeout=True)]}}, "positive number"),
        (
            {"alpha": {"SessionStart": [_handler(command="${CLAUDE_PLUGIN_ROOT}/run.sh")]}},
            "another product's plugin-root variable",
        ),
        ({"alpha": {"SessionStart": [_handler(command="a\x00b")]}}, "control character"),
    ],
)
def test_catalog_rejects_invalid_gemini_hook_documents(tmp_path: Path, document: object, match: str) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _gemini_hook(catalog, "alpha", document)

    with pytest.raises(CatalogError, match=match):
        discover_catalog(_config(tmp_path, catalog))


def test_gemini_validator_never_echoes_command_values(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    secret = "${CLAUDE_PLUGIN_ROOT}/topsecret-run.sh"
    _gemini_hook(catalog, "alpha", {"alpha": {"SessionStart": [_handler(command=secret)]}})

    with pytest.raises(CatalogError) as raised:
        discover_catalog(_config(tmp_path, catalog))

    assert "topsecret" not in str(raised.value)


def _two_hook_catalog(tmp_path: Path):
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _gemini_hook(catalog, "alpha", _valid("alpha"), scripts={"run.sh": "echo alpha\n"})
    _gemini_hook(catalog, "beta", _valid("beta"), scripts={"run.sh": "echo beta\n"})
    alpha = catalog / "hooks" / "alpha"
    (alpha / "common" / "scripts").mkdir(parents=True)
    (alpha / "common" / "scripts" / "x.py").write_text("COMMON_LEAK\n", encoding="utf-8")
    (alpha / "common" / "hooks.json").write_text('{"hooks": {}}', encoding="utf-8")
    (alpha / "codex").mkdir()
    (alpha / "codex" / "hooks.json").write_text('{"hooks": {}}', encoding="utf-8")
    config = _config(tmp_path, catalog)
    resolved = resolve_inventory(discover_catalog(config))
    return config, resolved


def _files(root: Path) -> set[str]:
    return {path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file()}


def test_render_gemini_package_layout(tmp_path: Path) -> None:
    config, resolved = _two_hook_catalog(tmp_path)
    dest = tmp_path / "package"

    render_gemini_hook_package(
        resolved.hooks_for_target(config.targets[0]), "0.1.0", resolved.report, dest, platform=Platform.LINUX
    )

    assert _files(dest) == {"plugin.json", "hooks.json", "scripts/alpha/run.sh", "scripts/beta/run.sh"}
    assert json.loads((dest / "plugin.json").read_text(encoding="utf-8")) == {
        "description": "Lifecycle hooks rendered safely by Agent Config Bridge.",
        "name": "agent-config-bridge-hooks",
        "version": "0.1.0",
    }
    assert json.loads((dest / "hooks.json").read_text(encoding="utf-8")) == {
        "alpha": _rendered("alpha", windows=False),
        "beta": _rendered("beta", windows=False),
    }
    assert not any("COMMON_LEAK" in path.read_text(encoding="utf-8") for path in dest.rglob("*") if path.is_file())


def test_render_gemini_package_requires_gemini_document(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=(), hooks=("common-only",))
    config = _config(tmp_path, catalog)
    resolved = resolve_inventory(discover_catalog(config))

    with pytest.raises(RenderError, match="has no gemini/hooks.json"):
        render_gemini_hook_package(
            resolved.hooks_for_target(config.targets[0]),
            "0.1.0",
            resolved.report,
            tmp_path / "package",
            platform=Platform.LINUX,
        )


def test_render_gemini_package_requires_version(tmp_path: Path) -> None:
    config, resolved = _two_hook_catalog(tmp_path)

    with pytest.raises(RenderError):
        render_gemini_hook_package(
            resolved.hooks_for_target(config.targets[0]),
            None,
            resolved.report,
            tmp_path / "package",
            platform=Platform.LINUX,
        )


def test_gemini_package_digest_is_deterministic(tmp_path: Path) -> None:
    config, resolved = _two_hook_catalog(tmp_path)
    first = gemini_hook_package_digest(
        resolved.hooks_for_target(config.targets[0]), "0.1.0", resolved.report, platform=Platform.LINUX
    )
    second = gemini_hook_package_digest(
        resolved.hooks_for_target(config.targets[0]), "0.1.0", resolved.report, platform=Platform.LINUX
    )
    assert first == second

    document = config.catalog / "hooks" / "alpha" / "gemini" / "hooks.json"
    changed = json.loads(document.read_text(encoding="utf-8"))
    changed["alpha"]["SessionStart"][0]["timeout"] = 6
    document.write_text(json.dumps(changed), encoding="utf-8")
    resolved = resolve_inventory(discover_catalog(config))
    assert (
        gemini_hook_package_digest(
            resolved.hooks_for_target(config.targets[0]), "0.1.0", resolved.report, platform=Platform.LINUX
        )
        != first
    )


def test_gemini_targets_do_not_select_the_marketplace(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    gemini = make_config(tmp_path, catalog, product=Product.GEMINI, components=frozenset({Component.HOOKS}))
    claude = make_config(tmp_path, catalog, product=Product.CLAUDE_CODE)
    mixed = replace(gemini, targets=(gemini.targets[0], replace(claude.targets[0], name="claude")))
    assert renderer._selected_products(mixed) == frozenset()

    claude_hooks = replace(claude.targets[0], name="claude", components=frozenset({Component.HOOKS}))
    mixed = replace(gemini, targets=(gemini.targets[0], claude_hooks))
    assert renderer._selected_products(mixed) == frozenset({Product.CLAUDE_CODE})


def test_retention_ignores_gemini_hook_plugin_backups(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    config = replace(
        make_config(tmp_path, catalog, product=Product.GEMINI, components=frozenset({Component.HOOKS})),
        retention=RetentionConfig(marketplace_builds=20, skill_backups=1),
    )
    group = config.state_dir / "backups" / "target" / GEMINI_HOOK_PLUGIN_NAME
    for index in range(3):
        snapshot = group / f"20260723-0000{index:02d}-{index + 1:08x}"
        snapshot.mkdir(parents=True)
        (snapshot / "hooks.json").write_text("{}\n", encoding="utf-8")
        (snapshot / MANAGED_MARKER).write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "source_id": GEMINI_HOOK_SOURCE_ID,
                    "installed_digest": tree_digest(snapshot),
                }
            ),
            encoding="utf-8",
        )

    plan = build_retention_plan(config)

    assert plan.blockers == ()
    assert plan.actions == ()


@pytest.mark.parametrize("char", ["\x01", "\x1b", "\x7f", "\u2028", "\u2029", "\t"])
def test_gemini_validator_rejects_control_characters(tmp_path: Path, char: str) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _gemini_hook(catalog, "alpha", {"alpha": {"SessionStart": [_handler(command=f"run{char}topsecret")]}})

    with pytest.raises(CatalogError, match="control character") as raised:
        discover_catalog(_config(tmp_path, catalog))

    assert "topsecret" not in str(raised.value)


@pytest.mark.parametrize("timeout", [float("inf"), float("nan"), float("-inf")])
def test_gemini_validator_rejects_non_finite_timeout(tmp_path: Path, timeout: float) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    # json.dumps emits Infinity/NaN, which json.loads accepts.
    _gemini_hook(catalog, "alpha", {"alpha": {"SessionStart": [_handler(timeout=timeout)]}})

    with pytest.raises(CatalogError, match="positive number"):
        discover_catalog(_config(tmp_path, catalog))


def _symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except OSError as exc:  # pragma: no cover - host without symlinks
        pytest.skip(f"symlinks unavailable: {exc}")


def test_gemini_scripts_symlink_into_other_overlay_is_rejected(tmp_path: Path) -> None:
    config, resolved = _two_hook_catalog(tmp_path)
    alpha = config.catalog / "hooks" / "alpha"
    _symlink(alpha / "gemini" / "scripts" / "leak.py", alpha / "common" / "scripts" / "x.py")
    resolved = resolve_inventory(discover_catalog(config))

    with pytest.raises(RenderError, match="escapes artifact root"):
        render_gemini_hook_package(
            resolved.hooks_for_target(config.targets[0]),
            "0.1.0",
            resolved.report,
            tmp_path / "package",
            platform=Platform.LINUX,
        )


@pytest.mark.parametrize("kind", ["symlink", "file"])
def test_gemini_scripts_must_be_a_real_directory(tmp_path: Path, kind: str) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _gemini_hook(catalog, "alpha", _valid())
    real = catalog / "hooks" / "alpha" / "elsewhere"
    real.mkdir()
    scripts = catalog / "hooks" / "alpha" / "gemini" / "scripts"
    if kind == "symlink":
        _symlink(scripts, real)
    else:
        scripts.write_text("x\n", encoding="utf-8")

    with pytest.raises(
        CatalogError, match="gemini/scripts must be a real directory|directory symlinks are not supported"
    ):
        discover_catalog(_config(tmp_path, catalog))


def test_render_rejects_non_directory_gemini_scripts(tmp_path: Path) -> None:
    config, resolved = _two_hook_catalog(tmp_path)
    scripts = config.catalog / "hooks" / "beta" / "gemini" / "scripts"
    (scripts / "run.sh").unlink()
    scripts.rmdir()
    scripts.write_text("x\n", encoding="utf-8")

    with pytest.raises(RenderError, match="gemini/scripts must be a real directory"):
        render_gemini_hook_package(
            resolved.hooks_for_target(config.targets[0]),
            "0.1.0",
            resolved.report,
            tmp_path / "package",
            platform=Platform.LINUX,
        )


def test_gemini_hooks_json_symlink_is_rejected(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _gemini_hook(catalog, "alpha", _valid())
    document = catalog / "hooks" / "alpha" / "gemini" / "hooks.json"
    real = catalog / "hooks" / "alpha" / "real.json"
    document.rename(real)
    _symlink(document, real)

    with pytest.raises(CatalogError, match="gemini/hooks.json must be a regular file, not a symlink"):
        discover_catalog(_config(tmp_path, catalog))


def _gemini_backup(config, group: str, index: int, source_id: str | None, target: str = "target") -> None:
    snapshot = config.state_dir / "backups" / target / group / f"20260723-0000{index:02d}-{index + 1:08x}"
    snapshot.mkdir(parents=True)
    (snapshot / "hooks.json").write_text("{}\n", encoding="utf-8")
    if source_id is not None:
        (snapshot / MANAGED_MARKER).write_text(
            json.dumps({"schema_version": 1, "source_id": source_id, "installed_digest": tree_digest(snapshot)}),
            encoding="utf-8",
        )


def test_retention_ignores_gemini_hook_backups_of_removed_targets(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    config = replace(
        make_config(tmp_path, catalog),
        retention=RetentionConfig(marketplace_builds=20, skill_backups=1),
    )
    for index in range(3):
        _gemini_backup(config, GEMINI_HOOK_PLUGIN_NAME, index, GEMINI_HOOK_SOURCE_ID, target="gone")

    plan = build_retention_plan(config)

    assert plan.blockers == ()
    assert plan.actions == ()


@pytest.mark.parametrize("source_id", [None, "skills/agent-config-bridge-hooks"])
def test_retention_blocks_same_named_group_with_foreign_marker(tmp_path: Path, source_id: str | None) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    config = replace(
        make_config(tmp_path, catalog, product=Product.GEMINI, components=frozenset({Component.HOOKS})),
        retention=RetentionConfig(marketplace_builds=20, skill_backups=1),
    )
    _gemini_backup(config, GEMINI_HOOK_PLUGIN_NAME, 0, GEMINI_HOOK_SOURCE_ID)
    _gemini_backup(config, GEMINI_HOOK_PLUGIN_NAME, 1, source_id)

    plan = build_retention_plan(config)

    assert plan.blockers


# --- Task 9: hook-plugin ownership state and planning -------------------------------------------------------------


def _plan_config(tmp_path: Path):
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _gemini_hook(catalog, "alpha", _valid("alpha"))
    config = make_config(
        tmp_path,
        catalog,
        product=Product.GEMINI,
        mode=LinkMode.COPY,
        components=frozenset({Component.HOOKS}),
    )
    return config, discover_catalog(config)


def _hook_actions(plan):
    return [action for action in plan.actions if action.component is Component.HOOKS]


def _plugin_destination(config) -> Path:
    return config.targets[0].config_home / "plugins" / GEMINI_HOOK_PLUGIN_NAME


def _write_marker(destination: Path, digest: str) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    (destination / MANAGED_MARKER).write_text(
        json.dumps({"schema_version": 1, "source_id": GEMINI_HOOK_SOURCE_ID, "installed_digest": digest}),
        encoding="utf-8",
    )


def _installed(config, inventory) -> Path:
    resolved = resolve_inventory(inventory)
    destination = _plugin_destination(config)
    render_gemini_hook_package(
        resolved.hooks_for_target(config.targets[0]),
        inventory.hook_version,
        resolved.report,
        destination,
        platform=config.targets[0].platform,
    )
    digest = tree_digest(destination, ignore_bytecode_caches=True)
    _write_marker(destination, digest)
    return destination


def test_plan_creates_gemini_hook_plugin_copy(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    plan = build_plan(config, inventory)
    resolved = resolve_inventory(inventory)
    target = config.targets[0]

    (action,) = _hook_actions(plan)
    assert action.operation is Operation.COPY
    assert action.disposition is Disposition.CREATE
    assert action.name == GEMINI_HOOK_PLUGIN_NAME
    assert action.destination == _plugin_destination(config)
    assert action.source == inventory.root / "hooks"
    assert action.source_id == "hooks/gemini-plugin"
    assert action.source_digest == gemini_hook_package_digest(
        resolved.hooks_for_target(target), inventory.hook_version, resolved.report, platform=target.platform
    )
    assert not any(a.target == "marketplace" for a in plan.actions)
    assert plan.commands == ()
    assert not any("plugin registration" in warning for warning in plan.warnings)


def test_plan_reviews_gemini_hook_commands(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    plan = build_plan(config, inventory)
    assert (
        "target: hook alpha/gemini group='alpha' event=SessionStart type='command' "
        "command='sh \"$PLUGIN_ROOT/scripts/alpha/run.sh\"'" in plan.reviews
    )


def test_unmarked_plugin_directory_is_unowned_conflict(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    destination = _plugin_destination(config)
    destination.mkdir(parents=True)
    (destination / "plugin.json").write_text("{}", encoding="utf-8")

    (action,) = _hook_actions(build_plan(config, inventory))
    assert action.disposition is Disposition.CONFLICT
    assert action.detail == "hook plugin directory has no bridge provenance marker"


def test_marked_directory_without_state_is_conflict(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    _installed(config, inventory)

    (action,) = _hook_actions(build_plan(config, inventory))
    assert action.disposition is Disposition.CONFLICT
    assert action.detail == "existing hook plugin directory has no matching target ownership state"


def test_owned_plugin_noop_drift_and_update(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    target = config.targets[0]
    destination = _installed(config, inventory)
    write_hook_plugin_state(config, target, HookPluginState(GEMINI_HOOK_PLUGIN_NAME, GEMINI_HOOK_SOURCE_ID))

    (action,) = _hook_actions(build_plan(config, inventory))
    assert action.disposition is Disposition.NOOP

    (destination / "extra.txt").write_text("drift", encoding="utf-8")
    (action,) = _hook_actions(build_plan(config, inventory))
    assert action.disposition is Disposition.CONFLICT
    assert action.detail == "managed copy was modified after installation"
    (destination / "extra.txt").unlink()

    document = inventory.root / "hooks" / "alpha" / "gemini" / "hooks.json"
    changed = _valid("alpha")
    changed["alpha"]["SessionStart"][0]["timeout"] = 9  # type: ignore[index]
    document.write_text(json.dumps(changed), encoding="utf-8")
    (inventory.root / "hooks" / ".version").write_text("0.2.0\n", encoding="utf-8")
    (action,) = _hook_actions(build_plan(config, discover_catalog(config)))
    assert action.disposition is Disposition.UPDATE
    assert action.link_mode is LinkMode.COPY


def _change_alpha(inventory) -> None:
    changed = _valid("alpha")
    changed["alpha"]["SessionStart"][0]["timeout"] = 9  # type: ignore[index]
    (inventory.root / "hooks" / "alpha" / "gemini" / "hooks.json").write_text(json.dumps(changed), encoding="utf-8")


def test_changed_content_without_version_bump_is_conflict(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    _own(config, inventory)
    _change_alpha(inventory)

    (action,) = _hook_actions(build_plan(config, discover_catalog(config)))
    assert action.disposition is Disposition.CONFLICT
    assert action.detail == "hook plugin content changed without a catalog/hooks/.version bump"


def test_changed_content_with_version_bump_updates(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    _own(config, inventory)
    _change_alpha(inventory)
    (inventory.root / "hooks" / ".version").write_text("0.2.0\n", encoding="utf-8")

    (action,) = _hook_actions(build_plan(config, discover_catalog(config)))
    assert action.disposition is Disposition.UPDATE


@pytest.mark.parametrize("kind", ["missing", "garbage", "symlink", "oversized"])
def test_unreadable_installed_plugin_json_is_conflict_on_change(tmp_path: Path, kind: str) -> None:
    config, inventory = _plan_config(tmp_path)
    destination = _own(config, inventory)
    plugin_json = destination / "plugin.json"
    # Rewrite plugin.json, then re-seal the marker so only the version rule can object.
    if kind == "missing":
        plugin_json.unlink()
    elif kind == "garbage":
        plugin_json.write_text("{nope", encoding="utf-8")
    elif kind == "oversized":
        plugin_json.write_text('{"version": "' + "9" * 100_000 + '"}', encoding="utf-8")
    else:
        plugin_json.unlink()
        other = tmp_path / "other.json"
        other.write_text('{"version": "0.2.0"}', encoding="utf-8")
        try:
            plugin_json.symlink_to(other)
        except OSError as exc:  # pragma: no cover - platform without symlinks
            pytest.skip(f"symlinks unavailable: {exc}")
    _write_marker(destination, tree_digest(destination, ignore_bytecode_caches=True))
    _change_alpha(inventory)

    (action,) = _hook_actions(build_plan(config, discover_catalog(config)))
    assert action.disposition is Disposition.CONFLICT
    assert "plugin.json" in action.detail


def test_deselected_plugin_removal_and_foreign_directory(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    target = config.targets[0]
    deselected = replace(config, targets=(replace(target, components=frozenset()),))

    # A foreign directory without state is never ours: no action.
    destination = _plugin_destination(config)
    destination.mkdir(parents=True)
    assert _hook_actions(build_plan(deselected, inventory)) == []

    destination.rmdir()
    destination = _installed(config, inventory)
    write_hook_plugin_state(config, target, HookPluginState(GEMINI_HOOK_PLUGIN_NAME, GEMINI_HOOK_SOURCE_ID))
    (action,) = _hook_actions(build_plan(deselected, inventory))
    assert action.operation is Operation.REMOVE
    assert action.disposition is Disposition.REMOVE

    (destination / "extra.txt").write_text("drift", encoding="utf-8")
    (action,) = _hook_actions(build_plan(deselected, inventory))
    assert action.disposition is Disposition.CONFLICT

    shutil.rmtree(destination)
    (action,) = _hook_actions(build_plan(deselected, inventory))
    assert action.disposition is Disposition.NOOP


def test_plan_never_touches_hooks_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config, inventory = _plan_config(tmp_path)
    hooks_json = config.targets[0].config_home / "hooks.json"
    hooks_json.parent.mkdir(parents=True, exist_ok=True)
    hooks_json.write_text('{"orca-status": {}}', encoding="utf-8")
    before = hooks_json.read_bytes()
    reads: list[Path] = []
    original_bytes, original_text = Path.read_bytes, Path.read_text

    def record_bytes(self: Path) -> bytes:
        reads.append(self)
        return original_bytes(self)

    def record_text(self: Path, *args: object, **kwargs: object) -> str:
        reads.append(self)
        return original_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_bytes", record_bytes)
    monkeypatch.setattr(Path, "read_text", record_text)
    build_plan(config, inventory)

    assert hooks_json not in reads
    assert hooks_json.read_bytes() == before


def test_hook_plugin_state_round_trip(tmp_path: Path) -> None:
    config, _ = _plan_config(tmp_path)
    target = config.targets[0]
    state = HookPluginState(GEMINI_HOOK_PLUGIN_NAME, GEMINI_HOOK_SOURCE_ID)
    assert read_hook_plugin_state(config, target) is None

    write_hook_plugin_state(config, target, state)
    assert read_hook_plugin_state(config, target) == state
    assert find_orphaned_target_states(replace(config, targets=(replace(target, name="other"),))) == ("target",)

    moved = replace(target, config_home=target.config_home.parent / "elsewhere")
    with pytest.raises(BridgeStateError):
        read_hook_plugin_state(config, moved)

    write_hook_plugin_state(config, target, None)
    assert read_hook_plugin_state(config, target) is None
    assert not hook_plugin_state_path(config, target).exists()


def test_hook_plugin_state_rejects_foreign_identity_fields(tmp_path: Path) -> None:
    config, _ = _plan_config(tmp_path)
    target = config.targets[0]
    write_hook_plugin_state(config, target, HookPluginState(GEMINI_HOOK_PLUGIN_NAME, GEMINI_HOOK_SOURCE_ID))
    path = hook_plugin_state_path(config, target)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["plugin"] = "something-else"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(BridgeStateError):
        read_hook_plugin_state(config, target)


def test_desired_plugin_names_empty_for_gemini(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    resolved = resolve_inventory(inventory)
    target = config.targets[0]
    assert desired_plugin_names(target, inventory, resolved.hooks_for_target(target)) == ()


def test_gemini_package_uses_target_gated_hooks(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _gemini_hook(catalog, "alpha", _valid("alpha"))
    _gemini_hook(catalog, "beta", _valid("beta"))
    governance = catalog / "governance"
    governance.mkdir()
    (governance / "policy.toml").write_text('schema_version = 1\nmode = "required"\n', encoding="utf-8")
    for name, platform in (("alpha", "linux"), ("beta", "windows")):
        (governance / f"hook-{name}.toml").write_text(
            f'id = "hook-{name}"\ncapability_kind = "event-handler"\ndelivery = "plugin"\nlifecycle = "active"\n'
            'failure_policy = "advisory"\nowner = "test"\nlast_reviewed = "2026-11-01"\n'
            '[distribution]\nredistribution = "blocked"\n'
            f'[[targets]]\nproduct = "gemini"\nplatform = "{platform}"\nsurfaces = ["cli"]\n'
            f'[[artifacts]]\nref = "hooks/{name}"\n[artifacts.provenance]\norigin = "local-original"\n',
            encoding="utf-8",
        )
    base = make_config(
        tmp_path,
        catalog,
        product=Product.GEMINI,
        mode=LinkMode.COPY,
        components=frozenset({Component.HOOKS}),
    )
    linux = replace(base.targets[0], name="linux", surfaces=frozenset({Surface.CLI}))
    windows = replace(
        linux,
        name="windows",
        platform=Platform.WINDOWS,
        config_home=linux.config_home.parent / "win-config",
    )
    config = replace(base, targets=(linux, windows))
    inventory = discover_catalog(config)
    resolved = resolve_inventory(inventory)

    plan = build_plan(config, inventory)

    by_target = {action.target: action for action in _hook_actions(plan)}
    for target, hook in ((linux, "alpha"), (windows, "beta")):
        (gated,) = resolved.hooks_for_target(target)
        assert gated.name == hook
        assert by_target[target.name].source_digest == gemini_hook_package_digest(
            (gated,), inventory.hook_version, resolved.report, platform=target.platform
        )


# --- Task 9 correction round -----------------------------------------------------------------------------------


def _own(config, inventory) -> Path:
    destination = _installed(config, inventory)
    write_hook_plugin_state(config, config.targets[0], HookPluginState(GEMINI_HOOK_PLUGIN_NAME, GEMINI_HOOK_SOURCE_ID))
    return destination


def _deselected(config):
    return replace(config, targets=(replace(config.targets[0], components=frozenset()),))


def _symlink_to(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError as exc:  # pragma: no cover - platform without symlinks
        pytest.skip(f"symlinks unavailable: {exc}")


@pytest.mark.parametrize("removal", [False, True])
def test_symlinked_plugins_parent_is_conflict(tmp_path: Path, removal: bool) -> None:
    config, inventory = _plan_config(tmp_path)
    if removal:
        _own(config, inventory)
    outside = tmp_path / "outside"
    if removal:
        shutil.move(str(_plugin_destination(config).parent), str(outside))
    else:
        outside.mkdir()
    plugins = config.targets[0].config_home / "plugins"
    if plugins.exists():
        shutil.rmtree(plugins)
    _symlink_to(plugins, outside)
    effective = _deselected(config) if removal else config

    (action,) = _hook_actions(build_plan(effective, inventory))
    assert action.disposition is Disposition.CONFLICT
    assert action.detail == "plugins parent has an unsupported type"


def test_symlinked_config_home_is_conflict(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    target = config.targets[0]
    real = tmp_path / "real-config"
    (real / "plugins").mkdir(parents=True)
    _symlink_to(target.config_home, real)

    (action,) = _hook_actions(build_plan(config, inventory))
    assert action.disposition is Disposition.CONFLICT
    assert action.detail == "plugins parent has an unsupported type"


def test_plugins_parent_regular_file_is_conflict(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    plugins = config.targets[0].config_home / "plugins"
    plugins.parent.mkdir(parents=True, exist_ok=True)
    plugins.write_text("x", encoding="utf-8")

    (action,) = _hook_actions(build_plan(config, inventory))
    assert action.disposition is Disposition.CONFLICT
    assert action.detail == "plugins parent has an unsupported type"


@pytest.mark.parametrize("removal", [False, True])
@pytest.mark.parametrize("kind", ["symlink", "file"])
def test_plugin_destination_wrong_type_is_conflict(tmp_path: Path, removal: bool, kind: str) -> None:
    config, inventory = _plan_config(tmp_path)
    if removal:
        write_hook_plugin_state(
            config, config.targets[0], HookPluginState(GEMINI_HOOK_PLUGIN_NAME, GEMINI_HOOK_SOURCE_ID)
        )
    destination = _plugin_destination(config)
    if kind == "symlink":
        real = tmp_path / "real"
        real.mkdir()
        _symlink_to(destination, real)
    else:
        destination.parent.mkdir(parents=True)
        destination.write_text("x", encoding="utf-8")
    effective = _deselected(config) if removal else config

    (action,) = _hook_actions(build_plan(effective, inventory))
    assert action.disposition is Disposition.CONFLICT
    assert action.detail == "hook plugin destination exists with an unsupported type"


def test_marker_with_other_source_is_conflict(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    destination = _own(config, inventory)
    marker = destination / MANAGED_MARKER
    payload = json.loads(marker.read_text(encoding="utf-8"))
    payload["source_id"] = "skills/other"
    marker.write_text(json.dumps(payload), encoding="utf-8")

    (action,) = _hook_actions(build_plan(config, inventory))
    assert action.disposition is Disposition.CONFLICT
    assert action.detail == "hook plugin directory belongs to a different source"

    (action,) = _hook_actions(build_plan(_deselected(config), inventory))
    assert action.disposition is Disposition.CONFLICT
    assert action.detail == "previously managed hook plugin marker belongs to another source"


def test_removal_with_marker_deleted_is_conflict(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    destination = _own(config, inventory)
    (destination / MANAGED_MARKER).unlink()

    (action,) = _hook_actions(build_plan(_deselected(config), inventory))
    assert action.disposition is Disposition.CONFLICT
    assert action.detail == "previously managed hook plugin lost its bridge provenance marker"


def test_claude_target_with_gemini_plugins_state_raises(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    gemini = make_config(tmp_path, catalog, product=Product.GEMINI, components=frozenset({Component.HOOKS}))
    target = gemini.targets[0]
    claude_target = replace(target, product=Product.CLAUDE_CODE, components=frozenset({Component.SKILLS}))
    claude = replace(gemini, targets=(claude_target,))
    # Ownership records written while the target was claude-code ...
    write_registered_plugins(claude, claude_target, ("x",))
    write_settings_state(
        claude, claude_target, SettingsState(True, (), (SettingStateEntry("settings/x", ("a",), "d"),))
    )
    # ... then the same target name is switched to gemini.
    switched = replace(gemini, targets=(replace(target, components=frozenset()),))
    with pytest.raises(BridgeStateError, match="restore the previous target identity"):
        build_plan(switched, discover_catalog(switched))


@pytest.mark.parametrize("which", ["plugins", "settings"])
def test_claude_state_switched_to_gemini_raises(tmp_path: Path, which: str) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    config = make_config(tmp_path, catalog, product=Product.GEMINI, components=frozenset({Component.HOOKS}))
    target = config.targets[0]
    claude_target = replace(target, product=Product.CLAUDE_CODE, components=frozenset({Component.SKILLS}))
    claude = replace(config, targets=(claude_target,))
    if which == "plugins":
        write_registered_plugins(claude, claude_target, ("x",))
    else:
        write_settings_state(
            claude, claude_target, SettingsState(True, (), (SettingStateEntry("settings/x", ("a",), "d"),))
        )
    switched = replace(config, targets=(replace(target, components=frozenset()),))
    with pytest.raises(BridgeStateError, match="restore the previous target identity"):
        build_plan(switched, discover_catalog(switched))


def test_codex_target_with_gemini_hook_state_raises(tmp_path: Path) -> None:
    config, _ = _plan_config(tmp_path)
    target = config.targets[0]
    write_hook_plugin_state(config, target, HookPluginState(GEMINI_HOOK_PLUGIN_NAME, GEMINI_HOOK_SOURCE_ID))
    codex_target = replace(target, product=Product.CODEX, components=frozenset({Component.SKILLS}))
    switched = replace(config, targets=(codex_target,))
    with pytest.raises(BridgeStateError, match="restore the previous target identity"):
        build_plan(switched, discover_catalog(switched))


def test_hook_plugin_state_rejects_boolean_schema_version(tmp_path: Path) -> None:
    config, _ = _plan_config(tmp_path)
    target = config.targets[0]
    write_hook_plugin_state(config, target, HookPluginState(GEMINI_HOOK_PLUGIN_NAME, GEMINI_HOOK_SOURCE_ID))
    path = hook_plugin_state_path(config, target)
    path.write_text(path.read_text(encoding="utf-8").replace('"schema_version": 1', '"schema_version": true'))
    with pytest.raises(BridgeStateError):
        read_hook_plugin_state(config, target)


def test_plan_never_opens_hooks_json_with_owned_plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config, inventory = _plan_config(tmp_path)
    _own(config, inventory)
    hooks_json = config.targets[0].config_home / "hooks.json"
    hooks_json.write_text('{"orca-status": {}}', encoding="utf-8")
    before = hooks_json.read_bytes()
    real_open, real_path_open = builtins.open, Path.open

    def guard(path: object) -> None:
        if os.fspath(path) == os.fspath(hooks_json):  # type: ignore[call-overload]
            raise AssertionError("plan opened hooks.json")

    def fake_open(file: object, *args: object, **kwargs: object):
        guard(file)
        return real_open(file, *args, **kwargs)  # type: ignore[call-overload]

    def fake_path_open(self: Path, *args: object, **kwargs: object):
        guard(self)
        return real_path_open(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "open", fake_open)
    monkeypatch.setattr(Path, "open", fake_path_open)
    for effective in (config, _deselected(config)):
        build_plan(effective, inventory)
    monkeypatch.undo()
    assert hooks_json.read_bytes() == before


def test_gemini_non_host_platform_emits_no_registration_warning(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    target = replace(config.targets[0], platform=Platform.WINDOWS)
    windows = replace(config, targets=(target,))

    plan = build_plan(windows, inventory)

    assert _hook_actions(plan)
    assert not any("plugin registration" in warning for warning in plan.warnings)
    assert plan.commands == ()


def test_removal_with_state_and_unmarked_user_directory_is_conflict(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    write_hook_plugin_state(config, config.targets[0], HookPluginState(GEMINI_HOOK_PLUGIN_NAME, GEMINI_HOOK_SOURCE_ID))
    destination = _plugin_destination(config)
    destination.mkdir(parents=True)
    (destination / "plugin.json").write_text("{}", encoding="utf-8")

    (action,) = _hook_actions(build_plan(_deselected(config), inventory))
    assert action.disposition is Disposition.CONFLICT


def test_gemini_windows_target_reads_claude_plugins_state_identity(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    config = make_config(tmp_path, catalog, product=Product.GEMINI, components=frozenset({Component.HOOKS}))
    target = replace(config.targets[0], platform=Platform.WINDOWS)
    claude_target = replace(target, product=Product.CLAUDE_CODE, components=frozenset({Component.SKILLS}))
    write_registered_plugins(replace(config, targets=(claude_target,)), claude_target, ("x",))
    windows = replace(config, targets=(target,))
    with pytest.raises(BridgeStateError, match="identity does not match"):
        build_plan(windows, discover_catalog(windows))


# --- Task 10: apply, update, and remove the gemini hook plugin -------------------------------------------------


def _apply(config, inventory):
    plan = build_plan(config, inventory)
    return plan, apply_plan(config, inventory, plan)


def test_apply_installs_plugin_with_marker_and_state(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    target = config.targets[0]
    hooks_json = target.config_home / "hooks.json"
    hooks_json.parent.mkdir(parents=True, exist_ok=True)
    hooks_json.write_text('{"orca-status": {}}', encoding="utf-8")
    before = hooks_json.read_bytes()

    plan, _ = _apply(config, inventory)

    (action,) = _hook_actions(plan)
    destination = _plugin_destination(config)
    assert (destination / "plugin.json").is_file()
    assert (destination / "hooks.json").is_file()
    marker = read_managed_marker(destination)
    assert marker is not None
    assert marker["source_id"] == GEMINI_HOOK_SOURCE_ID
    assert marker["installed_digest"] == action.source_digest
    assert read_hook_plugin_state(config, target) == HookPluginState(GEMINI_HOOK_PLUGIN_NAME, GEMINI_HOOK_SOURCE_ID)
    (replan,) = _hook_actions(build_plan(config, inventory))
    assert replan.disposition is Disposition.NOOP
    assert hooks_json.read_bytes() == before
    assert not (config.state_dir / "builds").exists()
    assert not (config.state_dir / "marketplace").exists()


def test_apply_installs_rendered_package_not_raw_catalog(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    (inventory.root / "hooks" / "alpha" / "common").mkdir(parents=True, exist_ok=True)
    (inventory.root / "hooks" / "alpha" / "common" / "raw.txt").write_text("raw", encoding="utf-8")
    inventory = discover_catalog(config)

    _apply(config, inventory)

    destination = _plugin_destination(config)
    assert not (destination / "alpha").exists()
    assert not (destination / "common").exists()
    assert _files(destination) >= {"plugin.json", "hooks.json"}
    assert not (destination / "raw.txt").exists()


def test_apply_updates_after_version_bump_and_keeps_backup(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    _apply(config, inventory)
    (inventory.root / "hooks" / ".version").write_text("0.2.0\n", encoding="utf-8")
    inventory = discover_catalog(config)

    plan = build_plan(config, inventory)
    (action,) = _hook_actions(plan)
    assert action.disposition is Disposition.UPDATE
    apply_plan(config, inventory, plan)

    destination = _plugin_destination(config)
    assert json.loads((destination / "plugin.json").read_text(encoding="utf-8"))["version"] == "0.2.0"
    backups = list((config.state_dir / "backups" / config.targets[0].name / GEMINI_HOOK_PLUGIN_NAME).iterdir())
    assert len(backups) == 1
    (replan,) = _hook_actions(build_plan(config, inventory))
    assert replan.disposition is Disposition.NOOP


def test_apply_refuses_when_catalog_changes_after_plan(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    plan = build_plan(config, inventory)
    changed = _valid("alpha")
    changed["alpha"]["SessionStart"][0]["timeout"] = 9  # type: ignore[index]
    (inventory.root / "hooks" / "alpha" / "gemini" / "hooks.json").write_text(json.dumps(changed), encoding="utf-8")

    with pytest.raises(ApplyError):
        apply_plan(config, discover_catalog(config), plan)

    assert not _plugin_destination(config).exists()


def test_apply_rejects_package_whose_digest_differs_from_the_plan(tmp_path: Path) -> None:
    """The re-render inside apply is verified against the planned digest, independent of the stale-plan check."""

    config, inventory = _plan_config(tmp_path)
    plan = build_plan(config, inventory)
    real_render = applier_module.render_gemini_hook_package

    def tampering_render(hooks, hook_version, report, destination, **kwargs):  # type: ignore[no-untyped-def]
        real_render(hooks, hook_version, report, destination, **kwargs)
        (destination / "hooks.json").write_text("{}\n", encoding="utf-8")

    applier_module.render_gemini_hook_package = tampering_render  # type: ignore[assignment]
    try:
        with pytest.raises(FilesystemError, match="changed after planning"):
            apply_plan(config, inventory, plan)
    finally:
        applier_module.render_gemini_hook_package = real_render
    assert not _plugin_destination(config).exists()
    assert read_hook_plugin_state(config, config.targets[0]) is None


def test_apply_removes_deselected_plugin(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    _apply(config, inventory)
    deselected = _deselected(config)

    plan = build_plan(deselected, inventory)
    (action,) = _hook_actions(plan)
    assert action.disposition is Disposition.REMOVE
    apply_plan(deselected, inventory, plan)

    assert not _plugin_destination(config).exists()
    assert read_hook_plugin_state(config, config.targets[0]) is None
    backups = list((config.state_dir / "backups" / config.targets[0].name / GEMINI_HOOK_PLUGIN_NAME).iterdir())
    assert len(backups) == 1


def test_apply_removal_refuses_symlinked_plugins_parent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config, inventory = _plan_config(tmp_path)
    _apply(config, inventory)
    deselected = _deselected(config)
    plan = build_plan(deselected, inventory)
    plugins = config.targets[0].config_home / "plugins"
    outside = tmp_path / "outside"
    shutil.move(str(plugins), str(outside))
    _symlink_to(plugins, outside)
    # The swap happens after the fresh-plan check passed; model that race by pinning the fresh plan.
    monkeypatch.setattr(applier_module, "build_plan", lambda *args, **kwargs: plan)

    with pytest.raises(ApplyError, match="plugins parent"):
        apply_plan(deselected, inventory, plan)
    assert (outside / GEMINI_HOOK_PLUGIN_NAME).exists()


def test_create_checkpoints_state_before_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config, inventory = _plan_config(tmp_path)
    plan = build_plan(config, inventory)
    seen: list[HookPluginState | None] = []

    def failing_copy(*args: object, **kwargs: object) -> None:
        seen.append(read_hook_plugin_state(config, config.targets[0]))
        raise FilesystemError("boom")

    monkeypatch.setattr(applier_module, "apply_copy", failing_copy)
    with pytest.raises(FilesystemError):
        apply_plan(config, inventory, plan)

    assert seen == [HookPluginState(GEMINI_HOOK_PLUGIN_NAME, GEMINI_HOOK_SOURCE_ID)]
    assert read_hook_plugin_state(config, config.targets[0]) is None
    assert not _plugin_destination(config).exists()


def test_crash_after_copy_keeps_ownership_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config, inventory = _plan_config(tmp_path)
    plan = build_plan(config, inventory)
    real_copy = applier_module.apply_copy

    def copy_then_interrupt(*args: object, **kwargs: object) -> None:
        real_copy(*args, **kwargs)  # type: ignore[arg-type]
        raise KeyboardInterrupt

    monkeypatch.setattr(applier_module, "apply_copy", copy_then_interrupt)
    with pytest.raises(KeyboardInterrupt):
        apply_plan(config, inventory, plan)
    monkeypatch.undo()

    assert read_hook_plugin_state(config, config.targets[0]) is not None
    (action,) = _hook_actions(build_plan(config, inventory))
    assert action.disposition is Disposition.NOOP


def test_drifted_plugin_blocks_apply(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    _apply(config, inventory)
    installed = _plugin_destination(config) / "hooks.json"
    installed.write_text(installed.read_text(encoding="utf-8") + "\n// drift\n", encoding="utf-8")
    kept = installed.read_bytes()

    plan = build_plan(config, inventory)
    (action,) = _hook_actions(plan)
    assert action.disposition is Disposition.CONFLICT
    with pytest.raises(ApplyError):
        apply_plan(config, inventory, plan)
    assert installed.read_bytes() == kept


def test_removal_never_deletes_a_modified_directory(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    _apply(config, inventory)
    deselected = _deselected(config)
    plan = build_plan(deselected, inventory)
    extra = _plugin_destination(config) / "user-note.txt"
    extra.write_text("mine", encoding="utf-8")

    # A modification after planning is caught by the stale-plan check ...
    with pytest.raises(ApplyError):
        apply_plan(deselected, inventory, plan)
    assert extra.exists()
    # ... and one before planning is a planned conflict.
    (action,) = _hook_actions(build_plan(deselected, inventory))
    assert action.disposition is Disposition.CONFLICT
    with pytest.raises(ApplyError):
        apply_plan(deselected, inventory, build_plan(deselected, inventory))
    assert extra.exists()
    assert read_hook_plugin_state(config, config.targets[0]) is not None


def test_final_loop_clears_state_when_plugin_already_absent(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    _apply(config, inventory)
    shutil.rmtree(_plugin_destination(config))
    deselected = _deselected(config)

    plan = build_plan(deselected, inventory)
    (action,) = _hook_actions(plan)
    assert action.disposition is Disposition.NOOP
    apply_plan(deselected, inventory, plan)

    assert read_hook_plugin_state(config, config.targets[0]) is None


def test_remove_branch_clears_state_before_final_loop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config, inventory = _plan_config(tmp_path)
    _apply(config, inventory)
    deselected = _deselected(config)
    plan = build_plan(deselected, inventory)

    def stop_before_final_reconciliation(*args: object, **kwargs: object) -> None:
        raise RuntimeError("stop")

    monkeypatch.setattr(applier_module, "write_skill_state", stop_before_final_reconciliation)
    with pytest.raises(RuntimeError, match="stop"):
        apply_plan(deselected, inventory, plan)

    assert not _plugin_destination(config).exists()
    assert read_hook_plugin_state(config, config.targets[0]) is None


def test_interrupted_staging_leaves_no_temp_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_config_bridge import filesystem

    config, inventory = _plan_config(tmp_path)
    plan = build_plan(config, inventory)
    real_copytree = shutil.copytree

    def copy_then_interrupt(*args: object, **kwargs: object) -> None:
        real_copytree(*args, **kwargs)  # type: ignore[arg-type]
        raise KeyboardInterrupt

    monkeypatch.setattr(filesystem.shutil, "copytree", copy_then_interrupt)
    with pytest.raises(KeyboardInterrupt):
        apply_plan(config, inventory, plan)
    monkeypatch.undo()

    plugins = _plugin_destination(config).parent
    assert not _plugin_destination(config).exists()
    assert [entry.name for entry in plugins.iterdir()] == []


def test_staging_cleanup_never_follows_symlinks_or_touches_other_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_config_bridge import filesystem

    config, inventory = _plan_config(tmp_path)
    plan = build_plan(config, inventory)
    plugins = _plugin_destination(config).parent
    plugins.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    _symlink_to(plugins / f".{GEMINI_HOOK_PLUGIN_NAME}.agentbridge.link.tmp", outside)
    other = plugins / ".other.agentbridge.x.tmp"
    other.mkdir()

    def interrupt(*args: object, **kwargs: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(filesystem.shutil, "copytree", interrupt)
    with pytest.raises(KeyboardInterrupt):
        apply_plan(config, inventory, plan)
    monkeypatch.undo()

    assert (outside / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert other.is_dir()


def test_apply_rechecks_plugins_parent_before_writing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config, inventory = _plan_config(tmp_path)
    plan = build_plan(config, inventory)
    plugins = _plugin_destination(config).parent
    outside = tmp_path / "outside"
    outside.mkdir()
    victim = outside / f".{GEMINI_HOOK_PLUGIN_NAME}.agentbridge.{'0' * 32}.tmp"
    victim.mkdir()
    (victim / "keep").write_text("user data", encoding="utf-8")
    real_render = applier_module.render_gemini_hook_package

    def render_then_swap(hooks, hook_version, report, destination, **kwargs):  # type: ignore[no-untyped-def]
        real_render(hooks, hook_version, report, destination, **kwargs)
        _symlink_to(plugins, outside)

    monkeypatch.setattr(applier_module, "render_gemini_hook_package", render_then_swap)
    with pytest.raises(ApplyError, match="plugins"):
        apply_plan(config, inventory, plan)

    # Nothing is written through the swapped link, and cleanup never deletes through it.
    assert sorted(path.name for path in outside.iterdir()) == [victim.name]
    assert (victim / "keep").read_text(encoding="utf-8") == "user data"


# --- Per-OS rendering (agy runs hooks with /bin/sh on Linux and cmd.exe on Windows) ------------------------------


def _tool_group(**overrides: object) -> dict[str, object]:
    group: dict[str, object] = {"matcher": "*", "hooks": [_handler()]}
    group.update(overrides)
    return group


def test_catalog_accepts_plugin_root_and_tool_matcher_groups(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    handler = _handler(
        command='sh "${PLUGIN_ROOT}/scripts/alpha/guard.sh" "$PLUGIN_DATA"',
        commandWindows='"%PLUGIN_ROOT%\\scripts\\alpha\\guard.cmd" "%PLUGIN_DATA%"',
    )
    document = {
        "alpha": {
            "SessionStart": [handler],
            "PreToolUse": [{"matcher": "run_command", "hooks": [handler]}],
            "PostToolUse": [_tool_group()],
        }
    }
    _gemini_hook(catalog, "alpha", document)

    inventory = discover_catalog(_config(tmp_path, catalog))

    assert [hook.name for hook in inventory.hooks] == ["alpha"]


@pytest.mark.parametrize(
    ("document", "match"),
    [
        ({"alpha": {"PreToolUse": [_handler()]}}, "agy ignores bare tool-event handlers"),
        ({"alpha": {"PostToolUse": [_tool_group(matcher="")]}}, "matcher must be a non-empty string"),
        ({"alpha": {"PreToolUse": [{"hooks": [_handler()]}]}}, "matcher must be a non-empty string"),
        ({"alpha": {"PreToolUse": [_tool_group(hooks=[])]}}, "hooks must be a non-empty array"),
        ({"alpha": {"PreToolUse": [_tool_group(extra=1)]}}, "unsupported matcher group keys: extra"),
        ({"alpha": {"PreToolUse": ["x"]}}, "must be a matcher group object"),
        ({"alpha": {"PreToolUse": [_tool_group(hooks=[_handler(type="http")])]}}, "type must be 'command'"),
        ({"alpha": {"SessionStart": [_tool_group()]}}, "unsupported handler keys: hooks, matcher"),
        (
            {"alpha": {"SessionStart": [_handler(command='"%PLUGIN_ROOT%\\run.cmd"')]}},
            "cmd.exe %VARIABLE% reference",
        ),
        (
            {"alpha": {"SessionStart": [_handler(commandWindows='sh "$PLUGIN_ROOT/run.sh"')]}},
            "commandWindows uses a \\$VARIABLE reference",
        ),
        (
            {"alpha": {"SessionStart": [_handler(commandWindows="${PLUGIN_DATA}\\x.cmd")]}},
            "commandWindows uses a \\$VARIABLE reference",
        ),
        ({"alpha": {"SessionStart": [_handler(commandWindows="")]}}, "commandWindows must be a non-empty string"),
        ({"alpha": {"SessionStart": [_handler(commandWindows=3)]}}, "commandWindows must be a non-empty string"),
        (
            {"alpha": {"SessionStart": [_handler(commandWindows="%CLAUDE_PLUGIN_ROOT%\\x.cmd")]}},
            "commandWindows references another product's plugin-root variable",
        ),
        ({"alpha": {"SessionStart": [_handler(commandWindows="a\x00b")]}}, "commandWindows contains a control"),
    ],
)
def test_catalog_rejects_invalid_per_os_gemini_hooks(tmp_path: Path, document: object, match: str) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _gemini_hook(catalog, "alpha", document)

    with pytest.raises(CatalogError, match=match):
        discover_catalog(_config(tmp_path, catalog))


def test_powershell_env_reference_is_allowed_in_command_windows(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    command = 'powershell.exe -NoProfile -Command "& (Join-Path $env:PLUGIN_ROOT scripts\\alpha\\run.ps1)"'
    _gemini_hook(catalog, "alpha", {"alpha": {"Stop": [_handler(commandWindows=command)]}})

    assert [hook.name for hook in discover_catalog(_config(tmp_path, catalog)).hooks] == ["alpha"]


def _per_os_catalog(tmp_path: Path):
    catalog = make_catalog(tmp_path / "catalog", skills=())
    handler = {
        "type": "command",
        "command": 'sh "$PLUGIN_ROOT/scripts/alpha/guard.sh"',
        "commandWindows": '"%PLUGIN_ROOT%\\scripts\\alpha\\guard.cmd"',
        "timeout": 5,
    }
    _gemini_hook(
        catalog,
        "alpha",
        {"alpha": {"SessionStart": [handler], "PreToolUse": [{"matcher": "run_command", "hooks": [handler]}]}},
        scripts={"guard.sh": "exit 0\n", "guard.cmd": "@exit /b 0\r\n"},
    )
    config = _config(tmp_path, catalog)
    return config, resolve_inventory(discover_catalog(config))


@pytest.mark.parametrize(
    ("platform", "command"),
    [
        (Platform.LINUX, 'sh "$PLUGIN_ROOT/scripts/alpha/guard.sh"'),
        (Platform.WINDOWS, '"%PLUGIN_ROOT%\\scripts\\alpha\\guard.cmd"'),
    ],
)
def test_render_gemini_package_selects_command_for_target_os(tmp_path: Path, platform: Platform, command: str) -> None:
    config, resolved = _per_os_catalog(tmp_path)
    dest = tmp_path / "package"

    render_gemini_hook_package(
        resolved.hooks_for_target(config.targets[0]), "0.1.0", resolved.report, dest, platform=platform
    )

    handler = {"type": "command", "command": command, "timeout": 5}
    assert json.loads((dest / "hooks.json").read_text(encoding="utf-8")) == {
        "alpha": {"SessionStart": [handler], "PreToolUse": [{"matcher": "run_command", "hooks": [handler]}]}
    }
    assert "commandWindows" not in (dest / "hooks.json").read_text(encoding="utf-8")
    assert _files(dest) >= {"scripts/alpha/guard.sh", "scripts/alpha/guard.cmd"}


def test_gemini_package_digest_differs_per_os(tmp_path: Path) -> None:
    config, resolved = _per_os_catalog(tmp_path)
    hooks = resolved.hooks_for_target(config.targets[0])

    linux = gemini_hook_package_digest(hooks, "0.1.0", resolved.report, platform=Platform.LINUX)
    windows = gemini_hook_package_digest(hooks, "0.1.0", resolved.report, platform=Platform.WINDOWS)

    assert linux != windows


def test_render_gemini_package_requires_command_windows_for_windows(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _gemini_hook(catalog, "alpha", {"alpha": {"PostToolUse": [_tool_group(hooks=[_handler(command="topsecret")])]}})
    config = _config(tmp_path, catalog)
    resolved = resolve_inventory(discover_catalog(config))
    hooks = resolved.hooks_for_target(config.targets[0])

    render_gemini_hook_package(hooks, "0.1.0", resolved.report, tmp_path / "linux", platform=Platform.LINUX)
    with pytest.raises(
        RenderError, match="group 0 handler 0 has no commandWindows for a windows gemini target"
    ) as raised:
        render_gemini_hook_package(hooks, "0.1.0", resolved.report, tmp_path / "windows", platform=Platform.WINDOWS)
    assert "topsecret" not in str(raised.value)


def test_plan_renders_windows_gemini_hooks_with_command_windows(tmp_path: Path) -> None:
    config, inventory = _plan_config(tmp_path)
    target = replace(config.targets[0], platform=Platform.WINDOWS)
    config = replace(config, targets=(target,))
    resolved = resolve_inventory(inventory)

    plan = build_plan(config, inventory)

    (action,) = _hook_actions(plan)
    assert action.source_digest == gemini_hook_package_digest(
        resolved.hooks_for_target(target), inventory.hook_version, resolved.report, platform=Platform.WINDOWS
    )
    assert any("%PLUGIN_ROOT%" in review for review in plan.reviews)


def test_command_windows_rejects_foreign_plugin_root_in_any_case(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    handler = _handler(commandWindows='"%claude_plugin_root%\\run.cmd"')
    _gemini_hook(catalog, "alpha", {"alpha": {"SessionStart": [handler]}})

    with pytest.raises(CatalogError, match="commandWindows references another product's plugin-root variable"):
        discover_catalog(_config(tmp_path, catalog))


def test_command_keeps_case_sensitive_foreign_plugin_root_check(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    # /bin/sh variable names are case-sensitive; a lowercase name is not another product's variable.
    _gemini_hook(catalog, "alpha", {"alpha": {"SessionStart": [_handler(command="sh run.sh my_plugin_root")]}})

    assert [hook.name for hook in discover_catalog(_config(tmp_path, catalog)).hooks] == ["alpha"]


def _windows_plan_config(tmp_path: Path, document: dict[str, object]):
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _gemini_hook(catalog, "alpha", document)
    base = make_config(
        tmp_path,
        catalog,
        product=Product.GEMINI,
        mode=LinkMode.COPY,
        components=frozenset({Component.HOOKS}),
    )
    config = replace(base, targets=(replace(base.targets[0], platform=Platform.WINDOWS),))
    return config, discover_catalog(config)


def test_build_plan_fails_for_windows_target_without_command_windows(tmp_path: Path) -> None:
    document = {"alpha": {"PreToolUse": [_tool_group(hooks=[_handler(command="topsecret-run.sh")])]}}
    config, inventory = _windows_plan_config(tmp_path, document)

    with pytest.raises(RenderError, match="has no commandWindows for a windows gemini target") as raised:
        build_plan(config, inventory)

    assert "topsecret" not in str(raised.value)
    linux = replace(config, targets=(replace(config.targets[0], platform=Platform.LINUX),))
    assert _hook_actions(build_plan(linux, discover_catalog(linux)))


def test_windows_target_apply_installs_the_planned_windows_digest(tmp_path: Path) -> None:
    config, inventory = _windows_plan_config(tmp_path, _valid("alpha"))

    plan, _ = _apply(config, inventory)

    (action,) = _hook_actions(plan)
    destination = _plugin_destination(config)
    marker = read_managed_marker(destination)
    assert marker is not None
    assert marker["installed_digest"] == action.source_digest
    assert tree_digest(destination, ignore_bytecode_caches=True) == action.source_digest
    installed = json.loads((destination / "hooks.json").read_text(encoding="utf-8"))
    assert installed == {"alpha": _rendered("alpha", windows=True)}
    (replan,) = _hook_actions(build_plan(config, inventory))
    assert replan.disposition is Disposition.NOOP
