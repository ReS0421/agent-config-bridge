"""Read-only environment diagnostics for configured bridge targets."""

from __future__ import annotations

import errno
import json
import os
import shutil
import stat
import subprocess
import tomllib
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from agent_config_bridge.catalog import CatalogInventory
from agent_config_bridge.gemini_hooks import GEMINI_HOOK_PLUGIN_NAME
from agent_config_bridge.governance import (
    GovernanceError,
    GovernanceMode,
    GovernanceSeverity,
    resolve_inventory,
    run_governance,
)
from agent_config_bridge.marketplace_registry import MarketplaceRegistryError, probe_marketplace_source
from agent_config_bridge.mcp import LEAF_MCP_PRODUCTS, McpError, McpServer, discover_mcp_servers
from agent_config_bridge.models import BridgeConfig, Component, Platform, Product, Surface, TargetConfig
from agent_config_bridge.path_safety import is_directory_reparse_point, path_comparison_key
from agent_config_bridge.planner import (
    CommandHint,
    Disposition,
    SyncPlan,
    desired_mcp_servers,
    mcp_unowned_keys,
    plan_claude_mcp,
    plan_leaf_mcp,
)
from agent_config_bridge.platforms import current_platform, product_command, scope_product_home_environment
from agent_config_bridge.provenance import ROOT_MARKER_FILENAME, read_skill_root_marker
from agent_config_bridge.scheduler_registration import SchedulerRegistrationError, validate_vendor_executable
from agent_config_bridge.settings import (
    SettingDisposition,
    SettingIssue,
    SettingsError,
    read_settings_document,
    safe_key,
)
from agent_config_bridge.state import (
    BridgeStateError,
    find_orphaned_target_states,
    read_mcp_state,
    read_registration_state,
    registration_marketplace_source,
    skill_root_for_target,
)

__all__ = ["CheckLevel", "DoctorCheck", "run_doctor"]


class CheckLevel(StrEnum):
    """Diagnostic severity."""

    OK = "ok"
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class DoctorCheck:
    """One diagnostic result."""

    level: CheckLevel
    code: str
    message: str
    target: str | None = None


