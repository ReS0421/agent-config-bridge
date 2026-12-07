"""macOS target support: Skills and Instructions projection without host Schedules."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path

import pytest

from agent_config_bridge import applier, cli, config, doctor, mcp_ownership, planner, platforms
from agent_config_bridge.catalog import discover_catalog
from agent_config_bridge.config import load_config
from agent_config_bridge.doctor import run_doctor
from agent_config_bridge.models import Component, LinkMode, Platform, Product
from agent_config_bridge.planner import build_plan
from agent_config_bridge.scheduler_registration import (
    SchedulerRegistrationError,
    build_scheduler_registration,
    validate_vendor_executable,
)
from agent_config_bridge.state import effective_link_mode, read_instruction_state, read_skill_state
from tests.conftest import make_catalog, make_config

pytestmark = pytest.mark.skipif(os.name == "nt", reason="a simulated macOS host needs POSIX filesystem semantics")


@pytest.fixture
def mac_host(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every host-platform probe report macOS, as on a darwin runtime."""

    for module in (platforms, config, planner, applier, doctor, mcp_ownership, cli):
        monkeypatch.setattr(module, "current_platform", lambda: Platform.MACOS)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _write_mac_config(tmp_path: Path, *, components: str = '["skills", "instructions"]') -> Path:
    catalog = make_catalog(tmp_path / "catalog", skills=("hello",))
    _write(catalog / "instructions" / "global-policy" / "codex" / "AGENTS.md", "# Codex policy\n")
    _write(catalog / "instructions" / "global-policy" / "claude-code" / "CLAUDE.md", "# Claude policy\n")
    _write(catalog / "instructions" / "global-policy" / "claude-code" / "rules" / "git.md", "# Git\n")
    home = tmp_path / "home"
    home.mkdir()
    config_path = tmp_path / "mac.toml"
    targets = "".join(
        f"""
[[targets]]
name = "mac-{product}"
product = "{product}"
platform = "macos"
user_home = {json.dumps(home.as_posix())}
surfaces = ["cli", "desktop"]
enabled = true
"""
        for product in ("codex", "claude-code")
    )
    config_path.write_text(
        f"""\
schema_version = 1

[bridge]
catalog = {json.dumps(catalog.as_posix())}
state_dir = {json.dumps((tmp_path / "state").as_posix())}
link_mode = "copy"
components = {components}
{targets}""",
        encoding="utf-8",
    )
    return config_path


def test_auto_link_mode_on_macos_uses_posix_symlinks() -> None:
    """macOS follows the POSIX default; Windows remains the only copy default."""

    assert effective_link_mode(LinkMode.AUTO, Platform.MACOS) is LinkMode.SYMLINK
    assert effective_link_mode(LinkMode.COPY, Platform.MACOS) is LinkMode.COPY


