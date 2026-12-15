"""Small, non-secret ownership records for bridge-managed product state."""

from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent_config_bridge.catalog import Artifact, CatalogInventory, is_windows_portable_path_component
from agent_config_bridge.gemini_hooks import GEMINI_HOOK_PLUGIN_NAME, GEMINI_HOOK_SOURCE_ID
from agent_config_bridge.mcp import CODEX_MCP_LAYOUT, LEAF_MCP_PRODUCTS, LeafMcpLayout, leaf_mcp_layout
from agent_config_bridge.models import BridgeConfig, Component, LinkMode, Platform, Product, TargetConfig
from agent_config_bridge.path_safety import path_comparison_key
from agent_config_bridge.platforms import product_home_environment_unsets

__all__ = [
    "BridgeStateError",
    "HookPluginState",
    "InstructionStateEntry",
    "RegistrationState",
    "SchedulerState",
    "SettingStateEntry",
    "SettingsState",
    "SkillStateEntry",
    "desired_plugin_names",
    "effective_link_mode",
    "find_orphaned_target_states",
    "hook_plugin_state_path",
    "instruction_state_path",
    "McpState",
    "mcp_state_path",
    "read_claude_mcp_ownership",
    "read_hook_plugin_state",
    "read_instruction_state",
    "read_mcp_leaf_state",
    "read_mcp_state",
    "read_registration_state",
    "read_scheduler_state",
    "read_settings_state",
    "read_skill_state",
    "read_registered_plugins",
    "registration_state_path",
    "registration_marketplace_source",
    "scheduler_state_path",
    "settings_state_path",
    "skill_root_for_target",
    "skill_state_path",
    "write_claude_mcp_ownership",
    "write_hook_plugin_state",
    "write_instruction_state",
    "write_mcp_leaf_state",
    "write_mcp_state",
    "write_registered_plugins",
    "write_scheduler_state",
    "write_settings_state",
    "write_skill_state",
    "write_skill_state_entries",
]

_ARTIFACT_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class BridgeStateError(RuntimeError):
    """Raised when bridge ownership state is malformed or cannot be updated."""


@dataclass(frozen=True, slots=True)
class SkillStateEntry:
    """One standalone Skill previously managed for a target."""

    name: str
    mode: LinkMode
    source_id: str
    link_target: str | None


@dataclass(frozen=True, slots=True)
class InstructionStateEntry:
    """One instruction file previously managed for a target (ADR-5).

    ``relpath`` is the destination path below the target ``config_home`` in
    POSIX form. ``installed_digest`` is the newline-normalized content digest
    recorded for managed copies; symlinks record ``link_target`` instead.
    """

    relpath: str
    mode: LinkMode
    source_id: str
    link_target: str | None
    installed_digest: str | None


@dataclass(frozen=True, slots=True)
class RegistrationState:
    """Plugins and marketplace source previously reconciled for a target."""

    plugins: tuple[str, ...]
    marketplace_source: str | None


@dataclass(frozen=True, slots=True)
class McpState:
    """MCP server ownership for one target (ADR-0009), kept in ``mcp.json``.

    ``leaves`` records owned Codex ``mcp_servers`` or gemini ``mcpServers`` leaves and the containers
    the Bridge created or adopted. ``claude_servers`` records ``(name,
    spec_digest)`` pairs for Claude Code user-scope servers registered or
    adopted by the Bridge. Plugin registration state never holds MCP
    ownership, so a Bridge release without MCP support cannot drop it.
    """

    leaves: SettingsState
    claude_servers: tuple[tuple[str, str], ...] = ()

    @property
    def is_empty(self) -> bool:
        """Return whether the target owns no MCP leaves or registrations."""

        return not self.leaves.entries and not self.claude_servers


@dataclass(frozen=True, slots=True)
class SettingStateEntry:
    """One product setting leaf previously managed for a target."""

    source_id: str
    path: tuple[str, ...]
    value_digest: str


@dataclass(frozen=True, slots=True)
class SettingsState:
    """Ownership needed to update or remove selected product-setting leaves."""

    file_created: bool
    created_containers: tuple[tuple[str, ...], ...]
    entries: tuple[SettingStateEntry, ...]


@dataclass(frozen=True, slots=True)
class SchedulerState:
    """One host heartbeat previously registered for a target."""

    backend: str
    heartbeat_digest: str
    config_path: str


@dataclass(frozen=True, slots=True)
class HookPluginState:
    """Ownership proof for the gemini hook plugin directory; digests live in its marker."""

    name: str
    source_id: str