def run_doctor(config: BridgeConfig, inventory: CatalogInventory, plan: SyncPlan) -> tuple[DoctorCheck, ...]:
    """Inspect target health without changing files or product state."""

    checks: list[DoctorCheck] = [
        DoctorCheck(
            CheckLevel.OK,
            "catalog.valid",
            (
                f"catalog contains {len(inventory.skills)} skills, {len(inventory.plugins)} plugins, "
                f"{len(inventory.hooks)} hook bundles, {len(inventory.settings)} settings bundles, "
                f"{len(inventory.schedules)} schedules, {len(inventory.instructions)} instruction bundles, "
                f"and {len(inventory.mcp)} MCP servers"
            ),
        )
    ]

    conflict_count = sum(action.disposition is Disposition.CONFLICT for action in plan.actions)
    checks.append(
        DoctorCheck(
            CheckLevel.ERROR if conflict_count else CheckLevel.OK,
            "plan.conflicts",
            f"plan contains {conflict_count} conflicts",
        )
    )

    checks.append(_governance_check(inventory))

    for target_name in find_orphaned_target_states(config):
        checks.append(
            DoctorCheck(
                CheckLevel.ERROR,
                "state.orphaned-target",
                (
                    "ownership state has no enabled matching target; apply/register are blocked until the identity "
                    "is restored and reconciled with components=[]"
                ),
                target_name,
            )
        )

    direct_skill_count = len(inventory.skills)
    if direct_skill_count > 90:
        checks.append(
            DoctorCheck(
                CheckLevel.WARNING,
                "skills.large-catalog",
                (
                    f"{direct_skill_count} direct skills may approach product discovery/context limits; "
                    "prefer repo-scoped skills or plugins for narrower activation"
                ),
            )
        )

    host_platform = current_platform()
    current_codex_home = os.environ.get("CODEX_HOME")
    for target in config.targets:
        if not target.enabled:
            checks.append(DoctorCheck(CheckLevel.INFO, "target.disabled", "target is disabled", target.name))
            continue

        checks.append(_home_check(target.name, target.user_home))
        checks.append(_config_home_check(target.name, target.config_home))
        skill_root_redirect = _skill_discovery_root_redirect_check(target)
        if skill_root_redirect is not None:
            checks.append(skill_root_redirect)
        if Component.SKILLS in target.components:
            provenance = _skill_provenance_check(target, inventory)
            if provenance is not None:
                checks.append(provenance)

        same_platform = target.platform is host_platform
        # Only marketplace and Plugin/Hook commands need the marketplace
        # preflight; Claude MCP registration hints have their own checks.
        target_commands = tuple(
            command
            for command in plan.commands
            if command.target == target.name and command.component is Component.PLUGINS
        )
        marketplace_relevant = _marketplace_preflight_relevant(target, inventory, target_commands)
        if not same_platform:
            checks.append(
                DoctorCheck(
                    CheckLevel.INFO,
                    "target.platform-mismatch",
                    (
                        f"target platform is {target.platform.value}, current process is {host_platform.value}; "
                        "skipped executable and product-setting probes"
                    ),
                    target.name,
                )
            )
            if marketplace_relevant:
                checks.append(
                    DoctorCheck(
                        CheckLevel.INFO,
                        "plugins.marketplace-preflight",
                        "marketplace ownership preflight skipped for an unsupported target platform",
                        target.name,
                    )
                )
        else:
            checks.append(_executable_check(target))
            if marketplace_relevant:
                checks.append(_marketplace_preflight_check(config, target, target_commands))

        if same_platform and target.product is Product.CODEX and current_codex_home:
            expected_path = target.config_home.resolve()
            actual_path = Path(current_codex_home).expanduser().resolve()
            windows = target.platform is Platform.WINDOWS
            if path_comparison_key(actual_path, windows=windows) != path_comparison_key(
                expected_path,
                windows=windows,
            ):
                checks.append(
                    DoctorCheck(
                        CheckLevel.WARNING,
                        "codex.home-mismatch",
                        f"process CODEX_HOME is {actual_path}, target config_home is {expected_path}",
                        target.name,
                    )
                )

        if same_platform and target.product is Product.GEMINI:
            checks.extend(_gemini_host_checks(target))

        if same_platform and Component.HOOKS in target.components:
            checks.extend(_hook_feature_checks(target.name, target.product, target.config_home))

        if Component.SETTINGS in target.components:
            filename = "config.toml" if target.product is Product.CODEX else "settings.json"
            checks.append(
                DoctorCheck(
                    CheckLevel.INFO,
                    "settings.owned-leaves",
                    f"settings are merged as owned leaves into {target.config_home / filename}",
                    target.name,
                )
            )

        if Component.SCHEDULES in target.components:
            checks.append(
                DoctorCheck(
                    CheckLevel.INFO,
                    "schedules.host-managed",
                    (
                        "recurring runs use the host scheduler and product CLI; they do not appear in "
                        "the product-native Desktop scheduler"
                    ),
                    target.name,
                )
            )
            scheduler = {Platform.LINUX: "crontab", Platform.WINDOWS: "schtasks.exe"}.get(target.platform)
            if same_platform and scheduler is not None:
                scheduler_path = shutil.which(scheduler)
                checks.append(
                    DoctorCheck(
                        CheckLevel.OK if scheduler_path else CheckLevel.WARNING,
                        "schedules.backend",
                        f"host scheduler executable: {scheduler_path or f'{scheduler} not found on PATH'}",
                        target.name,
                    )
                )

        if (
            target.product is Product.CLAUDE_CODE
            and Surface.DESKTOP in target.surfaces
            and (Component.PLUGINS in target.components or Component.HOOKS in target.components)
        ):
            checks.append(
                DoctorCheck(
                    CheckLevel.INFO,
                    "claude.desktop-session-limit",
                    (
                        "Claude Code Desktop plugins require Local or SSH sessions; "
                        "Remote (cloud) and WSL sessions do not load them"
                    ),
                    target.name,
                )
            )

    checks.extend(_gemini_skill_projection_checks(config, inventory))
    checks.extend(_mcp_checks(config, inventory))
    return tuple(checks)


_MCP_ISSUE_CHECKS = {
    SettingIssue.DRIFT: (
        "mcp.drift",
        "owned MCP entries changed outside the Bridge: {names}; restore the declared values, or run "
        "`agentbridge mcp release --target {target} --name <server>` to forget ownership",
    ),
    SettingIssue.MISSING: (
        "mcp.missing",
        "owned MCP entries are missing from {destination}: {names}; run "
        "`agentbridge mcp release --target {target} --name <server>` so the next plan re-creates them",
    ),
    SettingIssue.UNOWNED: (
        "mcp.unowned-conflict",
        "unowned MCP entries already use catalog server names: {names}; run `agentbridge mcp adopt` for exact "
        "matches or remove them",
    ),
    SettingIssue.LEFTOVER: (
        "mcp.removal-blocked",
        "removing owned MCP servers would leave server tables without a transport: {names}; remove the listed "
        "keys or restore the server declaration",
    ),
}


_GEMINI_UNOWNED_HINT = (
    "unowned MCP entries already use catalog server names: {names}; run "
    "`agentbridge mcp adopt --target {target} --name <server>` for exact matches or remove them"
)


def _disabled_gemini_servers(destination: Path, state: Any) -> list[str]:
    """Return owned gemini server names whose table the user disabled in agy (names only)."""

    document = read_settings_document(Product.GEMINI, destination)
    servers = document.get("mcpServers")
    if not isinstance(servers, dict):
        return []
    owned = {entry.path[1] for entry in state.leaves.entries if len(entry.path) > 1}
    disabled: list[str] = []
    for name in sorted(owned):
        table = servers.get(name)
        if isinstance(table, dict) and table.get("disabled") is True:
            disabled.append(name)
    return disabled


