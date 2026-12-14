"""Doctor MCP checks for gemini (agy) targets (ADR-0010)."""

from __future__ import annotations

import json
from pathlib import Path

from agent_config_bridge import cli
from agent_config_bridge.catalog import discover_catalog
from agent_config_bridge.doctor import CheckLevel, DoctorCheck, run_doctor
from agent_config_bridge.planner import build_plan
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
