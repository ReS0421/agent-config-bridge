"""Gemini (agy) instructions: only GEMINI.md is deliverable (ADR-0010 decision 2)."""

from __future__ import annotations

from pathlib import Path

import pytest

from agent_config_bridge.applier import ApplyError, apply_plan
from agent_config_bridge.catalog import CatalogError, discover_catalog
from agent_config_bridge.models import Component, LinkMode, Product
from agent_config_bridge.planner import Disposition, build_plan
from agent_config_bridge.state import read_instruction_state
from tests.conftest import make_catalog, make_config


def _bundle(catalog: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        path = catalog / "instructions" / "policy" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _config(tmp_path: Path, catalog: Path):
    return make_config(
        tmp_path,
        catalog,
        product=Product.GEMINI,
        mode=LinkMode.COPY,
        components=frozenset({Component.INSTRUCTIONS}),
    )


def test_catalog_accepts_gemini_md(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _bundle(catalog, {"gemini/GEMINI.md": "# Gemini\n"})

    discover_catalog(_config(tmp_path, catalog))


def test_catalog_rejects_oversized_gemini_md(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _bundle(catalog, {"gemini/GEMINI.md": "a" * 24_001})

    with pytest.raises(CatalogError, match=r"policy.*24,000 bytes|24,000 bytes.*policy"):
        discover_catalog(_config(tmp_path, catalog))


def test_catalog_accepts_gemini_md_at_the_limit(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _bundle(catalog, {"gemini/GEMINI.md": "a" * 24_000})

    discover_catalog(_config(tmp_path, catalog))


@pytest.mark.parametrize("relative", ["gemini/AGENTS.md", "gemini/rules/x.md", "gemini/agents/x.md"])
def test_catalog_rejects_other_gemini_destinations(tmp_path: Path, relative: str) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _bundle(catalog, {relative: "# X\n"})

    with pytest.raises(CatalogError, match="not allowed for gemini|outside the allowed gemini directories"):
        discover_catalog(_config(tmp_path, catalog))


def test_plan_apply_noop_drift_for_gemini_md(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _bundle(catalog, {"gemini/GEMINI.md": "# Gemini\n"})
    config = _config(tmp_path, catalog)
    target = config.targets[0]
    inventory = discover_catalog(config)

    plan = build_plan(config, inventory)
    assert len(plan.actions) == 1
    action = plan.actions[0]
    assert action.disposition is Disposition.CREATE
    assert action.destination == target.config_home / "GEMINI.md"

    apply_plan(config, inventory, plan)
    installed = target.config_home / "GEMINI.md"
    assert installed.read_text(encoding="utf-8") == "# Gemini\n"
    assert [entry.relpath for entry in read_instruction_state(config, target)] == ["GEMINI.md"]
    replan = build_plan(config, discover_catalog(config))
    assert {item.disposition for item in replan.actions} == {Disposition.NOOP}

    with installed.open("a", encoding="utf-8") as handle:
        handle.write("hand edit\n")
    drift = build_plan(config, discover_catalog(config))
    assert {item.disposition for item in drift.actions} == {Disposition.CONFLICT}

    assert not (target.config_home / "AGENTS.md").exists()
    assert not (target.user_home / ".gemini" / "GEMINI.md").exists()


def test_unmanaged_gemini_md_is_conflict(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    _bundle(catalog, {"gemini/GEMINI.md": "# Gemini\n"})
    config = _config(tmp_path, catalog)
    target = config.targets[0]
    target.config_home.mkdir(parents=True)
    (target.config_home / "GEMINI.md").write_text("mine\n", encoding="utf-8")
    inventory = discover_catalog(config)

    plan = build_plan(config, inventory)
    assert {item.disposition for item in plan.actions} == {Disposition.CONFLICT}
    with pytest.raises(ApplyError):
        apply_plan(config, inventory, plan)
    assert (target.config_home / "GEMINI.md").read_text(encoding="utf-8") == "mine\n"


def test_bundle_without_any_overlay_message(tmp_path: Path) -> None:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    (catalog / "instructions" / "policy").mkdir(parents=True)

    with pytest.raises(CatalogError, match=r"must contain a codex/, claude-code/, or gemini/ product overlay"):
        discover_catalog(_config(tmp_path, catalog))