def _mcp_checks(config: BridgeConfig, inventory: CatalogInventory) -> list[DoctorCheck]:
    """Report MCP manifest validity and owned-entry health without writing anything.

    Messages name catalog-declared or Bridge-owned servers, files, and key
    names only; they never include entry values or product configuration
    content.
    """

    enabled = tuple(target for target in config.targets if target.enabled)
    if not inventory.mcp and not any(Component.MCP in target.components for target in enabled):
        try:
            if all(read_mcp_state(config, target).is_empty for target in enabled):
                return []
        except BridgeStateError:
            pass
    try:
        servers = discover_mcp_servers(inventory.root)
    except McpError as exc:
        return [DoctorCheck(CheckLevel.ERROR, "mcp.manifests", f"invalid MCP server manifest: {exc}")]
    checks = [DoctorCheck(CheckLevel.OK, "mcp.manifests", f"catalog declares {len(servers)} valid MCP servers")]
    try:
        resolved = resolve_inventory(inventory)
    except GovernanceError:
        # The governance.mode check already reports the blocking findings.
        return checks
    host_platform = current_platform()
    for target in enabled:
        try:
            desired = desired_mcp_servers(target, resolved, servers)
            checks.extend(_target_mcp_checks(config, target, desired, host_platform))
        except (BridgeStateError, McpError, SettingsError) as exc:
            checks.append(
                DoctorCheck(CheckLevel.ERROR, "mcp.state", f"cannot evaluate MCP entries: {exc}", target.name)
            )
    return checks


def _target_mcp_checks(
    config: BridgeConfig,
    target: TargetConfig,
    servers: tuple[McpServer, ...],
    host_platform: Platform,
) -> list[DoctorCheck]:
    issues: dict[SettingIssue, set[str]] = {}
    checks: list[DoctorCheck] = []
    state = read_mcp_state(config, target)
    if target.product in LEAF_MCP_PRODUCTS:
        if not servers and not state.leaves.entries:
            return []
        codex_plan = plan_leaf_mcp(config, target, servers)
        destination = codex_plan.destination
        for change in codex_plan.changes:
            if change.disposition is SettingDisposition.CONFLICT:
                name = change.path[1]
                if change.issue is SettingIssue.LEFTOVER:
                    name = f"{name} ({', '.join(safe_key(key) for key in change.keys)})"
                issues.setdefault(change.issue or SettingIssue.DRIFT, set()).add(name)
        extra_keys = mcp_unowned_keys(codex_plan)
        if extra_keys:
            listed = "; ".join(
                f"{name} ({', '.join(safe_key(key) for key in keys)})" for name, keys in sorted(extra_keys.items())
            )
            checks.append(
                DoctorCheck(
                    CheckLevel.WARNING,
                    "mcp.unowned-keys",
                    (
                        f"owned {'Codex' if target.product is Product.CODEX else 'gemini'} MCP server tables "
                        f"carry keys the Bridge does not manage: {listed}"
                    ),
                    target.name,
                )
            )
        if target.product is Product.GEMINI:
            disabled = _disabled_gemini_servers(codex_plan.destination, state)
            if disabled:
                checks.append(
                    DoctorCheck(
                        CheckLevel.WARNING,
                        "mcp.disabled",
                        f"owned gemini MCP servers are disabled in agy: {', '.join(disabled)}",
                        target.name,
                    )
                )
    elif target.platform is not host_platform:
        if not servers and not state.claude_servers:
            return []
        return [
            DoctorCheck(
                CheckLevel.INFO,
                "mcp.platform-skipped",
                f"Claude Code MCP entries are checked from the configured {target.platform.value} platform",
                target.name,
            )
        ]
    else:
        claude_plan = plan_claude_mcp(config, target, servers)
        if claude_plan is None:
            return []
        destination = claude_plan.config_path
        if claude_plan.error is not None:
            return [
                DoctorCheck(
                    CheckLevel.ERROR,
                    "mcp.claude-config",
                    f"cannot read the Claude user config: {claude_plan.error}",
                    target.name,
                )
            ]
        pending: set[str] = set()
        for claude_change in claude_plan.changes:
            if claude_change.issue is not None:
                issues.setdefault(claude_change.issue, set()).add(claude_change.name)
            elif claude_change.disposition in {
                SettingDisposition.CREATE,
                SettingDisposition.UPDATE,
                SettingDisposition.REMOVE,
            }:
                pending.add(claude_change.name)
        if pending:
            checks.append(
                DoctorCheck(
                    CheckLevel.WARNING,
                    "mcp.pending-registration",
                    (
                        f"Claude Code MCP registration is pending for: {', '.join(sorted(pending))}; "
                        f"run `agentbridge register --target {target.name}`"
                    ),
                    target.name,
                )
            )
    for issue, (code, template) in _MCP_ISSUE_CHECKS.items():
        names = issues.get(issue)
        if names:
            if code == "mcp.unowned-conflict" and target.product is Product.GEMINI:
                template = _GEMINI_UNOWNED_HINT
            message = template.format(names=", ".join(sorted(names)), destination=destination, target=target.name)
            checks.append(DoctorCheck(CheckLevel.ERROR, code, message, target.name))
    if not issues:
        checks.insert(
            0,
            DoctorCheck(
                CheckLevel.OK,
                "mcp.entries",
                f"MCP entries in {destination} have no ownership conflicts",
                target.name,
            ),
        )
    return checks


