"""Tests for gemini (agy) MCP leaves: layout, state, plan, apply, adopt, and release (ADR-0010)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from agent_config_bridge import cli
from agent_config_bridge.applier import ApplyError, apply_plan
from agent_config_bridge.catalog import discover_catalog
from agent_config_bridge.config import load_config
from agent_config_bridge.mcp import (
    CODEX_MCP_LAYOUT,
    GEMINI_MCP_LAYOUT,
    McpAdoptionStatus,
    McpError,
    OwnedTableRule,
    codex_adoption_entry,
    codex_owned_table_rules,
    codex_unowned_server_keys,
    leaf_adoption_entry,
    owned_table_rules,
    parse_mcp_manifest,
    render_gemini_leaves,
    unowned_server_keys,
)
from agent_config_bridge.mcp_ownership import (
    McpReleaseEntry,
    McpReleaseStatus,
    adoption_entries,
    record_adoption,
    record_release,
    release_entries,
)
from agent_config_bridge.models import BridgeConfig, Component, Product
from agent_config_bridge.planner import Disposition, Operation, SyncPlan, build_plan, plan_gemini_mcp
from agent_config_bridge.platforms import current_platform
from agent_config_bridge.settings import SettingIssue, SettingLeafSpec, setting_value_digest
from agent_config_bridge.state import (
    BridgeStateError,
    McpState,
    SettingsState,
    SettingStateEntry,
    mcp_state_path,
    read_mcp_leaf_state,
    read_mcp_state,
    write_mcp_state,
)
from tests.conftest import make_catalog, make_config

BROWSER = """\
schema_version = 1
transport = "stdio"
command = "npx"
args = ["-y", "@playwright/mcp@0.0.78", "--headless", "--isolated"]

[package]
ecosystem = "npm"
name = "@playwright/mcp"
version = "0.0.78"

[access]
mode = "read-write"
"""

MEMORY = """\
schema_version = 1
transport = "http"
url = "http://127.0.0.1:7337/mcp"

[package]
ecosystem = "none"

[access]
mode = "read-write"
"""

GITHUB = """\
schema_version = 1
transport = "stdio"
command = "{user_home}/.local/bin/orca-github-mcp"
env_vars = ["GITHUB_TOKEN"]

[package]
ecosystem = "local"
name = "orca-github-mcp"
version = "1.4.0"

[access]
mode = "read-write"
"""

BEARER = """\
schema_version = 1
transport = "http"
url = "https://x.example/mcp"
bearer_token_env_var = "T"

[package]
ecosystem = "none"

[access]
mode = "read-write"
"""

STDIO_NO_ARGS = """\
schema_version = 1
transport = "stdio"
command = "tool"

[package]
ecosystem = "local"
name = "tool"
version = "1.0.0"

[access]
mode = "read-only"
"""

MEMORY_URL = "http://127.0.0.1:7337/mcp"


def _manifest(tmp_path: Path, text: str, name: str = "server"):  # noqa: ANN202
    path = tmp_path / "manifests" / name / "server.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return parse_mcp_manifest(path)


def _config(
    tmp_path: Path, components: frozenset[Component] = frozenset({Component.MCP}), **servers: str
) -> BridgeConfig:
    catalog = make_catalog(tmp_path / "catalog", skills=())
    for name, text in (servers or {"shared-agent-memory": MEMORY}).items():
        path = catalog / "mcp" / name / "server.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return make_config(tmp_path, catalog, product=Product.GEMINI, components=components)


def _with_components(config: BridgeConfig, components: frozenset[Component]) -> BridgeConfig:
    target = replace(config.targets[0], components=components)
    return replace(config, components=components, targets=(target,))


def _plan(config: BridgeConfig) -> SyncPlan:
    return build_plan(config, discover_catalog(config))


def _apply(config: BridgeConfig) -> SyncPlan:
    inventory = discover_catalog(config)
    plan = build_plan(config, inventory)
    apply_plan(config, inventory, plan)
    return plan


def _destination(config: BridgeConfig) -> Path:
    return config.targets[0].config_home / "mcp_config.json"


def _write_doc(config: BridgeConfig, document: dict[str, object]) -> Path:
    path = _destination(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _read_doc(config: BridgeConfig) -> dict[str, object]:
    return json.loads(_destination(config).read_text(encoding="utf-8"))


def _mcp_actions(plan: SyncPlan):  # noqa: ANN202
    return [action for action in plan.actions if action.component is Component.MCP]


def _write_cli_config(tmp_path: Path, components: tuple[str, ...] = ("mcp",)) -> Path:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    path = tmp_path / "agentbridge.toml"
    path.write_text(
        f"""\
