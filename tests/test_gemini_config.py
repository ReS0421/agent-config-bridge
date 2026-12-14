"""Tests for the gemini (Antigravity) product primitives and config loading."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_config_bridge.applier import apply_plan
from agent_config_bridge.catalog import discover_catalog
from agent_config_bridge.config import ConfigError, load_config
from agent_config_bridge.models import Component, Platform, Product, Surface, TargetConfig
from agent_config_bridge.planner import build_plan
from agent_config_bridge.platforms import (
    default_config_home,
    product_command,
    product_home_environment,
    product_home_environment_unsets,
    scope_product_home_environment,
)
from agent_config_bridge.provenance import write_skill_root_marker
from agent_config_bridge.settings import SettingsError, discover_settings_fragments, read_settings_document
from agent_config_bridge.state import skill_root_for_target
from tests.conftest import make_catalog, make_config


def test_gemini_product_value() -> None:
    assert Product("gemini") is Product.GEMINI


def test_default_config_home_covers_every_product(tmp_path: Path) -> None:
    assert {product: default_config_home(product, tmp_path) for product in Product} == {
        Product.CODEX: tmp_path / ".codex",
        Product.CLAUDE_CODE: tmp_path / ".claude",
        Product.GEMINI: tmp_path / ".gemini" / "config",
    }


def test_default_config_home_for_gemini(tmp_path: Path) -> None:
    home = default_config_home(Product.GEMINI, tmp_path)

    assert home == tmp_path / ".gemini" / "config"
    assert home.is_absolute()


def test_gemini_has_no_product_home_environment(tmp_path: Path) -> None:
    target = TargetConfig(
        name="g",
        product=Product.GEMINI,
        platform=Platform.LINUX,
        user_home=tmp_path,
        config_home=tmp_path / "custom",
        components=frozenset(),
        surfaces=frozenset({Surface.CLI}),
        enabled=True,
    )
    assert product_home_environment(target) == ()
    assert product_home_environment_unsets(target) == ()
    env = {"CLAUDE_CONFIG_DIR": "x", "CODEX_HOME": "y"}

    scope_product_home_environment(env, target)

    assert env == {"CLAUDE_CONFIG_DIR": "x", "CODEX_HOME": "y"}


def test_product_command_covers_every_product() -> None:
    assert {product: product_command(product) for product in Product} == {
        Product.CODEX: "codex",
        Product.CLAUDE_CODE: "claude",
        Product.GEMINI: "agy",
    }


def test_settings_discovery_survives_gemini_enum(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", settings=("a",))

    fragments = discover_settings_fragments(catalog)

    assert [(fragment.name, fragment.product) for fragment in fragments] == [("a", Product.CODEX)]


def test_settings_bundle_rejects_gemini_root(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", settings=("a",))
    fragment = catalog / "settings" / "a" / "gemini" / "mcp_config.json"
    fragment.parent.mkdir(parents=True)
    fragment.write_text("{}", encoding="utf-8")

    with pytest.raises(SettingsError, match="unsupported entries"):
        discover_settings_fragments(catalog)


def test_read_settings_document_gemini_destination(tmp_path: Path) -> None:
    destination = tmp_path / "mcp_config.json"
    assert read_settings_document(Product.GEMINI, destination) == {}
    destination.write_text('{"mcpServers": {}}', encoding="utf-8")
    assert read_settings_document(Product.GEMINI, destination) == {"mcpServers": {}}

    with pytest.raises(SettingsError, match="must be named 'mcp_config.json'"):
        read_settings_document(Product.GEMINI, tmp_path / "settings.json")


def _write_gemini_config(
    tmp_path: Path,
    *,
    bridge_components: str = '["instructions", "hooks", "mcp"]',
    gemini_extra: str = "",
    gemini_platform: str = "linux",
) -> Path:
    (tmp_path / "catalog").mkdir(exist_ok=True)
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    config_path = tmp_path / "bridge.toml"
    config_path.write_text(
        f"""\
schema_version = 1

[bridge]
catalog = "./catalog"
state_dir = "./var/state"
link_mode = "auto"
components = {bridge_components}

[[targets]]
name = "local-codex"
product = "codex"
platform = "linux"
user_home = {str(home)!r}
surfaces = ["cli"]
enabled = true

[[targets]]
name = "local-gemini"
product = "gemini"
platform = {gemini_platform!r}
user_home = {str(home)!r}
surfaces = ["cli"]
enabled = true
{gemini_extra}
""",
        encoding="utf-8",
    )
    return config_path


def test_gemini_target_defaults(tmp_path: Path) -> None:
    config = load_config(_write_gemini_config(tmp_path, gemini_extra='components = ["instructions", "hooks", "mcp"]'))
    gemini = config.targets[1]

    assert gemini.product is Product.GEMINI
    assert gemini.config_home == tmp_path / "home" / ".gemini" / "config"
    assert gemini.components == {Component.INSTRUCTIONS, Component.HOOKS, Component.MCP}


def test_gemini_macos_target_loads(tmp_path: Path) -> None:
    config = load_config(_write_gemini_config(tmp_path, gemini_platform="macos"))

    assert config.targets[1].platform is Platform.MACOS


@pytest.mark.parametrize("component", ["skills", "settings", "plugins", "schedules"])
def test_gemini_rejects_unsupported_components(tmp_path: Path, component: str) -> None:
    path = _write_gemini_config(tmp_path, gemini_extra=f'components = ["hooks", "{component}"]')

    with pytest.raises(ConfigError, match="gemini targets support only hooks, instructions, and mcp"):
        load_config(path)


def test_gemini_rejects_inherited_unsupported_components(tmp_path: Path) -> None:
    path = _write_gemini_config(tmp_path, bridge_components='["skills", "hooks"]')

    with pytest.raises(ConfigError, match="inherited from bridge.components"):
        load_config(path)


def test_gemini_rejects_custom_config_home(tmp_path: Path) -> None:
    path = _write_gemini_config(tmp_path, gemini_extra=f"config_home = {str(tmp_path / 'home' / '.agents')!r}")

    with pytest.raises(ConfigError, match=r"config_home must be <user_home>/.gemini/config for a gemini target"):
        load_config(path)


def test_gemini_skill_root_is_none_beside_codex_target(tmp_path: Path) -> None:
    config = load_config(_write_gemini_config(tmp_path))

    assert skill_root_for_target(config.targets[1]) is None
    assert skill_root_for_target(config.targets[0]) == tmp_path / "home" / ".agents" / "skills"


def test_skill_root_for_target_is_none_for_gemini(tmp_path: Path) -> None:
    config = make_config(tmp_path, make_catalog(tmp_path / "catalog"), product=Product.GEMINI, components=frozenset())

    assert skill_root_for_target(config.targets[0]) is None


def test_build_plan_for_gemini_without_components(tmp_path: Path) -> None:
    config = make_config(tmp_path, make_catalog(tmp_path / "catalog"), product=Product.GEMINI, components=frozenset())

    plan = build_plan(config, discover_catalog(config))

    assert plan.actions == ()
    assert plan.warnings == ()


def test_apply_writes_no_skill_marker_for_gemini(tmp_path: Path) -> None:
    config = make_config(tmp_path, make_catalog(tmp_path / "catalog"), product=Product.GEMINI, components=frozenset())
    inventory = discover_catalog(config)

    apply_plan(config, inventory, build_plan(config, inventory))

    assert write_skill_root_marker(config, config.targets[0], ()) is None
    assert not (config.targets[0].config_home / "skills").exists()