def _executable_check(target: TargetConfig) -> DoctorCheck:
    """Validate and version-probe the exact product launcher a target selects."""

    command = product_command(target.product)
    explicit = target.executable is not None
    candidate = target.executable
    if candidate is None:
        discovered = shutil.which(command)
        if discovered is None:
            return DoctorCheck(
                CheckLevel.WARNING,
                "target.executable",
                f"{command} executable was not found on this process PATH; version probe skipped",
                target.name,
            )
        candidate = Path(discovered)

    try:
        selected = validate_vendor_executable(target, candidate)
    except SchedulerRegistrationError as exc:
        source = "configured executable" if explicit else "PATH-selected executable"
        return DoctorCheck(
            CheckLevel.ERROR if explicit else CheckLevel.WARNING,
            "target.executable",
            f"{source} is invalid: {exc}; version probe skipped",
            target.name,
        )

    source = "configured" if explicit else "PATH-selected"
    try:
        result = subprocess.run(
            (str(selected), "--version"),
            check=False,
            capture_output=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired, UnicodeError) as exc:
        return DoctorCheck(
            CheckLevel.ERROR if explicit else CheckLevel.WARNING,
            "target.executable",
            f"{command} executable ({source}): {selected}; version probe failed: {exc}",
            target.name,
        )

    try:
        stdout = result.stdout.decode("utf-8", errors="strict")
        stderr = result.stderr.decode("utf-8", errors="strict")
    except (AttributeError, UnicodeDecodeError) as exc:
        return DoctorCheck(
            CheckLevel.ERROR if explicit else CheckLevel.WARNING,
            "target.executable",
            f"{command} executable ({source}): {selected}; version probe returned non-UTF-8 output: {exc}",
            target.name,
        )

    raw_version = stdout.strip() or stderr.strip()
    version = "".join(character for character in " ".join(raw_version.split()) if character.isprintable())
    if len(version) > 512:
        version = f"{version[:511]}…"
    if result.returncode != 0 or not version:
        detail = f"exit {result.returncode}" if result.returncode else "no version output"
        return DoctorCheck(
            CheckLevel.ERROR if explicit else CheckLevel.WARNING,
            "target.executable",
            f"{command} executable ({source}): {selected}; version probe failed ({detail})",
            target.name,
        )
    return DoctorCheck(
        CheckLevel.OK,
        "target.executable",
        f"{command} executable ({source}): {selected}; version: {version}",
        target.name,
    )


def _marketplace_preflight_relevant(
    target: TargetConfig,
    inventory: CatalogInventory,
    commands: tuple[CommandHint, ...],
) -> bool:
    """Return whether this target can need bridge marketplace reconciliation."""

    if target.product is Product.GEMINI:
        return False
    return bool(
        commands
        or (Component.PLUGINS in target.components and inventory.plugins)
        or (Component.HOOKS in target.components and inventory.hooks)
    )


def _marketplace_preflight_check(
    config: BridgeConfig,
    target: TargetConfig,
    commands: tuple[CommandHint, ...],
) -> DoctorCheck:
    """Verify marketplace schema and ownership without mutating product state."""

    command = product_command(target.product)
    executables = {item.argv[0] for item in commands}
    if len(executables) > 1:
        return DoctorCheck(
            CheckLevel.ERROR,
            "plugins.marketplace-preflight",
            "registration plan does not use one product executable",
            target.name,
        )
    if executables:
        executable = next(iter(executables))
    elif target.executable is not None:
        try:
            executable = str(validate_vendor_executable(target, target.executable))
        except SchedulerRegistrationError as exc:
            return DoctorCheck(
                CheckLevel.ERROR,
                "plugins.marketplace-preflight",
                f"configured executable is invalid; marketplace ownership preflight failed: {exc}",
                target.name,
            )
    else:
        discovered = shutil.which(command)
        if discovered is None:
            return DoctorCheck(
                CheckLevel.ERROR,
                "plugins.marketplace-preflight",
                f"{command} executable was not found; marketplace ownership preflight failed",
                target.name,
            )
        try:
            executable = str(validate_vendor_executable(target, Path(discovered)))
        except SchedulerRegistrationError as exc:
            return DoctorCheck(
                CheckLevel.ERROR,
                "plugins.marketplace-preflight",
                f"PATH-selected executable is invalid; marketplace ownership preflight failed: {exc}",
                target.name,
            )

    environment = os.environ.copy()
    scope_product_home_environment(environment, target)
    if commands:
        first = commands[0]
        for key in first.environment_unsets:
            environment.pop(key, None)
        environment.update(dict(first.environment))

    try:
        actual_source = probe_marketplace_source(target, executable, environment)
    except MarketplaceRegistryError as exc:
        return DoctorCheck(
            CheckLevel.ERROR,
            "plugins.marketplace-preflight",
            f"marketplace ownership preflight failed: {exc}",
            target.name,
        )
    if actual_source is None:
        return DoctorCheck(
            CheckLevel.OK,
            "plugins.marketplace-preflight",
            "bridge marketplace is absent and can be registered",
            target.name,
        )

    registration = read_registration_state(config, target)
    allowed_sources = {registration_marketplace_source(config, target)}
    if registration.marketplace_source is not None:
        allowed_sources.add(registration.marketplace_source)
    if actual_source not in allowed_sources:
        return DoctorCheck(
            CheckLevel.ERROR,
            "plugins.marketplace-preflight",
            "bridge marketplace is registered from an unowned source",
            target.name,
        )
    return DoctorCheck(
        CheckLevel.OK,
        "plugins.marketplace-preflight",
        "bridge marketplace schema and ownership are valid",
        target.name,
    )