def test_macos_skills_and_instructions_round_trip_through_cli(
    tmp_path: Path,
    mac_host: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A Mac host plans, applies, converges, and removes both products' projections."""

    config_path = _write_mac_config(tmp_path)
    home = tmp_path / "home"

    assert cli.main(["plan", "--config", str(config_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["has_changes"] and not payload["has_conflicts"]
    assert payload["commands"] == []
    assert sorted((action["target"], action["component"], action["name"]) for action in payload["actions"]) == [
        ("mac-claude-code", "instructions", "CLAUDE.md"),
        ("mac-claude-code", "instructions", "rules/git.md"),
        ("mac-claude-code", "skills", "hello"),
        ("mac-codex", "instructions", "AGENTS.md"),
        ("mac-codex", "skills", "hello"),
    ]
    assert {(action["operation"], action["disposition"]) for action in payload["actions"]} == {("copy", "create")}

    assert cli.main(["apply", "--config", str(config_path), "--yes"]) == 0
    capsys.readouterr()

    codex_skill = home / ".agents" / "skills" / "hello"
    claude_skill = home / ".claude" / "skills" / "hello"
    for skill in (codex_skill, claude_skill):
        assert skill.is_dir() and not skill.is_symlink()
        assert (skill / "SKILL.md").read_text(encoding="utf-8").startswith("---\nname: hello")
    codex_agents = home / ".codex" / "AGENTS.md"
    claude_rule = home / ".claude" / "rules" / "git.md"
    assert codex_agents.read_text(encoding="utf-8") == "# Codex policy\n" and not codex_agents.is_symlink()
    assert (home / ".claude" / "CLAUDE.md").read_text(encoding="utf-8") == "# Claude policy\n"
    assert claude_rule.read_text(encoding="utf-8") == "# Git\n" and not claude_rule.is_symlink()

    loaded = load_config(config_path)
    codex_target, claude_target = loaded.targets
    assert [entry.name for entry in read_skill_state(loaded, codex_target)] == ["hello"]
    assert sorted(entry.relpath for entry in read_instruction_state(loaded, claude_target)) == [
        "CLAUDE.md",
        "rules/git.md",
    ]

    assert cli.main(["plan", "--config", str(config_path), "--json"]) == 0
    converged = json.loads(capsys.readouterr().out)
    assert not converged["has_changes"]
    assert {action["disposition"] for action in converged["actions"]} == {"noop"}

    assert cli.main(["register", "--config", str(config_path), "--yes"]) == 0
    capsys.readouterr()

    config_path.write_text(
        config_path.read_text(encoding="utf-8").replace('components = ["skills", "instructions"]', "components = []"),
        encoding="utf-8",
    )
    assert cli.main(["apply", "--config", str(config_path), "--yes"]) == 0
    assert not codex_skill.exists() and not claude_skill.exists()
    assert not codex_agents.exists() and not claude_rule.exists()
    assert read_skill_state(loaded, codex_target) == ()
    assert read_instruction_state(loaded, claude_target) == ()


def test_macos_config_rejects_schedules_before_any_scheduler_work(
    tmp_path: Path,
    mac_host: None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Selecting schedules for a macOS target fails at config load on a Mac host."""

    config_path = _write_mac_config(tmp_path, components='["skills", "schedules"]')

    assert cli.main(["plan", "--config", str(config_path)]) == 2
    assert "selects schedules on a macos target" in capsys.readouterr().err
    assert not (tmp_path / "state").exists()


def test_scheduler_registration_refuses_macos_targets(tmp_path: Path) -> None:
    """Without a launchd backend, registration fails clearly instead of picking cron."""

    catalog = make_catalog(tmp_path / "catalog", schedules=("daily",))
    mac_config = make_config(
        tmp_path,
        catalog,
        platform=Platform.MACOS,
        components=frozenset({Component.SCHEDULES}),
    )
    mac_config = replace(mac_config, config_path=tmp_path / "mac.toml")

    with pytest.raises(SchedulerRegistrationError, match="macos.*only on linux and windows"):
        build_scheduler_registration(mac_config, discover_catalog(mac_config), mac_config.targets[0])


def test_doctor_reports_no_scheduler_backend_for_macos_targets(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mac_host: None,
) -> None:
    """Doctor never names crontab or schtasks.exe as a macOS scheduler backend."""

    catalog = make_catalog(tmp_path / "catalog", schedules=("daily",))
    mac_config = make_config(
        tmp_path,
        catalog,
        product=Product.CLAUDE_CODE,
        platform=Platform.MACOS,
        components=frozenset({Component.SKILLS, Component.SCHEDULES}),
    )
    monkeypatch.setattr(doctor.shutil, "which", lambda _name: None)
    inventory = discover_catalog(mac_config)

    checks = run_doctor(mac_config, inventory, build_plan(mac_config, inventory))

    assert any(check.code == "schedules.host-managed" for check in checks)
    assert not any(check.code == "schedules.backend" for check in checks)
    assert not any(check.code == "target.platform-mismatch" for check in checks)


def test_vendor_executable_validation_requires_execute_permission_on_macos(tmp_path: Path) -> None:
    """A macOS product CLI override gets the same POSIX execute check as Linux."""

    catalog = make_catalog(tmp_path / "catalog")
    target = make_config(tmp_path, catalog, platform=Platform.MACOS).targets[0]
    launcher = tmp_path / "bin" / "codex"
    launcher.parent.mkdir()
    launcher.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    launcher.chmod(0o600)

    with pytest.raises(SchedulerRegistrationError, match="not executable"):
        validate_vendor_executable(target, launcher)

    launcher.chmod(0o700)
    assert validate_vendor_executable(target, launcher) == launcher