def desired_plugin_names(
    target: TargetConfig,
    inventory: CatalogInventory,
    hooks_for_target: tuple[Artifact, ...],
) -> tuple[str, ...]:
    """Return the ordered plugin IDs selected for one target.

    ``hooks_for_target`` must be the governance-gated hook set for this
    target; the synthetic hook plugin is desired only when that set is
    non-empty, so a fully gated-out target deregisters it on reconcile.
    """

    if target.product is Product.GEMINI:
        # Gemini hooks are a target-local managed copy, never a registered marketplace plugin.
        return ()
    names: list[str] = []
    if Component.PLUGINS in target.components:
        names.extend(artifact.name for artifact in inventory.plugins)
    if Component.HOOKS in target.components and hooks_for_target:
        names.append("agent-config-bridge-hooks")
    return tuple(names)


def registration_state_path(config: BridgeConfig, target: TargetConfig) -> Path:
    """Return the validated per-target plugin ownership record path."""

    return _state_path(config, target, "plugins.json")


def registration_marketplace_source(config: BridgeConfig, target: TargetConfig) -> str:
    """Return the normalized stable marketplace source recorded for a target."""

    return _path_identity(config.state_dir / "marketplace", target.platform)


def hook_plugin_state_path(config: BridgeConfig, target: TargetConfig) -> Path:
    """Return the validated per-target gemini hook-plugin ownership record path."""

    return _state_path(config, target, "hook-plugin.json")


def skill_state_path(config: BridgeConfig, target: TargetConfig) -> Path:
    """Return the validated per-target standalone Skill ownership record path."""

    return _state_path(config, target, "skills.json")


def settings_state_path(config: BridgeConfig, target: TargetConfig) -> Path:
    """Return the validated per-target setting ownership record path."""

    return _state_path(config, target, "settings.json")


def mcp_state_path(config: BridgeConfig, target: TargetConfig) -> Path:
    """Return the validated per-target MCP server ownership record path."""

    return _state_path(config, target, "mcp.json")


def instruction_state_path(config: BridgeConfig, target: TargetConfig) -> Path:
    """Return the validated per-target instruction ownership record path."""

    return _state_path(config, target, "instructions.json")


def scheduler_state_path(config: BridgeConfig, target: TargetConfig) -> Path:
    """Return the validated per-target host-scheduler ownership record path."""

    return _state_path(config, target, "scheduler.json")