def _home_check(target: str, path: Path) -> DoctorCheck:
    if not path.is_dir():
        return DoctorCheck(CheckLevel.ERROR, "target.home", f"user home is not a directory: {path}", target)
    if not os.access(path, os.R_OK):
        return DoctorCheck(CheckLevel.ERROR, "target.home", f"user home is not readable: {path}", target)
    if not os.access(path, os.W_OK):
        return DoctorCheck(CheckLevel.WARNING, "target.home", f"user home is not writable: {path}", target)
    return DoctorCheck(CheckLevel.OK, "target.home", f"user home is readable and writable: {path}", target)


def _config_home_check(target: str, path: Path) -> DoctorCheck:
    if path.exists() or path.is_symlink():
        if not path.is_dir():
            return DoctorCheck(
                CheckLevel.ERROR,
                "target.config-home",
                f"config home is not a directory: {path}",
                target,
            )
        if not os.access(path, os.R_OK):
            return DoctorCheck(
                CheckLevel.ERROR,
                "target.config-home",
                f"config home is not readable: {path}",
                target,
            )
        if not os.access(path, os.W_OK):
            return DoctorCheck(
                CheckLevel.WARNING,
                "target.config-home",
                f"config home is not writable: {path}",
                target,
            )
        return DoctorCheck(
            CheckLevel.OK,
            "target.config-home",
            f"config home is readable and writable: {path}",
            target,
        )

    parent = path.parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    if not parent.is_dir():
        return DoctorCheck(
            CheckLevel.ERROR,
            "target.config-home",
            f"config home has no existing directory ancestor: {path}",
            target,
        )
    if not os.access(parent, os.W_OK | os.X_OK):
        return DoctorCheck(
            CheckLevel.WARNING,
            "target.config-home",
            f"config home does not exist and its nearest existing parent is not writable: {parent}",
            target,
        )
    return DoctorCheck(
        CheckLevel.OK,
        "target.config-home",
        f"config home does not exist but can be created below writable parent: {parent}",
        target,
    )


def _governance_check(inventory: CatalogInventory) -> DoctorCheck:
    """Report the governance mode and whether the ledger currently gates runtime."""

    try:
        report = run_governance(inventory)
    except GovernanceError as exc:
        return DoctorCheck(CheckLevel.ERROR, "governance.mode", str(exc))
    errors = sum(finding.severity is GovernanceSeverity.ERROR for finding in report.findings)
    warnings = sum(finding.severity is GovernanceSeverity.WARNING for finding in report.findings)
    if report.mode is GovernanceMode.REQUIRED and errors:
        return DoctorCheck(
            CheckLevel.ERROR,
            "governance.mode",
            (
                f"governance mode is 'required' with {errors} errors; plan/apply are blocked until "
                "`agentbridge registry check` passes"
            ),
        )
    gating = "gates skill deployment" if report.mode is GovernanceMode.REQUIRED else "does not gate runtime selection"
    return DoctorCheck(
        CheckLevel.WARNING if errors else CheckLevel.OK,
        "governance.mode",
        f"governance mode {report.mode.value!r} ({gating}); {errors} errors, {warnings} warnings",
    )


