"""Gemini (agy) hook schema, catalog validation, and package rendering."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from agent_config_bridge import renderer
from agent_config_bridge.catalog import CatalogError, discover_catalog
from agent_config_bridge.filesystem import MANAGED_MARKER, tree_digest
from agent_config_bridge.gemini_hooks import GEMINI_HOOK_PLUGIN_NAME, GEMINI_HOOK_SOURCE_ID
from agent_config_bridge.governance import resolve_inventory
from agent_config_bridge.models import Component, Product, RetentionConfig
from agent_config_bridge.renderer import RenderError, gemini_hook_package_digest, render_gemini_hook_package
from agent_config_bridge.retention import build_retention_plan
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
    return {name: {"SessionStart": [{"type": "command", "command": "/usr/bin/true", "timeout": 5}]}}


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
            "agy sets no plugin-root variable",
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

    render_gemini_hook_package(resolved.hooks_for_target(config.targets[0]), "0.1.0", resolved.report, dest)

    assert _files(dest) == {"plugin.json", "hooks.json", "scripts/alpha/run.sh", "scripts/beta/run.sh"}
    assert json.loads((dest / "plugin.json").read_text(encoding="utf-8")) == {
        "description": "Lifecycle hooks rendered safely by Agent Config Bridge.",
        "name": "agent-config-bridge-hooks",
        "version": "0.1.0",
    }
    assert json.loads((dest / "hooks.json").read_text(encoding="utf-8")) == {
        "alpha": _valid("alpha")["alpha"],
        "beta": _valid("beta")["beta"],
    }
    assert not any("COMMON_LEAK" in path.read_text(encoding="utf-8") for path in dest.rglob("*") if path.is_file())


def test_render_gemini_package_requires_gemini_document(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=(), hooks=("common-only",))
    config = _config(tmp_path, catalog)
    resolved = resolve_inventory(discover_catalog(config))

    with pytest.raises(RenderError, match="has no gemini/hooks.json"):
        render_gemini_hook_package(
            resolved.hooks_for_target(config.targets[0]), "0.1.0", resolved.report, tmp_path / "package"
        )


def test_render_gemini_package_requires_version(tmp_path: Path) -> None:
    config, resolved = _two_hook_catalog(tmp_path)

    with pytest.raises(RenderError):
        render_gemini_hook_package(
            resolved.hooks_for_target(config.targets[0]), None, resolved.report, tmp_path / "package"
        )


def test_gemini_package_digest_is_deterministic(tmp_path: Path) -> None:
    config, resolved = _two_hook_catalog(tmp_path)
    first = gemini_hook_package_digest(resolved.hooks_for_target(config.targets[0]), "0.1.0", resolved.report)
    second = gemini_hook_package_digest(resolved.hooks_for_target(config.targets[0]), "0.1.0", resolved.report)
    assert first == second

    document = config.catalog / "hooks" / "alpha" / "gemini" / "hooks.json"
    changed = json.loads(document.read_text(encoding="utf-8"))
    changed["alpha"]["SessionStart"][0]["timeout"] = 6
    document.write_text(json.dumps(changed), encoding="utf-8")
    resolved = resolve_inventory(discover_catalog(config))
    assert gemini_hook_package_digest(resolved.hooks_for_target(config.targets[0]), "0.1.0", resolved.report) != first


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
            resolved.hooks_for_target(config.targets[0]), "0.1.0", resolved.report, tmp_path / "package"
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
            resolved.hooks_for_target(config.targets[0]), "0.1.0", resolved.report, tmp_path / "package"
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