def read_skill_state(config: BridgeConfig, target: TargetConfig) -> tuple[SkillStateEntry, ...]:
    """Read standalone Skills previously reconciled through ``agentbridge apply``."""

    path = skill_state_path(config, target)
    if not path.exists():
        if path.is_symlink():
            raise BridgeStateError(f"skill ownership state is a broken symlink: {path}")
        return ()
    if not path.is_file() or path.is_symlink():
        raise BridgeStateError(f"skill ownership state is not a regular file: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload["schema_version"] != 2 or payload["target"] != target.name:
            raise ValueError("schema version or target does not match")
        _require_identity(payload, _skill_identity(target), path)
        raw_skills = payload["skills"]
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise BridgeStateError(f"invalid skill ownership state: {path}") from exc
    if not isinstance(raw_skills, list):
        raise BridgeStateError(f"invalid skill list in ownership state: {path}")

    entries: list[SkillStateEntry] = []
    names: set[str] = set()
    for raw_entry in raw_skills:
        if not isinstance(raw_entry, dict):
            raise BridgeStateError(f"invalid skill entry in ownership state: {path}")
        try:
            name = raw_entry["name"]
            mode = LinkMode(raw_entry["mode"])
            source_id = raw_entry["source_id"]
            link_target = raw_entry.get("link_target")
        except (KeyError, TypeError, ValueError) as exc:
            raise BridgeStateError(f"invalid skill entry in ownership state: {path}") from exc
        if (
            not isinstance(name, str)
            or _ARTIFACT_NAME.fullmatch(name) is None
            or name in names
            or mode is LinkMode.AUTO
            or source_id != f"skills/{name}"
            or (link_target is not None and not isinstance(link_target, str))
            or (mode is LinkMode.SYMLINK and not link_target)
            or (mode is LinkMode.COPY and link_target is not None)
        ):
            raise BridgeStateError(f"invalid skill entry in ownership state: {path}")
        names.add(name)
        entries.append(
            SkillStateEntry(
                name=name,
                mode=mode,
                source_id=source_id,
                link_target=link_target,
            )
        )
    return tuple(entries)


def read_instruction_state(config: BridgeConfig, target: TargetConfig) -> tuple[InstructionStateEntry, ...]:
    """Read instruction files previously reconciled through ``agentbridge apply``."""

    path = instruction_state_path(config, target)
    if not path.exists():
        if path.is_symlink():
            raise BridgeStateError(f"instruction ownership state is a broken symlink: {path}")
        return ()
    payload = _read_state_payload(path, "instruction ownership state")
    try:
        if payload["schema_version"] != 1 or payload["target"] != target.name:
            raise ValueError("schema version or target does not match")
        _require_identity(payload, _instruction_identity(target), path)
        raw_entries = payload["instructions"]
    except (KeyError, TypeError, ValueError) as exc:
        raise BridgeStateError(f"invalid instruction ownership state: {path}") from exc
    if not isinstance(raw_entries, list):
        raise BridgeStateError(f"invalid instruction list in ownership state: {path}")

    entries: list[InstructionStateEntry] = []
    relpaths: set[str] = set()
    for raw_entry in raw_entries:
        if not isinstance(raw_entry, dict):
            raise BridgeStateError(f"invalid instruction entry in ownership state: {path}")
        try:
            relpath = raw_entry["relpath"]
            mode = LinkMode(raw_entry["mode"])
            source_id = raw_entry["source_id"]
            link_target = raw_entry.get("link_target")
            installed_digest = raw_entry.get("installed_digest")
        except (KeyError, TypeError, ValueError) as exc:
            raise BridgeStateError(f"invalid instruction entry in ownership state: {path}") from exc
        if (
            not _is_valid_instruction_relpath(relpath)
            or relpath in relpaths
            or mode is LinkMode.AUTO
            or not isinstance(source_id, str)
            or not source_id.startswith("instructions/")
            or _ARTIFACT_NAME.fullmatch(source_id.removeprefix("instructions/")) is None
            or (link_target is not None and not isinstance(link_target, str))
            or (mode is LinkMode.SYMLINK and (not link_target or installed_digest is not None))
            or (
                mode is LinkMode.COPY
                and (
                    link_target is not None
                    or not isinstance(installed_digest, str)
                    or _SHA256.fullmatch(installed_digest) is None
                )
            )
        ):
            raise BridgeStateError(f"invalid instruction entry in ownership state: {path}")
        relpaths.add(relpath)
        entries.append(
            InstructionStateEntry(
                relpath=relpath,
                mode=mode,
                source_id=source_id,
                link_target=link_target,
                installed_digest=installed_digest,
            )
        )
    return tuple(entries)


def write_instruction_state(
    config: BridgeConfig,
    target: TargetConfig,
    entries: tuple[InstructionStateEntry, ...],
) -> None:
    """Atomically record the desired instruction files for one target.

    ``entries`` must be the governance-gated desired set for this target —
    recording gated-out files would make the next plan retract them forever.
    """

    path = instruction_state_path(config, target)
    if not entries:
        _remove_state_document(path, "instruction ownership state")
        return
    _write_state_document(
        path,
        {
            "schema_version": 1,
            "target": target.name,
            "identity": _instruction_identity(target),
            "instructions": [
                {
                    "relpath": entry.relpath,
                    "mode": entry.mode.value,
                    "source_id": entry.source_id,
                    "link_target": entry.link_target,
                    "installed_digest": entry.installed_digest,
                }
                for entry in entries
            ],
        },
        "instruction ownership state",
    )


def _is_valid_instruction_relpath(relpath: object) -> bool:
    """Reject traversal and any component the catalog itself would refuse.

    The Windows-portability check is load-bearing, not cosmetic: a component
    such as ``D:evil.md`` would re-anchor ``PureWindowsPath.joinpath`` to
    another drive, letting a tampered state file point a removal outside the
    target ``config_home``.
    """

    if not isinstance(relpath, str) or not relpath or "\\" in relpath or "\x00" in relpath:
        return False
    parts = relpath.split("/")
    return all(part not in {"", ".", ".."} and is_windows_portable_path_component(part) for part in parts)


def read_registered_plugins(config: BridgeConfig, target: TargetConfig) -> tuple[str, ...]:
    """Read plugin IDs previously registered through ``agentbridge register``."""

    return read_registration_state(config, target).plugins


def read_settings_state(config: BridgeConfig, target: TargetConfig) -> SettingsState:
    """Read product-setting leaves previously reconciled through apply."""

    return _read_leaf_state(
        settings_state_path(config, target),
        "settings ownership state",
        target,
        _settings_identity(target),
        entries_key="settings",
        valid_entry=lambda source_id, _path: source_id.startswith("settings/") and "\x00" not in source_id,
        valid_container=lambda _path: True,
    )


def read_mcp_state(config: BridgeConfig, target: TargetConfig) -> McpState:
    """Read MCP server ownership recorded by apply, register, or adoption.

    MCP ownership is recorded separately from Settings bundles and Plugin
    registrations so each component can be selected or deselected, and each
    record rolled back, without touching the others.
    """

    path = mcp_state_path(config, target)
    if not path.exists():
        if path.is_symlink():
            raise BridgeStateError(f"MCP ownership state is a broken symlink: {path}")
        return McpState(leaves=SettingsState(file_created=False, created_containers=(), entries=()))
    payload = _read_state_payload(path, "MCP ownership state")
    layout = leaf_mcp_layout(target.product) if target.product in LEAF_MCP_PRODUCTS else CODEX_MCP_LAYOUT
    leaves = _parse_leaf_state(
        payload,
        path,
        "MCP ownership state",
        target,
        _mcp_identity(target),
        entries_key="mcp_leaves",
        valid_entry=_mcp_leaf_validator(layout),
        valid_container=lambda container: container[0] == layout.container and len(container) <= 2,
    )
    raw_claude = payload.get("claude_servers")
    if not isinstance(raw_claude, dict) or not all(
        isinstance(name, str)
        and _ARTIFACT_NAME.fullmatch(name) is not None
        and isinstance(digest, str)
        and _SHA256.fullmatch(digest) is not None
        for name, digest in raw_claude.items()
    ):
        raise BridgeStateError(f"invalid Claude MCP server ownership in MCP ownership state: {path}")
    if raw_claude and target.product is not Product.CLAUDE_CODE:
        raise BridgeStateError(f"Claude MCP server ownership recorded for a non-Claude target: {path}")
    if leaves.entries and target.product not in LEAF_MCP_PRODUCTS:
        raise BridgeStateError(
            f"MCP leaf ownership recorded for a target whose product has no owned MCP leaves: {path}"
        )
    return McpState(leaves=leaves, claude_servers=tuple(sorted(raw_claude.items())))


def read_mcp_leaf_state(config: BridgeConfig, target: TargetConfig) -> SettingsState:
    """Read owned Codex or gemini MCP leaves and Bridge-held containers."""

    return read_mcp_state(config, target).leaves


def read_claude_mcp_ownership(config: BridgeConfig, target: TargetConfig) -> tuple[tuple[str, str], ...]:
    """Read ``(name, spec_digest)`` pairs for Bridge-owned Claude Code MCP servers."""

    return read_mcp_state(config, target).claude_servers


def _mcp_leaf_validator(layout: LeafMcpLayout) -> Callable[[str, tuple[str, ...]], bool]:
    def valid(source_id: str, path: tuple[str, ...]) -> bool:
        name = source_id.removeprefix("mcp/")
        return (
            source_id.startswith("mcp/")
            and _ARTIFACT_NAME.fullmatch(name) is not None
            and len(path) == 3
            and path[:2] == (layout.container, name)
            and path[2] in layout.server_keys
        )

    return valid


def _read_leaf_state(
    path: Path,
    description: str,
    target: TargetConfig,
    identity: dict[str, str],
    *,
    entries_key: str,
    valid_entry: Callable[[str, tuple[str, ...]], bool],
    valid_container: Callable[[tuple[str, ...]], bool],
) -> SettingsState:
    if not path.exists():
        if path.is_symlink():
            raise BridgeStateError(f"{description} is a broken symlink: {path}")
        return SettingsState(file_created=False, created_containers=(), entries=())
    payload = _read_state_payload(path, description)
    return _parse_leaf_state(
        payload,
        path,
        description,
        target,
        identity,
        entries_key=entries_key,
        valid_entry=valid_entry,
        valid_container=valid_container,
    )


def _parse_leaf_state(
    payload: dict[str, Any],
    path: Path,
    description: str,
    target: TargetConfig,
    identity: dict[str, str],
    *,
    entries_key: str,
    valid_entry: Callable[[str, tuple[str, ...]], bool],
    valid_container: Callable[[tuple[str, ...]], bool],
) -> SettingsState:
    try:
        if payload["schema_version"] != 1 or payload["target"] != target.name:
            raise ValueError("schema version or target does not match")
        _require_identity(payload, identity, path)
        file_created = payload["file_created"]
        raw_containers = payload["created_containers"]
        raw_entries = payload[entries_key]
    except (KeyError, TypeError, ValueError) as exc:
        raise BridgeStateError(f"invalid {description}: {path}") from exc
    if type(file_created) is not bool or not isinstance(raw_containers, list) or not isinstance(raw_entries, list):
        raise BridgeStateError(f"invalid {description}: {path}")

    containers = tuple(_parse_setting_path(item, path) for item in raw_containers)
    if len(containers) != len(set(containers)) or not all(valid_container(item) for item in containers):
        raise BridgeStateError(f"invalid created containers in {description}: {path}")

    entries: list[SettingStateEntry] = []
    seen_paths: set[tuple[str, ...]] = set()
    for raw_entry in raw_entries:
        if not isinstance(raw_entry, dict):
            raise BridgeStateError(f"invalid entry in {description}: {path}")
        source_id = raw_entry.get("source_id")
        value_digest = raw_entry.get("value_digest")
        setting_path = _parse_setting_path(raw_entry.get("path"), path)
        if (
            not isinstance(source_id, str)
            or not valid_entry(source_id, setting_path)
            or not isinstance(value_digest, str)
            or _SHA256.fullmatch(value_digest) is None
            or setting_path in seen_paths
        ):
            raise BridgeStateError(f"invalid entry in {description}: {path}")
        seen_paths.add(setting_path)
        entries.append(SettingStateEntry(source_id=source_id, path=setting_path, value_digest=value_digest))
    return SettingsState(file_created=file_created, created_containers=containers, entries=tuple(entries))


def read_scheduler_state(config: BridgeConfig, target: TargetConfig) -> SchedulerState | None:
    """Read a host heartbeat registration previously reconciled through register."""

    path = scheduler_state_path(config, target)
    if not path.exists():
        if path.is_symlink():
            raise BridgeStateError(f"scheduler ownership state is a broken symlink: {path}")
        return None
    payload = _read_state_payload(path, "scheduler ownership state")
    try:
        if payload["schema_version"] != 1 or payload["target"] != target.name:
            raise ValueError("schema version or target does not match")
        _require_identity(payload, _scheduler_identity(target), path)
        backend = payload["backend"]
        heartbeat_digest = payload["heartbeat_digest"]
        config_path = payload["config_path"]
    except (KeyError, TypeError, ValueError) as exc:
        raise BridgeStateError(f"invalid scheduler ownership state: {path}") from exc
    if (
        backend not in {"cron", "task-scheduler"}
        or not isinstance(heartbeat_digest, str)
        or _SHA256.fullmatch(heartbeat_digest) is None
        or not isinstance(config_path, str)
        or not config_path
    ):
        raise BridgeStateError(f"invalid scheduler ownership state: {path}")
    return SchedulerState(backend=backend, heartbeat_digest=heartbeat_digest, config_path=config_path)


def read_registration_state(config: BridgeConfig, target: TargetConfig) -> RegistrationState:
    """Read registered Plugin IDs and their recorded marketplace source."""

    path = registration_state_path(config, target)
    if not path.exists():
        if path.is_symlink():
            raise BridgeStateError(f"plugin ownership state is a broken symlink: {path}")
        return RegistrationState(plugins=(), marketplace_source=None)
    if not path.is_file() or path.is_symlink():
        raise BridgeStateError(f"plugin ownership state is not a regular file: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload["schema_version"] != 2 or payload["target"] != target.name:
            raise ValueError("schema version or target does not match")
        _require_identity(payload, _registration_identity(target), path)
        raw_plugins = payload["plugins"]
        marketplace_source = payload["marketplace_source"]
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise BridgeStateError(f"invalid plugin ownership state: {path}") from exc
    if not isinstance(raw_plugins, list) or not all(
        isinstance(name, str) and (_ARTIFACT_NAME.fullmatch(name) is not None or name == "agent-config-bridge-hooks")
        for name in raw_plugins
    ):
        raise BridgeStateError(f"invalid plugin list in ownership state: {path}")
    plugins = tuple(raw_plugins)
    if len(plugins) != len(set(plugins)):
        raise BridgeStateError(f"duplicate plugin IDs in ownership state: {path}")
    if not isinstance(marketplace_source, str) or not marketplace_source:
        raise BridgeStateError(f"invalid marketplace source in ownership state: {path}")
    return RegistrationState(plugins=plugins, marketplace_source=marketplace_source)


def write_registered_plugins(
    config: BridgeConfig,
    target: TargetConfig,
    plugins: tuple[str, ...],
) -> None:
    """Atomically record the plugin IDs reconciled for one target."""

    path = registration_state_path(config, target)
    if not plugins:
        _remove_state_document(path, "plugin ownership state")
        return
    payload: dict[str, Any] = {
        "schema_version": 2,
        "target": target.name,
        "identity": _registration_identity(target),
        "marketplace_source": registration_marketplace_source(config, target),
        "plugins": list(plugins),
    }
    _write_state_document(path, payload, "plugin ownership state")


def write_settings_state(
    config: BridgeConfig,
    target: TargetConfig,
    state: SettingsState,
) -> None:
    """Atomically record owned product-setting leaves for one target."""

    path = settings_state_path(config, target)
    if not state.entries:
        _remove_state_document(path, "settings ownership state")
        return
    payload: dict[str, Any] = {
        "schema_version": 1,
        "target": target.name,
        "identity": _settings_identity(target),
        "file_created": state.file_created,
        "created_containers": [list(item) for item in state.created_containers],
        "settings": [
            {
                "source_id": entry.source_id,
                "path": list(entry.path),
                "value_digest": entry.value_digest,
            }
            for entry in state.entries
        ],
    }
    _write_state_document(path, payload, "settings ownership state")


def write_mcp_state(config: BridgeConfig, target: TargetConfig, state: McpState) -> None:
    """Atomically record MCP server ownership; an empty record removes ``mcp.json``."""

    path = mcp_state_path(config, target)
    if state.is_empty:
        _remove_state_document(path, "MCP ownership state")
        return
    leaves = state.leaves if state.leaves.entries else SettingsState(False, (), ())
    payload: dict[str, Any] = {
        "schema_version": 1,
        "target": target.name,
        "identity": _mcp_identity(target),
        "file_created": leaves.file_created,
        "created_containers": [list(item) for item in leaves.created_containers],
        "mcp_leaves": [
            {
                "source_id": entry.source_id,
                "path": list(entry.path),
                "value_digest": entry.value_digest,
            }
            for entry in leaves.entries
        ],
        "claude_servers": dict(sorted(state.claude_servers)),
    }
    _write_state_document(path, payload, "MCP ownership state")


def write_mcp_leaf_state(config: BridgeConfig, target: TargetConfig, leaves: SettingsState) -> None:
    """Record owned Codex or gemini MCP leaves, keeping any Claude registration ownership."""

    current = read_mcp_state(config, target)
    write_mcp_state(config, target, McpState(leaves=leaves, claude_servers=current.claude_servers))


def write_claude_mcp_ownership(
    config: BridgeConfig,
    target: TargetConfig,
    servers: tuple[tuple[str, str], ...],
) -> None:
    """Record Bridge-owned Claude MCP servers, keeping any Codex leaf ownership."""

    current = read_mcp_state(config, target)
    write_mcp_state(config, target, McpState(leaves=current.leaves, claude_servers=tuple(sorted(servers))))


def read_hook_plugin_state(config: BridgeConfig, target: TargetConfig) -> HookPluginState | None:
    """Read the gemini hook-plugin ownership record, or ``None`` when absent."""

    path = hook_plugin_state_path(config, target)
    if not path.exists():
        if path.is_symlink():
            raise BridgeStateError(f"hook plugin ownership state is a broken symlink: {path}")
        return None
    payload = _read_state_payload(path, "hook plugin ownership state")
    try:
        if (
            type(payload["schema_version"]) is not int
            or payload["schema_version"] != 1
            or payload["target"] != target.name
        ):
            raise ValueError("schema version or target does not match")
        _require_identity(payload, _hook_plugin_identity(target), path)
        if payload["plugin"] != GEMINI_HOOK_PLUGIN_NAME or payload["source_id"] != GEMINI_HOOK_SOURCE_ID:
            raise ValueError("plugin or source does not match")
    except (KeyError, ValueError) as exc:
        raise BridgeStateError(f"invalid hook plugin ownership state: {path}") from exc
    return HookPluginState(name=GEMINI_HOOK_PLUGIN_NAME, source_id=GEMINI_HOOK_SOURCE_ID)


def write_hook_plugin_state(config: BridgeConfig, target: TargetConfig, state: HookPluginState | None) -> None:
    """Atomically record or clear the gemini hook-plugin ownership record."""

    path = hook_plugin_state_path(config, target)
    if state is None:
        _remove_state_document(path, "hook plugin ownership state")
        return
    if state.name != GEMINI_HOOK_PLUGIN_NAME or state.source_id != GEMINI_HOOK_SOURCE_ID:
        raise BridgeStateError(f"refusing to record unexpected hook plugin ownership: {path}")
    _write_state_document(
        path,
        {
            "schema_version": 1,
            "target": target.name,
            "identity": _hook_plugin_identity(target),
            "plugin": state.name,
            "source_id": state.source_id,
        },
        "hook plugin ownership state",
    )


def write_scheduler_state(
    config: BridgeConfig,
    target: TargetConfig,
    state: SchedulerState | None,
) -> None:
    """Atomically record or clear one host scheduler registration."""

    path = scheduler_state_path(config, target)
    if state is None:
        _remove_state_document(path, "scheduler ownership state")
        return
    _write_state_document(
        path,
        {
            "schema_version": 1,
            "target": target.name,
            "identity": _scheduler_identity(target),
            "backend": state.backend,
            "heartbeat_digest": state.heartbeat_digest,
            "config_path": state.config_path,
        },
        "scheduler ownership state",
    )


def write_skill_state(
    config: BridgeConfig,
    target: TargetConfig,
    skills: tuple[Artifact, ...],
) -> None:
    """Atomically record the desired standalone Skills for one target.

    ``skills`` must be the governance-gated desired set for this target, not
    the raw catalog inventory — recording gated-out skills would make the next
    plan retract them again forever.
    """

    entries: list[SkillStateEntry] = []
    if Component.SKILLS in target.components:
        mode = effective_link_mode(config.link_mode, target.platform)
        for skill in skills:
            entries.append(
                SkillStateEntry(
                    name=skill.name,
                    mode=mode,
                    source_id=f"skills/{skill.name}",
                    link_target=str(skill.path.resolve()) if mode is LinkMode.SYMLINK else None,
                )
            )
    write_skill_state_entries(config, target, tuple(entries))


def write_skill_state_entries(
    config: BridgeConfig,
    target: TargetConfig,
    entries: tuple[SkillStateEntry, ...],
) -> None:
    """Atomically checkpoint the exact standalone Skill ownership entries."""

    path = skill_state_path(config, target)
    if not entries:
        _remove_state_document(path, "skill ownership state")
        return
    _write_state_document(
        path,
        {
            "schema_version": 2,
            "target": target.name,
            "identity": _skill_identity(target),
            "skills": [
                {
                    "name": entry.name,
                    "mode": entry.mode.value,
                    "source_id": entry.source_id,
                    "link_target": entry.link_target,
                }
                for entry in sorted(entries, key=lambda item: item.name)
            ],
        },
        "skill ownership state",
    )


def effective_link_mode(mode: LinkMode, platform: Platform) -> LinkMode:
    """Resolve AUTO into the concrete installation mode used on one platform."""

    if mode is not LinkMode.AUTO:
        return mode
    return LinkMode.COPY if platform is Platform.WINDOWS else LinkMode.SYMLINK


def skill_root_for_target(target: TargetConfig) -> Path | None:
    """Return the standalone Skill discovery root one target deploys into.

    A gemini target has no Skill root: agy reads the Codex ``~/.agents/skills``
    projection instead.
    """

    if target.product is Product.CODEX:
        return target.user_home / ".agents" / "skills"
    if target.product is Product.GEMINI:
        return None
    return target.config_home / "skills"


def find_orphaned_target_states(config: BridgeConfig) -> tuple[str, ...]:
    """Return ownership-state target IDs that have no enabled matching target."""

    targets_root = config.state_dir / "targets"
    if not targets_root.exists():
        if targets_root.is_symlink():
            raise BridgeStateError(f"target ownership state root is a broken symlink: {targets_root}")
        return ()
    state_root = config.state_dir.resolve()
    try:
        resolved_targets_root = targets_root.resolve(strict=True)
        resolved_targets_root.relative_to(state_root)
    except (OSError, RuntimeError, ValueError) as exc:
        raise BridgeStateError(f"target ownership state escapes configured state_dir: {targets_root}") from exc
    if targets_root.is_symlink() or not resolved_targets_root.is_dir():
        raise BridgeStateError(f"target ownership state root is not a regular directory: {targets_root}")

    enabled_names = {target.name for target in config.targets if target.enabled}
    orphaned: list[str] = []
    for candidate in sorted(resolved_targets_root.iterdir(), key=lambda path: path.name):
        if candidate.is_symlink() or not candidate.is_dir() or _ARTIFACT_NAME.fullmatch(candidate.name) is None:
            raise BridgeStateError(f"invalid target ownership state directory: {candidate}")
        has_state = any(
            (candidate / filename).exists()
            for filename in (
                "skills.json",
                "plugins.json",
                "settings.json",
                "scheduler.json",
                "instructions.json",
                "mcp.json",
                "hook-plugin.json",
            )
        )
        if has_state and candidate.name not in enabled_names:
            orphaned.append(candidate.name)
    return tuple(orphaned)


def _skill_identity(target: TargetConfig) -> dict[str, str]:
    skill_root = skill_root_for_target(target)
    if skill_root is None:
        raise BridgeStateError(
            f"target {target.name!r} has no Skill root; restore the previous product and reconcile "
            "with components=[] before switching this target to gemini"
        )
    return {
        "product": target.product.value,
        "platform": target.platform.value,
        "skill_root": _path_identity(skill_root, target.platform),
    }


def _registration_identity(target: TargetConfig) -> dict[str, str]:
    return {
        "product": target.product.value,
        "platform": target.platform.value,
        "config_home": _path_identity(target.config_home, target.platform),
    }


def _instruction_identity(target: TargetConfig) -> dict[str, str]:
    return {
        "product": target.product.value,
        "platform": target.platform.value,
        "config_home": _path_identity(target.config_home, target.platform),
    }


def _mcp_identity(target: TargetConfig) -> dict[str, str]:
    """Bind MCP ownership to the product file that holds the entries."""

    if target.product is Product.CODEX:
        mcp_file = target.config_home / "config.toml"
    elif target.product is Product.GEMINI:
        mcp_file = target.config_home / "mcp_config.json"
    elif product_home_environment_unsets(target):
        mcp_file = target.user_home / ".claude.json"
    else:
        mcp_file = target.config_home / ".claude.json"
    return {
        "product": target.product.value,
        "platform": target.platform.value,
        "mcp_file": _path_identity(mcp_file, target.platform),
    }


def _settings_identity(target: TargetConfig) -> dict[str, str]:
    filename = "config.toml" if target.product is Product.CODEX else "settings.json"
    return {
        "product": target.product.value,
        "platform": target.platform.value,
        "settings_file": _path_identity(target.config_home / filename, target.platform),
    }


def _scheduler_identity(target: TargetConfig) -> dict[str, str]:
    return {
        "product": target.product.value,
        "platform": target.platform.value,
        "user_home": _path_identity(target.user_home, target.platform),
        "config_home": _path_identity(target.config_home, target.platform),
    }


def _hook_plugin_identity(target: TargetConfig) -> dict[str, str]:
    return {
        "product": target.product.value,
        "platform": target.platform.value,
        "config_home": _path_identity(target.config_home, target.platform),
    }


def _require_identity(payload: dict[str, Any], expected: dict[str, str], path: Path) -> None:
    if payload.get("identity") != expected:
        raise BridgeStateError(
            f"ownership state identity does not match the configured target: {path}; "
            "restore the previous target identity and reconcile with components=[] before changing it"
        )


def _path_identity(path: Path, platform: Platform) -> str:
    return path_comparison_key(path, windows=platform is Platform.WINDOWS)


def _parse_setting_path(value: object, state_path: Path) -> tuple[str, ...]:
    if not isinstance(value, list) or not value or not all(isinstance(part, str) and part for part in value):
        raise BridgeStateError(f"invalid setting path in ownership state: {state_path}")
    return tuple(value)


def _read_state_payload(path: Path, description: str) -> dict[str, Any]:
    if not path.is_file() or path.is_symlink():
        raise BridgeStateError(f"{description} is not a regular file: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BridgeStateError(f"invalid {description}: {path}") from exc
    if not isinstance(payload, dict):
        raise BridgeStateError(f"invalid {description}: {path}")
    return payload


def _write_state_document(path: Path, payload: dict[str, Any], description: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _chmod_if_supported(path.parent, 0o700)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        _chmod_if_supported(temporary, 0o600)
        os.replace(temporary, path)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise BridgeStateError(f"could not update {description}: {path}: {exc}") from exc


def _remove_state_document(path: Path, description: str) -> None:
    if not path.exists():
        if path.is_symlink():
            raise BridgeStateError(f"cannot remove broken-symlink {description}: {path}")
        return
    if path.is_symlink() or not path.is_file():
        raise BridgeStateError(f"cannot remove non-regular {description}: {path}")
    try:
        path.unlink()
        path.parent.rmdir()
    except OSError as exc:
        if path.exists():
            raise BridgeStateError(f"could not remove {description}: {path}: {exc}") from exc


def _state_path(config: BridgeConfig, target: TargetConfig, filename: str) -> Path:
    state_root = config.state_dir.resolve()
    candidate = config.state_dir / "targets" / target.name / filename
    try:
        candidate.parent.resolve().relative_to(state_root)
    except (OSError, RuntimeError, ValueError) as exc:
        raise BridgeStateError(f"target state path escapes configured state_dir: {candidate}") from exc
    return candidate


def _chmod_if_supported(path: Path, mode: int) -> None:
    try:
        path.chmod(mode)
    except OSError:
        # Windows ACLs do not map cleanly to POSIX mode bits. The parent user's
        # ACL remains authoritative there.
        return