def _skill_provenance_check(target: TargetConfig, inventory: CatalogInventory) -> DoctorCheck | None:
    """Report whether the deployed skill root advertises its bridge provenance.

    Mirrors ``write_skill_root_marker``'s own conditions exactly: with an empty
    skill catalog the marker is intentionally absent, so its absence must never
    warn (apply could not resolve such a warning).
    """

    root = skill_root_for_target(target)
    if root is None:
        return None
    has_skills = bool(inventory.skills)
    if not root.is_dir():
        if not has_skills:
            return None
        return DoctorCheck(
            CheckLevel.INFO,
            "skills.provenance",
            f"skill root does not exist yet; apply writes the provenance marker: {root}",
            target.name,
        )
    try:
        payload = read_skill_root_marker(target)
    except BridgeStateError as exc:
        return DoctorCheck(
            CheckLevel.WARNING,
            "skills.provenance",
            f"provenance marker is invalid; rewrite it with apply: {exc}",
            target.name,
        )
    if payload is None:
        if not has_skills:
            return None
        return DoctorCheck(
            CheckLevel.WARNING,
            "skills.provenance",
            (
                f"skill root has no provenance marker, so observers cannot tell it is a managed "
                f"projection; run apply to write it: {root}"
            ),
            target.name,
        )
    if not has_skills:
        return DoctorCheck(
            CheckLevel.WARNING,
            "skills.provenance",
            f"provenance marker is stale (catalog has no skills); apply removes it: {root / ROOT_MARKER_FILENAME}",
            target.name,
        )
    if payload["target"] != target.name:
        return DoctorCheck(
            CheckLevel.WARNING,
            "skills.provenance",
            (
                f"provenance marker names target {payload['target']!r}, expected {target.name!r}; "
                "run apply to refresh it"
            ),
            target.name,
        )
    return DoctorCheck(
        CheckLevel.OK,
        "skills.provenance",
        f"skill root advertises bridge provenance: {root / ROOT_MARKER_FILENAME}",
        target.name,
    )


def _skill_discovery_root_redirect_check(target: TargetConfig) -> DoctorCheck | None:
    """Report a discovery root redirected by an existing symlink or junction.

    Only the declared root and its parent chain are inspected. Standalone Skill
    symlinks below the root are expected bridge/user content and must not trigger
    this diagnostic.
    """

    root = skill_root_for_target(target)
    if root is None:
        return None
    absolute_root = Path(os.path.abspath(root))
    redirected_components: list[Path] = []
    for candidate in reversed((absolute_root, *absolute_root.parents)):
        try:
            is_symlink = candidate.is_symlink()
            is_reparse_point = is_directory_reparse_point(candidate)
        except OSError:
            continue
        if is_symlink or is_reparse_point:
            redirected_components.append(candidate)

    if not redirected_components:
        return None

    try:
        physical_root = absolute_root.resolve(strict=False)
        destination = f"effective physical location {physical_root}"
    except (OSError, RuntimeError) as error:
        destination = f"an effective location that could not be resolved ({error})"
    redirects = ", ".join(str(path) for path in redirected_components)
    return DoctorCheck(
        CheckLevel.WARNING,
        "skills.discovery-root-redirected",
        (
            f"Skill discovery root {absolute_root} is redirected through {redirects} to {destination}; "
            "configuration validation and planning use physical path identity, so confirm this redirection "
            "is intentional"
        ),
        target.name,
    )


