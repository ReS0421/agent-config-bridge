"""Dependency-free schema for Antigravity (agy) ``hooks.json`` documents.

This module must not import other Bridge modules: ``catalog`` and ``renderer``
both depend on it. Error messages name the path, group, event, and handler
index but never echo command text.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import cast

GEMINI_HOOK_PLUGIN_NAME = "agent-config-bridge-hooks"
GEMINI_HOOK_SOURCE_ID = "hooks/gemini-plugin"
GEMINI_HOOK_EVENTS = frozenset({"SessionStart", "PreToolUse", "PostToolUse", "PreInvocation", "PostInvocation", "Stop"})
_HANDLER_KEYS = frozenset({"type", "command", "timeout"})


class GeminiHookError(ValueError):
    """Raised when an agy hook document violates the supported schema."""


def validate_gemini_hook_document(
    payload: object, path: Path, *, artifact_name: str
) -> dict[str, dict[str, list[dict[str, object]]]]:
    """Validate one agy hooks.json: exactly one group named ``artifact_name``.

    Only documented events and ``command`` handlers are accepted.
    """

    if not isinstance(payload, dict) or len(payload) != 1:
        raise GeminiHookError(f"gemini hook document must contain exactly one group: {path}")
    ((group_name, group),) = payload.items()
    if group_name != artifact_name:
        raise GeminiHookError(f"gemini hook group name must equal the hook artifact name {artifact_name!r}: {path}")
    if not isinstance(group, dict) or not group:
        raise GeminiHookError(f"gemini hook group {group_name!r} must be a non-empty object: {path}")
    for event, handlers in group.items():
        if event not in GEMINI_HOOK_EVENTS:
            raise GeminiHookError(f"unsupported agy hook event {event!r} in group {group_name!r}: {path}")
        if not isinstance(handlers, list) or not handlers:
            raise GeminiHookError(f"agy hook event {event!r} must map to a non-empty array: {path}")
        for index, handler in enumerate(handlers):
            _validate_handler(handler, event, index, path)
    return cast("dict[str, dict[str, list[dict[str, object]]]]", payload)


def _validate_handler(handler: object, event: str, index: int, path: Path) -> None:
    where = f"agy hook event {event!r} handler {index}"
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
    if any(ord(char) < 0x20 or ord(char) == 0x7F or char in "\u2028\u2029" for char in command):
        raise GeminiHookError(f"{where} command contains a control character: {path}")
    if "PLUGIN_ROOT" in command:
        raise GeminiHookError(
            f"{where} command references a plugin-root variable; agy sets no plugin-root variable: {path}"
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
