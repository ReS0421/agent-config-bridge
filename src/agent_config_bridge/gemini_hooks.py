"""Dependency-free schema for Antigravity (agy) ``hooks.json`` documents.

This module must not import other Bridge modules: ``catalog`` and ``renderer``
both depend on it. Error messages name the path, group, event, and handler
index but never echo command text.

The catalog source document is agy's schema plus one Bridge-only handler key,
``commandWindows``. agy runs hook commands with ``/bin/sh`` on Linux and with
``cmd.exe`` on Windows, and the two shells share no variable syntax, so the
renderer emits ``command`` for Linux targets and ``commandWindows`` (as
``command``) for Windows targets. Tool events (``PreToolUse``, ``PostToolUse``)
take matcher groups; agy silently ignores bare handlers there.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import cast

GEMINI_HOOK_PLUGIN_NAME = "agent-config-bridge-hooks"
GEMINI_HOOK_SOURCE_ID = "hooks/gemini-plugin"
GEMINI_LIFECYCLE_EVENTS = frozenset({"SessionStart", "PreInvocation", "PostInvocation", "Stop"})
GEMINI_TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse"})
GEMINI_HOOK_EVENTS = GEMINI_LIFECYCLE_EVENTS | GEMINI_TOOL_EVENTS
_HANDLER_KEYS = frozenset({"type", "command", "commandWindows", "timeout"})
_MATCHER_GROUP_KEYS = frozenset({"matcher", "hooks"})

# agy sets PLUGIN_ROOT and PLUGIN_DATA for plugin hooks; other products' plugin-root variables are never set.
_FOREIGN_PLUGIN_ROOT = re.compile(r"[A-Za-z0-9_]PLUGIN_ROOT")
# cmd.exe variable names are case-insensitive, so commandWindows is checked without case.
_FOREIGN_PLUGIN_ROOT_ANY_CASE = re.compile(r"[A-Za-z0-9_]PLUGIN_ROOT", re.IGNORECASE)
# cmd.exe leaves $NAME literal and /bin/sh leaves %NAME% literal, so a cross-shell reference never expands.
_POSIX_REFERENCE = re.compile(r"\$\{?(?:PLUGIN_ROOT|PLUGIN_DATA)\b")
_CMD_REFERENCE = re.compile(r"%(?:PLUGIN_ROOT|PLUGIN_DATA)%", re.IGNORECASE)

GeminiHookGroup = dict[str, list[dict[str, object]]]


class GeminiHookError(ValueError):
    """Raised when an agy hook document violates the supported schema."""


def validate_gemini_hook_document(payload: object, path: Path, *, artifact_name: str) -> dict[str, GeminiHookGroup]:
    """Validate one catalog agy hooks.json: exactly one group named ``artifact_name``.

    Only documented events and ``command`` handlers are accepted. Lifecycle events take
    handlers; tool events take ``{"matcher", "hooks"}`` groups.
    """

    if not isinstance(payload, dict) or len(payload) != 1:
        raise GeminiHookError(f"gemini hook document must contain exactly one group: {path}")
    ((group_name, group),) = payload.items()
    if group_name != artifact_name:
        raise GeminiHookError(f"gemini hook group name must equal the hook artifact name {artifact_name!r}: {path}")
    if not isinstance(group, dict) or not group:
        raise GeminiHookError(f"gemini hook group {group_name!r} must be a non-empty object: {path}")
    for event, entries in group.items():
        if event not in GEMINI_HOOK_EVENTS:
            raise GeminiHookError(f"unsupported agy hook event {event!r} in group {group_name!r}: {path}")
        if not isinstance(entries, list) or not entries:
            raise GeminiHookError(f"agy hook event {event!r} must map to a non-empty array: {path}")
        for index, entry in enumerate(entries):
            if event in GEMINI_TOOL_EVENTS:
                _validate_matcher_group(entry, event, index, path)
            else:
                _validate_handler(entry, f"agy hook event {event!r} handler {index}", path)
    return cast("dict[str, GeminiHookGroup]", payload)


def render_gemini_hook_group(group: GeminiHookGroup, *, windows: bool, path: Path) -> GeminiHookGroup:
    """Return a validated group in agy's on-disk schema for one host OS.

    Windows handlers must declare ``commandWindows``; it becomes ``command``. ``commandWindows``
    is never written to the rendered document.
    """

    rendered: GeminiHookGroup = {}
    for event, entries in group.items():
        out: list[dict[str, object]] = []
        for index, entry in enumerate(entries):
            if event in GEMINI_TOOL_EVENTS:
                handlers = cast("list[dict[str, object]]", entry["hooks"])
                where = f"agy hook event {event!r} group {index}"
                rendered_handlers = [
                    _render_handler(handler, f"{where} handler {inner}", windows, path)
                    for inner, handler in enumerate(handlers)
                ]
                out.append({"matcher": entry["matcher"], "hooks": rendered_handlers})
            else:
                out.append(_render_handler(entry, f"agy hook event {event!r} handler {index}", windows, path))
        rendered[event] = out
    return rendered


def iter_gemini_handlers(group: GeminiHookGroup) -> list[tuple[str, dict[str, object]]]:
    """Return ``(event, handler)`` pairs of a rendered or source group in document order."""

    pairs: list[tuple[str, dict[str, object]]] = []
    for event, entries in group.items():
        for entry in entries:
            if event in GEMINI_TOOL_EVENTS:
                pairs.extend((event, handler) for handler in cast("list[dict[str, object]]", entry["hooks"]))
            else:
                pairs.append((event, entry))
    return pairs


def _render_handler(handler: dict[str, object], where: str, windows: bool, path: Path) -> dict[str, object]:
    if windows:
        if "commandWindows" not in handler:
            raise GeminiHookError(f"{where} has no commandWindows for a windows gemini target: {path}")
        command = handler["commandWindows"]
    else:
        command = handler["command"]
    rendered: dict[str, object] = {"type": handler["type"], "command": command}
    if "timeout" in handler:
        rendered["timeout"] = handler["timeout"]
    return rendered


def _validate_matcher_group(entry: object, event: str, index: int, path: Path) -> None:
    where = f"agy hook event {event!r} group {index}"
    if not isinstance(entry, dict):
        raise GeminiHookError(f"{where} must be a matcher group object: {path}")
    if "type" in entry or "command" in entry:
        raise GeminiHookError(
            f"{where} must be a matcher group with matcher and hooks; agy ignores bare tool-event handlers: {path}"
        )
    extra = sorted(str(key) for key in set(entry) - _MATCHER_GROUP_KEYS)
    if extra:
        raise GeminiHookError(f"{where} has unsupported matcher group keys: {', '.join(extra)}: {path}")
    matcher = entry.get("matcher")
    if not isinstance(matcher, str) or not matcher:
        raise GeminiHookError(f"{where} matcher must be a non-empty string: {path}")
    handlers = entry.get("hooks")
    if not isinstance(handlers, list) or not handlers:
        raise GeminiHookError(f"{where} hooks must be a non-empty array: {path}")
    for inner, handler in enumerate(handlers):
        _validate_handler(handler, f"{where} handler {inner}", path)


def _validate_handler(handler: object, where: str, path: Path) -> None:
    if not isinstance(handler, dict):
        raise GeminiHookError(f"{where} must be an object: {path}")
    extra = sorted(str(key) for key in set(handler) - _HANDLER_KEYS)
    if extra:
        raise GeminiHookError(f"{where} has unsupported handler keys: {', '.join(extra)}: {path}")
    if handler.get("type") != "command":
        raise GeminiHookError(f"{where} type must be 'command': {path}")
    command = handler.get("command")
    if not isinstance(command, str) or not command:
        raise GeminiHookError(f"{where} must contain a non-empty command string: {path}")
    _validate_command_text(command, where, "command", path)
    if _CMD_REFERENCE.search(command):
        raise GeminiHookError(
            f"{where} command uses a cmd.exe %VARIABLE% reference; /bin/sh runs command on Linux: {path}"
        )
    if "commandWindows" in handler:
        command_windows = handler["commandWindows"]
        if not isinstance(command_windows, str) or not command_windows:
            raise GeminiHookError(f"{where} commandWindows must be a non-empty string: {path}")
        _validate_command_text(command_windows, where, "commandWindows", path, ignore_case=True)
        if _POSIX_REFERENCE.search(command_windows):
            raise GeminiHookError(
                f"{where} commandWindows uses a $VARIABLE reference; cmd.exe runs it on Windows, "
                f"use %PLUGIN_ROOT%: {path}"
            )
    if "timeout" in handler:
        timeout = handler["timeout"]
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or timeout <= 0
            or not math.isfinite(timeout)
        ):
            raise GeminiHookError(f"{where} timeout must be a positive number: {path}")


def _validate_command_text(command: str, where: str, field: str, path: Path, *, ignore_case: bool = False) -> None:
    if any(ord(char) < 0x20 or ord(char) == 0x7F or char in "\u2028\u2029" for char in command):
        raise GeminiHookError(f"{where} {field} contains a control character: {path}")
    if (_FOREIGN_PLUGIN_ROOT_ANY_CASE if ignore_case else _FOREIGN_PLUGIN_ROOT).search(command):
        raise GeminiHookError(
            f"{where} {field} references another product's plugin-root variable; agy sets PLUGIN_ROOT: {path}"
        )