def _hook_feature_checks(target: str, product: Product, config_home: Path) -> tuple[DoctorCheck, ...]:
    if product is Product.GEMINI:
        return (_gemini_plugin_enablement_check(target, config_home),)
    if product is Product.CODEX:
        config_path = config_home / "config.toml"
        try:
            payload = tomllib.loads(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
        except (OSError, tomllib.TOMLDecodeError):
            return (
                DoctorCheck(
                    CheckLevel.WARNING,
                    "hooks.config-unreadable",
                    f"could not parse Codex config: {config_path}",
                    target,
                ),
            )
        enabled = _nested(payload, "features", "hooks")
        if enabled is False:
            return (
                DoctorCheck(
                    CheckLevel.WARNING,
                    "hooks.disabled",
                    "Codex hooks feature is explicitly disabled",
                    target,
                ),
            )
        return (DoctorCheck(CheckLevel.OK, "hooks.enabled", "Codex hooks are not disabled", target),)

    settings_path = config_home / "settings.json"
    if not settings_path.is_file():
        return (DoctorCheck(CheckLevel.OK, "hooks.enabled", "Claude hooks are not disabled", target),)
    try:
        payload = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return (
            DoctorCheck(
                CheckLevel.WARNING,
                "hooks.config-unreadable",
                f"could not parse Claude settings: {settings_path}",
                target,
            ),
        )
    if isinstance(payload, dict) and payload.get("disableAllHooks") is True:
        return (
            DoctorCheck(
                CheckLevel.WARNING,
                "hooks.disabled",
                "Claude Code disableAllHooks is true",
                target,
            ),
        )
    return (DoctorCheck(CheckLevel.OK, "hooks.enabled", "Claude hooks are not disabled", target),)


_GEMINI_HOOKS_JSON_MAX_BYTES = 1024 * 1024
_GEMINI_CONFIG_JSON_MAX_BYTES = 1024 * 1024
_GEMINI_AGENTS_MD_SCAN_BYTES = 64 * 1024


class _ProbeStatus(StrEnum):
    OK = "ok"
    ABSENT = "absent"
    NOT_REGULAR = "not-regular"
    TOO_LARGE = "too-large"
    ERROR = "error"


def _read_regular_capped(path: Path, cap: int, *, nofollow: bool) -> tuple[_ProbeStatus, bytes]:
    """Read at most ``cap`` bytes of a regular file without blocking on special files.

    The descriptor is opened non-blocking (and without following a final symlink
    when ``nofollow``), then checked with fstat so the type and size are those of
    the file actually read.
    """

    flags = (
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | (getattr(os, "O_NOFOLLOW", 0) if nofollow else 0)
    )
    if not nofollow:
        # Follow the link but never open a device or FIFO it points at; fstat below re-checks the opened file.
        try:
            followed = os.stat(path)
        except FileNotFoundError:
            return _ProbeStatus.ABSENT, b""
        except OSError:
            return _ProbeStatus.ERROR, b""
        if not stat.S_ISREG(followed.st_mode):
            return _ProbeStatus.NOT_REGULAR, b""
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        return _ProbeStatus.ABSENT, b""
    except OSError as exc:
        if nofollow and exc.errno == errno.ELOOP:
            return _ProbeStatus.NOT_REGULAR, b""
        return _ProbeStatus.ERROR, b""
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            return _ProbeStatus.NOT_REGULAR, b""
        if nofollow and info.st_size > cap:
            return _ProbeStatus.TOO_LARGE, b""
        with os.fdopen(descriptor, "rb", closefd=False) as handle:
            return _ProbeStatus.OK, handle.read(cap + 1 if nofollow else cap)
    except OSError:
        return _ProbeStatus.ERROR, b""
    finally:
        os.close(descriptor)


def _gemini_host_checks(target: TargetConfig) -> list[DoctorCheck]:
    """Read-only agy checks: AGENTS.md next to the owned GEMINI.md, a non-empty ~/.gemini/skills,
    and Orca's hooks.json group presence.

    AGENTS.md follows symlinks (agy does) but only regular files are read; hooks.json is opened
    without following symlinks and checked on the descriptor; only key presence is reported.
    """

    checks: list[DoctorCheck] = []
    agents = target.config_home / "AGENTS.md"
    status, head = _read_regular_capped(agents, _GEMINI_AGENTS_MD_SCAN_BYTES, nofollow=False)
    agents_message: str | None = None
    if status is _ProbeStatus.ERROR:
        agents_message = f"{agents} could not be inspected; agy may load it as always-on policy"
    elif status is _ProbeStatus.OK:
        if head.strip():
            agents_message = (
                f"{agents} is non-empty; agy loads it as always-on policy next to the Bridge-owned GEMINI.md"
            )
        elif len(head) >= _GEMINI_AGENTS_MD_SCAN_BYTES:
            agents_message = f"{agents} is larger than 64 KiB of whitespace; agy may load it as always-on policy"
    if agents_message is not None:
        checks.append(DoctorCheck(CheckLevel.WARNING, "gemini.agents-md", agents_message, target.name))
    skills_dir = _gemini_skills_dir_check(target)
    if skills_dir is not None:
        checks.append(skills_dir)

    suffix = "; the Bridge never edits hooks.json"
    hooks = target.config_home / "hooks.json"
    message = f"hooks.json has no orca-status group{suffix}"
    try:
        lstat_mode: int | None = os.lstat(hooks).st_mode
    except FileNotFoundError:
        lstat_mode = None
    except OSError:
        lstat_mode = None
        message = f"hooks.json could not be inspected{suffix}"
    if lstat_mode is not None:
        if not stat.S_ISREG(lstat_mode):
            message = f"hooks.json is not a regular file{suffix}"
        else:
            status, raw = _read_regular_capped(hooks, _GEMINI_HOOKS_JSON_MAX_BYTES, nofollow=True)
            if status is _ProbeStatus.NOT_REGULAR:
                message = f"hooks.json is not a regular file{suffix}"
            elif status is _ProbeStatus.TOO_LARGE or len(raw) > _GEMINI_HOOKS_JSON_MAX_BYTES:
                message = f"hooks.json is too large to inspect{suffix}"
            elif status is _ProbeStatus.ERROR:
                message = f"hooks.json could not be inspected{suffix}"
            elif status is _ProbeStatus.OK:
                try:
                    payload = json.loads(raw)
                except (ValueError, RecursionError, MemoryError):
                    payload = None
                if not isinstance(payload, dict):
                    message = f"hooks.json could not be parsed{suffix}"
                elif "orca-status" in payload:
                    message = f"orca-status group is present{suffix}"
    checks.append(DoctorCheck(CheckLevel.INFO, "hooks.orca-status", message, target.name))
    return checks


def _gemini_plugin_enablement_check(target: str, config_home: Path) -> DoctorCheck:
    """Report agy's own enablement switch for the Bridge hook plugin (config.json, never edited).

    agy seeds ``plugins.<name>.enabled = true`` the first time it discovers a plugin directory.
    """

    config_path = config_home / "config.json"
    unknown = f"agy loads plugins from {config_home / 'plugins'} without registration; "
    try:
        linked = not stat.S_ISREG(os.lstat(config_path).st_mode)
    except OSError:
        linked = False
    # O_NOFOLLOW does not exist on Windows; the lstat check keeps a linked config.json unread there too.
    status, raw = (
        (_ProbeStatus.NOT_REGULAR, b"")
        if linked
        else _read_regular_capped(config_path, _GEMINI_CONFIG_JSON_MAX_BYTES, nofollow=True)
    )
    if status is _ProbeStatus.ABSENT:
        return DoctorCheck(
            CheckLevel.INFO,
            "hooks.enabled",
            unknown + f"{config_path} is absent; agy enables a new plugin on first discovery",
            target,
        )
    if status is not _ProbeStatus.OK or len(raw) > _GEMINI_CONFIG_JSON_MAX_BYTES:
        return DoctorCheck(
            CheckLevel.INFO,
            "hooks.enabled",
            unknown + f"{config_path} could not be inspected; plugin enablement is not verified",
            target,
        )
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError, MemoryError):
        payload = None
    if not isinstance(payload, dict):
        return DoctorCheck(
            CheckLevel.INFO,
            "hooks.enabled",
            unknown + f"{config_path} could not be parsed; plugin enablement is not verified",
            target,
        )
    enabled = _nested(payload, "plugins", GEMINI_HOOK_PLUGIN_NAME, "enabled")
    if enabled is False:
        return DoctorCheck(
            CheckLevel.WARNING,
            "hooks.disabled",
            (
                f"agy has the {GEMINI_HOOK_PLUGIN_NAME} plugin disabled in {config_path}; Bridge hooks do not run. "
                "Re-enable it in agy; the Bridge never edits config.json"
            ),
            target,
        )
    if enabled is True:
        return DoctorCheck(
            CheckLevel.OK, "hooks.enabled", f"agy has the {GEMINI_HOOK_PLUGIN_NAME} plugin enabled", target
        )
    return DoctorCheck(
        CheckLevel.INFO,
        "hooks.enabled",
        unknown + f"{config_path} has no enablement entry yet; agy enables a new plugin on first discovery",
        target,
    )