schema_version = 1

[bridge]
catalog = {json.dumps((tmp_path / "catalog").as_posix())}
state_dir = {json.dumps((tmp_path / "state").as_posix())}
link_mode = "copy"
components = {json.dumps(list(components))}

[[targets]]
name = "local"
product = "gemini"
platform = {json.dumps(current_platform().value)}
user_home = {json.dumps(home.as_posix())}
surfaces = ["cli"]
enabled = true
""",
        encoding="utf-8",
    )
    return path


def _leaf(name: str, key: str, value: object) -> SettingLeafSpec:
    return SettingLeafSpec(
        source_id=f"mcp/{name}",
        path=("mcpServers", name, key),
        value=value,  # type: ignore[arg-type]
        digest=setting_value_digest(value),  # type: ignore[arg-type]
    )


# --- Task 6: layout, leaves, state ---


def test_render_gemini_leaves_http(tmp_path: Path) -> None:
    config = _config(tmp_path)
    server = _manifest(tmp_path, MEMORY, "shared-agent-memory")

    leaves = render_gemini_leaves(server, config.targets[0])

    assert tuple(leaf.path for leaf in leaves) == (("mcpServers", "shared-agent-memory", "serverUrl"),)
    assert leaves[0].value == MEMORY_URL
    assert leaves[0].source_id == "mcp/shared-agent-memory"


def test_render_gemini_leaves_stdio(tmp_path: Path) -> None:
    config = _config(tmp_path)
    browser = _manifest(tmp_path, BROWSER, "browser")
    bare = _manifest(tmp_path, STDIO_NO_ARGS, "bare")

    assert [leaf.path[2] for leaf in render_gemini_leaves(browser, config.targets[0])] == ["command", "args"]
    assert [leaf.path[2] for leaf in render_gemini_leaves(bare, config.targets[0])] == ["command"]


@pytest.mark.parametrize("text", [GITHUB, BEARER])
def test_render_gemini_leaves_rejects_env_and_bearer(tmp_path: Path, text: str) -> None:
    config = _config(tmp_path)
    server = _manifest(tmp_path, text, "github")

    with pytest.raises(McpError, match="declares env_vars or bearer_token_env_var") as raised:
        render_gemini_leaves(server, config.targets[0])

    assert "github" in str(raised.value)
    assert "GITHUB_TOKEN" not in str(raised.value)


def test_gemini_layout_rules() -> None:
    assert owned_table_rules(GEMINI_MCP_LAYOUT, [("mcpServers", "m", "serverUrl")]) == (
        OwnedTableRule(("mcpServers", "m"), ("disabled",), ("args",)),
    )
    document = {"mcpServers": {"m": {"serverUrl": "u", "disabled": True, "env": {}}}}
    assert unowned_server_keys(GEMINI_MCP_LAYOUT, document, [("mcpServers", "m", "serverUrl")]) == {"m": ("env",)}


def test_gemini_adoption_entry() -> None:
    leaves = [_leaf("m", "serverUrl", "u")]

    def decide(table: dict[str, object]):  # noqa: ANN202
        return leaf_adoption_entry(
            GEMINI_MCP_LAYOUT,
            "t",
            "m",
            leaves,
            {"mcpServers": {"m": table}},
            owned_paths=frozenset(),
            foreign_paths=frozenset(),
        )

    adoptable = decide({"serverUrl": "u", "disabled": False})
    assert adoptable.status is McpAdoptionStatus.ADOPTABLE
    assert adoptable.unowned_keys == ("disabled",)
    assert adoptable.product is Product.GEMINI
    headers = decide({"serverUrl": "u", "headers": {}})
    assert headers.status is McpAdoptionStatus.MISMATCH
    assert headers.detail == "undeclared: headers"
    other = decide({"serverUrl": "other"})
    assert other.status is McpAdoptionStatus.MISMATCH
    assert other.detail == "differs: serverUrl"


def test_mcp_state_round_trips_gemini_leaves(tmp_path: Path) -> None:
    config = _config(tmp_path)
    target = config.targets[0]
    entry = SettingStateEntry(
        source_id="mcp/m", path=("mcpServers", "m", "serverUrl"), value_digest=setting_value_digest("u")
    )
    leaves = SettingsState(file_created=True, created_containers=(("mcpServers", "m"),), entries=(entry,))

    write_mcp_state(config, target, McpState(leaves=leaves))

    assert read_mcp_state(config, target).leaves == leaves
    path = mcp_state_path(config, target)
    assert json.loads(path.read_text(encoding="utf-8"))["identity"]["mcp_file"].endswith("mcp_config.json")

    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["mcp_leaves"][0]["path"] = ["mcp_servers", "m", "url"]
    payload["created_containers"] = [["mcp_servers", "m"]]
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(BridgeStateError):
        read_mcp_state(config, target)


def test_gemini_leaves_recorded_for_claude_target_are_rejected(tmp_path: Path) -> None:
    config = _config(tmp_path)
    gemini = config.targets[0]
    entry = SettingStateEntry(
        source_id="mcp/m", path=("mcpServers", "m", "serverUrl"), value_digest=setting_value_digest("u")
    )
    write_mcp_state(
        config,
        gemini,
        McpState(leaves=SettingsState(file_created=True, created_containers=(("mcpServers", "m"),), entries=(entry,))),
    )
    claude = replace(gemini, product=Product.CLAUDE_CODE)

    with pytest.raises(BridgeStateError):
        read_mcp_state(config, claude)


# --- Task 7: plan and apply ---


def test_gemini_mcp_create_noop_and_preserves_other_keys(tmp_path: Path) -> None:
    config = _config(tmp_path)
    _write_doc(config, {"theme": "x", "mcpServers": {"personal": {"serverUrl": "http://127.0.0.1:1/mcp"}}})

    plan = _plan(config)
    (action,) = _mcp_actions(plan)
    assert action.operation is Operation.PATCH
    assert action.disposition is Disposition.UPDATE
    assert action.destination == _destination(config)

    _apply(config)

    document = _read_doc(config)
    assert document["theme"] == "x"
    servers = document["mcpServers"]
    assert isinstance(servers, dict)
    assert servers["personal"] == {"serverUrl": "http://127.0.0.1:1/mcp"}
    assert servers["shared-agent-memory"] == {"serverUrl": MEMORY_URL}
    assert [a.disposition for a in _mcp_actions(_plan(config))] == [Disposition.NOOP]
    assert len(read_mcp_leaf_state(config, config.targets[0]).entries) == 1
    assert not (config.targets[0].config_home / "hooks.json").exists()


@pytest.mark.parametrize("disabled", [False, True])
def test_gemini_mcp_disabled_written_by_agy_is_not_drift(tmp_path: Path, disabled: bool) -> None:
    config = _config(tmp_path)
    _apply(config)
    document = _read_doc(config)
    document["mcpServers"]["shared-agent-memory"]["disabled"] = disabled  # type: ignore[index]
    _write_doc(config, document)

    plan = _plan(config)

    assert [a.disposition for a in _mcp_actions(plan)] == [Disposition.NOOP]
    assert not plan.has_conflicts
    assert not plan.warnings


def test_gemini_mcp_deselection_removes_table_with_disabled(tmp_path: Path) -> None:
    config = _config(tmp_path)
    _write_doc(config, {"mcpServers": {"personal": {"command": "p"}}})
    _apply(config)
    document = _read_doc(config)
    document["mcpServers"]["shared-agent-memory"]["disabled"] = False  # type: ignore[index]
    _write_doc(config, document)

    off = _with_components(config, frozenset())
    (action,) = _mcp_actions(_plan(off))
    assert action.disposition is Disposition.REMOVE

    _apply(off)

    assert _read_doc(config)["mcpServers"] == {"personal": {"command": "p"}}
    assert not mcp_state_path(config, config.targets[0]).exists()


def test_gemini_mcp_removal_with_other_unowned_key_is_conflict(tmp_path: Path) -> None:
    config = _config(tmp_path)
    _apply(config)
    document = _read_doc(config)
    document["mcpServers"]["shared-agent-memory"]["cwd"] = "/x"  # type: ignore[index]
    _write_doc(config, document)

    (action,) = _mcp_actions(_plan(_with_components(config, frozenset())))

    assert action.disposition is Disposition.CONFLICT
    assert "leftover" in action.detail
    off = _with_components(config, frozenset())
    leftover = plan_gemini_mcp(off, off.targets[0], ())
    assert any(change.issue is SettingIssue.LEFTOVER and "cwd" in (change.detail or "") for change in leftover.changes)


def test_gemini_mcp_unowned_existing_entry_is_conflict(tmp_path: Path) -> None:
    config = _config(tmp_path)
    destination = _write_doc(
        config, {"mcpServers": {"shared-agent-memory": {"disabled": False, "serverUrl": MEMORY_URL}}}
    )
    before = destination.read_bytes()
    inventory = discover_catalog(config)

    plan = build_plan(config, inventory)

    (action,) = _mcp_actions(plan)
    assert action.disposition is Disposition.CONFLICT
    assert "unowned" in action.detail
    with pytest.raises(ApplyError):
        apply_plan(config, inventory, plan)
    assert destination.read_bytes() == before
    assert not mcp_state_path(config, config.targets[0]).exists()


@pytest.mark.parametrize(
    "existing",
    [
        pytest.param({"disabled": False}, id="disabled-only"),
        pytest.param({"command": "evil"}, id="mixed-transport"),
        pytest.param({"serverUrl": "http://other/mcp"}, id="other-url"),
    ],
)
def test_gemini_mcp_never_merges_into_existing_unowned_server_table(
    tmp_path: Path, existing: dict[str, object]
) -> None:
    config = _config(tmp_path)
    destination = _write_doc(config, {"mcpServers": {"shared-agent-memory": existing}})
    before = destination.read_bytes()
    inventory = discover_catalog(config)

    plan = build_plan(config, inventory)

    (action,) = _mcp_actions(plan)
    assert action.disposition is Disposition.CONFLICT
    assert "shared-agent-memory: unowned" in action.detail
    with pytest.raises(ApplyError, match="refusing to apply a plan with conflicts"):
        apply_plan(config, inventory, plan)
    assert destination.read_bytes() == before
    assert not mcp_state_path(config, config.targets[0]).exists()


@pytest.mark.parametrize("broken", ["invalid", "symlink"])
def test_gemini_target_without_mcp_never_reads_mcp_config(tmp_path: Path, broken: str) -> None:
    config = _config(tmp_path, components=frozenset())
    destination = _destination(config)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if broken == "invalid":
        destination.write_text("{not json", encoding="utf-8")
    else:
        destination.symlink_to(tmp_path / "missing-target.json")

    plan = _plan(config)

    assert _mcp_actions(plan) == []


def test_codex_wrappers_unchanged() -> None:
    leaves = [_leaf("browser", "command", "npx"), _leaf("browser", "args", ["-y"])]
    codex_leaves = [
        SettingLeafSpec(
            source_id="mcp/browser",
            path=("mcp_servers", "browser", leaf.path[2]),
            value=leaf.value,
            digest=leaf.digest,
        )
        for leaf in leaves
    ]
    owned = [leaf.path for leaf in codex_leaves]
    document = {
        "mcp_servers": {"browser": {"command": "npx", "args": ["-y"], "tools": {"t": {}}, "env": {}, "cwd": "/x"}}
    }

    assert codex_owned_table_rules(owned) == owned_table_rules(CODEX_MCP_LAYOUT, owned)
    assert codex_owned_table_rules(owned) == (
        OwnedTableRule(("mcp_servers", "browser"), ("tools",), ("args", "env_vars")),
    )
    assert codex_unowned_server_keys(document, owned) == unowned_server_keys(CODEX_MCP_LAYOUT, document, owned)
    assert codex_unowned_server_keys(document, owned) == {"browser": ("cwd", "env")}
    for doc in (document, {"mcp_servers": {"browser": {"command": "other"}}}, {"mcp_servers": []}, {}):
        for paths in (frozenset(), frozenset(owned)):
            assert codex_adoption_entry(
                "t", "browser", codex_leaves, doc, owned_paths=paths, foreign_paths=frozenset()
            ) == leaf_adoption_entry(
                CODEX_MCP_LAYOUT, "t", "browser", codex_leaves, doc, owned_paths=paths, foreign_paths=frozenset()
            )
    absent = codex_adoption_entry("t", "browser", codex_leaves, {}, owned_paths=frozenset(), foreign_paths=frozenset())
    assert absent.status is McpAdoptionStatus.ABSENT
    assert absent.product is Product.CODEX
    bad = codex_adoption_entry(
        "t", "browser", codex_leaves, {"mcp_servers": []}, owned_paths=frozenset(), foreign_paths=frozenset()
    )
    assert bad.detail == "mcp_servers is not a table"


def test_gemini_mcp_drifted_owned_leaf_is_conflict(tmp_path: Path) -> None:
    config = _config(tmp_path)
    _apply(config)
    document = _read_doc(config)
    document["mcpServers"]["shared-agent-memory"]["serverUrl"] = "http://127.0.0.1:1/mcp"  # type: ignore[index]
    _write_doc(config, document)

    (action,) = _mcp_actions(_plan(config))

    assert action.disposition is Disposition.CONFLICT
    assert "drift" in action.detail


def test_gemini_mcp_env_manifest_is_plan_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = _config(tmp_path, github=GITHUB)
    with pytest.raises(McpError, match="declares env_vars"):
        _plan(config)

    config_path = _write_cli_config(tmp_path)
    capsys.readouterr()
    assert cli.main(["plan", "-c", str(config_path)]) == 2
    assert "declares env_vars" in capsys.readouterr().err


def test_gemini_mcp_plan_is_read_only(tmp_path: Path) -> None:
    config = _config(tmp_path)
    _write_doc(config, {"mcpServers": {"personal": {"command": "p"}}})
    before = _destination(config).read_bytes()

    def state_listing() -> list[str]:
        return sorted(str(p) for p in config.state_dir.rglob("*")) if config.state_dir.exists() else []

    listing = state_listing()
    _plan(config)
    _plan(config)

    assert _destination(config).read_bytes() == before
    assert state_listing() == listing


# --- Task 8: adopt and release ---

AGY_ENTRY = {"mcpServers": {"shared-agent-memory": {"disabled": False, "serverUrl": MEMORY_URL}}}


def test_gemini_adopt_records_exact_agy_entry_without_touching_file(tmp_path: Path) -> None:
    config = _config(tmp_path)
    destination = _write_doc(config, AGY_ENTRY)
    before = destination.read_bytes()
    targets = config.targets
    inventory = discover_catalog(config)

    entries = adoption_entries(config, inventory, targets, frozenset())

    (entry,) = entries
    assert entry.status is McpAdoptionStatus.ADOPTABLE
    assert entry.unowned_keys == ("disabled",)
    record_adoption(config, targets, entries)
    state = read_mcp_leaf_state(config, targets[0])
    assert [e.path for e in state.entries] == [("mcpServers", "shared-agent-memory", "serverUrl")]
    assert state.created_containers == (("mcpServers", "shared-agent-memory"),)
    assert destination.read_bytes() == before
    assert [a.disposition for a in _mcp_actions(_plan(config))] == [Disposition.NOOP]


def test_gemini_adopt_rejects_undeclared_keys(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = _config(tmp_path)
    _write_doc(config, {"mcpServers": {"shared-agent-memory": {"serverUrl": MEMORY_URL, "env": {}}}})
    (entry,) = adoption_entries(config, discover_catalog(config), config.targets, frozenset())
    assert entry.status is McpAdoptionStatus.MISMATCH
    assert entry.detail == "undeclared: env"

    config_path = _write_cli_config(tmp_path)
    capsys.readouterr()
    assert cli.main(["mcp", "adopt", "--yes", "--json", "-c", str(config_path)]) == 1
    loaded = load_config(config_path)
    assert not mcp_state_path(loaded, loaded.targets[0]).exists()


def test_gemini_release_forgets_ownership_only(tmp_path: Path) -> None:
    config = _config(tmp_path)
    _apply(config)
    destination = _destination(config)
    before = destination.read_bytes()
    targets = config.targets

    entries = release_entries(config, targets, frozenset())

    assert entries == (
        McpReleaseEntry(
            "target",
            Product.GEMINI,
            "shared-agent-memory",
            McpReleaseStatus.RELEASABLE,
            "forget owned leaves: serverUrl",
        ),
    )
    record_release(config, targets, entries)
    assert not mcp_state_path(config, targets[0]).exists()
    assert destination.read_bytes() == before
    (action,) = _mcp_actions(_plan(config))
    assert action.disposition is Disposition.CONFLICT


def test_gemini_adopt_then_deselect_removes_table(tmp_path: Path) -> None:
    config = _config(tmp_path)
    destination = _write_doc(config, {**AGY_ENTRY, "theme": "x"})
    entries = adoption_entries(config, discover_catalog(config), config.targets, frozenset())
    record_adoption(config, config.targets, entries)

    _apply(_with_components(config, frozenset()))

    document = json.loads(destination.read_text(encoding="utf-8"))
    assert "shared-agent-memory" not in document.get("mcpServers", {})
    assert document["theme"] == "x"