def _gemini_skills_dir_check(target: TargetConfig) -> DoctorCheck | None:
    """Warn when ~/.gemini/skills has entries: agy reads it next to ~/.agents/skills (never owned)."""

    root = target.user_home / ".gemini" / "skills"
    try:
        mode = os.lstat(root).st_mode
    except FileNotFoundError:
        return None
    except OSError:
        return DoctorCheck(
            CheckLevel.WARNING,
            "gemini.skills-dir",
            f"{root} could not be inspected; agy loads skills from it next to .agents/skills",
            target.name,
        )
    if not stat.S_ISDIR(mode) and not stat.S_ISLNK(mode):
        return None
    try:
        with os.scandir(root) as entries:
            has_entry = any(True for _ in entries)
    except NotADirectoryError:
        return None
    except OSError:
        return DoctorCheck(
            CheckLevel.WARNING,
            "gemini.skills-dir",
            f"{root} could not be inspected; agy loads skills from it next to .agents/skills",
            target.name,
        )
    if not has_entry:
        return None
    return DoctorCheck(
        CheckLevel.WARNING,
        "gemini.skills-dir",
        (
            f"{root} is not empty; agy loads skills from it as well as from .agents/skills, so a skill in both "
            "loads twice. The Bridge does not own this folder; move or remove its skills by hand"
        ),
        target.name,
    )


def _gemini_skill_projection_checks(config: BridgeConfig, inventory: CatalogInventory) -> list[DoctorCheck]:
    """Warn when skills gated to a gemini target are not projected into <user_home>/.agents/skills
    by an enabled same-platform Codex target that selects skills (ADR-0010 decision: skills)."""

    gemini_targets = [t for t in config.targets if t.enabled and t.product is Product.GEMINI]
    if not gemini_targets:
        return []
    try:
        resolved = resolve_inventory(inventory)
    except GovernanceError:
        return []
    checks: list[DoctorCheck] = []
    for gemini in gemini_targets:
        wanted = {artifact.name for artifact in resolved.skills_for_target(gemini)}
        if not wanted:
            continue
        windows = gemini.platform is Platform.WINDOWS
        root = gemini.user_home / ".agents" / "skills"
        projected: set[str] = set()
        for codex in config.targets:
            codex_root = skill_root_for_target(codex)
            if (
                codex_root is not None
                and codex.enabled
                and codex.product is Product.CODEX
                and Component.SKILLS in codex.components
                and codex.platform is gemini.platform
                and path_comparison_key(codex_root, windows=windows) == path_comparison_key(root, windows=windows)
            ):
                projected.update(artifact.name for artifact in resolved.skills_for_target(codex))
        missing = sorted(wanted - projected)
        if missing:
            checks.append(
                DoctorCheck(
                    CheckLevel.WARNING,
                    "skills.gemini-projection",
                    (
                        f"skills targeted at gemini are not projected into {root} by a Codex target on this host: "
                        f"{', '.join(missing)}"
                    ),
                    gemini.name,
                )
            )
        else:
            checks.append(
                DoctorCheck(
                    CheckLevel.OK,
                    "skills.gemini-projection",
                    f"skills targeted at gemini are projected into {root}",
                    gemini.name,
                )
            )
    return checks


def _nested(payload: dict[str, Any], *keys: str) -> Any:
    current: Any = payload
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current
