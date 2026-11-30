"""Anthropic server-side context management for Claude on the native Anthropic route.

The Messages API twin of ``agent/native_compaction.py`` (OpenAI Responses). Two server-side edits
ride ``context_management.edits`` (beta ``context-management-2025-06-27``):

1. ``clear_tool_uses_20250919`` — the first line: once input crosses ``clear`` trigger, old tool
   results are replaced by a placeholder; the most recent ``KEEP_TOOL_USES`` and every result of
   ``_PRESERVED_TOOLS`` (memory, loaded skill instructions, the todo plan) stay verbatim.
2. ``compact_20260112`` (beta ``compact-2026-01-12``) — the second line: past the compaction
   trigger the server summarizes older context into a ``compaction`` block at the head of the
   response. The block rides the assistant row (``agent/anthropic_server_blocks.py``: in memory and
   durable in state.db) and is replayed on later requests; turns before it are pruned from the
   REQUEST only (the API drops them anyway).

Both are applied by the server after the cached prefix is matched, so local history is never
rewritten and the system prompt stays byte-stable. The local compressor stays armed as the
fallback: the native compaction trigger is clamped below the local trigger (same clamp as
``native_compaction.resolve_compact_threshold``), and the provider's usage readings — which are
post-edit — keep the local trigger from firing while the server is managing context.

Config: ``compression.native_anthropic: auto|off`` (``compression.enabled: false`` and
``compression.checkpoint_required`` disable it, as for Responses compaction). A structured 400
naming ``context_management`` disables it for the session and the request is retried.

Cache trade-off: each newly cleared tool result moves the cache boundary to its position, so the
last ``KEEP_TOOL_USES`` results are re-written per request once clearing is active. Clearing starts
at half the compaction trigger, where the cleared volume dwarfs that churn.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

CONTEXT_MANAGEMENT_BETA = "context-management-2025-06-27"
COMPACTION_BETA = "compact-2026-01-12"
CLEAR_TOOL_USES_EDIT = "clear_tool_uses_20250919"
COMPACT_EDIT = "compact_20260112"

KEEP_TOOL_USES = 3
# The API rejects a compaction trigger below this.
COMPACT_MIN_TRIGGER = 50_000
_CLEAR_MIN_TRIGGER = 30_000
_CLEAR_AT_LEAST_MIN = 10_000
# Instruction-bearing results a model must keep reading in full (root rubric: no lazy reading of
# skills/playbooks), plus durable memory and the live plan.
_PRESERVED_TOOLS = ("memory", "skill_view", "todo")

MODE_AUTO = "auto"
MODE_OFF = "off"

_CLAUDE_VERSION = re.compile(r"^claude-(opus|sonnet|haiku|fable|mythos)-(\d+)(?:-(\d{1,2})(?!\d))?")


def native_anthropic_mode(agent: Any) -> str:
    """``compression.native_anthropic`` (``auto`` default / ``off``), read once per agent."""
    cached = getattr(agent, "_anthropic_native_context_mode", None)
    if cached in (MODE_AUTO, MODE_OFF):
        return cached
    mode = MODE_AUTO
    try:
        from scout_backend.config import load_config_readonly
        from utils import is_truthy_value
        section = (load_config_readonly() or {}).get("compression") or {}
        raw = section.get("native_anthropic", MODE_AUTO) if isinstance(section, dict) else MODE_AUTO
        text = str(raw).strip().lower()
        if text not in (MODE_AUTO, MODE_OFF):
            text = MODE_AUTO if is_truthy_value(raw, default=True) else MODE_OFF
        mode = text
    except Exception:
        logger.debug("compression.native_anthropic unreadable; using auto", exc_info=True)
    agent._anthropic_native_context_mode = mode
    return mode


def _claude_version(model: Optional[str]) -> Optional[Tuple[str, int, int]]:
    bare = str(model or "").strip().lower().rsplit("/", 1)[-1].replace(".", "-")
    match = _CLAUDE_VERSION.match(bare)
    if not match:
        return None
    family, major, minor = match.group(1), int(match.group(2)), int(match.group(3) or 0)
    return family, major, minor


def supports_context_editing(model: Optional[str]) -> bool:
    """Claude 4.5+ and every Fable / Mythos model."""
    version = _claude_version(model)
    return version is not None and (version[0] in ("fable", "mythos") or version[1:] >= (4, 5))


def supports_server_compaction(model: Optional[str]) -> bool:
    """Claude 4.6+, Haiku 4.5, and every Fable / Mythos model."""
    version = _claude_version(model)
    if version is None:
        return False
    family, major, minor = version
    return family in ("fable", "mythos") or (major, minor) >= (4, 6) or (family, major, minor) == ("haiku", 4, 5)


def _is_native_anthropic_route(agent: Any) -> bool:
    from agent.anthropic_endpoints import _is_third_party_anthropic_endpoint
    from agent.auxiliary_client_cheap_default import canonical_provider
    return (
        getattr(agent, "api_mode", None) == "anthropic_messages"
        and canonical_provider(getattr(agent, "provider", None)) == "anthropic"
        and not _is_third_party_anthropic_endpoint(getattr(agent, "_anthropic_base_url", None))
    )


def note_compaction_capture(agent: Any, blocks: Any) -> None:
    """Called when a response's ordered blocks are stored on the assistant row: remember that this
    session now depends on replaying a ``compaction`` summary."""
    if isinstance(blocks, list) and any(_is_compaction_block(b) and b.get("content") for b in blocks):
        agent._anthropic_compaction_captured = True


def _compaction_carried(messages: Optional[List[Dict[str, Any]]]) -> bool:
    return any(
        isinstance(m, dict) and isinstance(m.get(key), list) and any(_is_compaction_block(b) for b in m[key])
        for m in messages or () for key in ("anthropic_content_blocks", "anthropic_server_blocks"))


def _compaction_replay_lost(agent: Any, messages: Optional[List[Dict[str, Any]]]) -> bool:
    """A captured summary that this request's history no longer carries was dropped by a surface
    that rebuilds history from state.db (the block lives on the in-memory row only). Sending the
    compaction edit again would re-summarize the full history on every request, so the session
    falls back to the local compressor (clear_tool_uses stays on: it is stateless)."""
    if getattr(agent, "_anthropic_compaction_lost", False):
        return True
    if messages is None or not getattr(agent, "_anthropic_compaction_captured", False) or _compaction_carried(messages):
        return False
    agent._anthropic_compaction_lost = True
    logger.warning("%sServer compaction summary is no longer in the replayed history; server-side "
                   "compaction is off for this session, local compression takes over",
                   getattr(agent, "log_prefix", ""))
    return True


def anthropic_context_management(
    agent: Any, messages: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """``context_management`` for this request, or None (send nothing). Every gate is re-checked
    per request so a model switch or the session kill switch takes effect on the next call.
    ``messages`` (the request's history) lets the compaction edit stand down when a captured
    summary did not survive the surface's history replay."""
    if getattr(agent, "_anthropic_native_context_disabled", False):
        return None
    if not getattr(agent, "compression_enabled", True) or getattr(agent, "compression_checkpoint_required", False) is True:
        return None
    model = getattr(agent, "model", None)
    if not supports_context_editing(model) or not _is_native_anthropic_route(agent):
        return None
    if native_anthropic_mode(agent) == MODE_OFF:
        return None
    from agent.native_compaction import resolve_compact_threshold
    compressor = getattr(agent, "context_compressor", None)
    compact_trigger = resolve_compact_threshold(None, getattr(compressor, "threshold_tokens", None))
    clear_trigger = max(_CLEAR_MIN_TRIGGER, compact_trigger // 2)
    edits: List[Dict[str, Any]] = [{
        "type": CLEAR_TOOL_USES_EDIT,
        "trigger": {"type": "input_tokens", "value": clear_trigger},
        "keep": {"type": "tool_uses", "value": KEEP_TOOL_USES},
        "clear_at_least": {"type": "input_tokens", "value": max(_CLEAR_AT_LEAST_MIN, clear_trigger // 5)},
        "exclude_tools": list(_PRESERVED_TOOLS),
    }]
    if (supports_server_compaction(model) and compact_trigger >= COMPACT_MIN_TRIGGER
            and not _compaction_replay_lost(agent, messages)):
        edits.append({"type": COMPACT_EDIT, "trigger": {"type": "input_tokens", "value": compact_trigger}})
    return {"edits": edits}


def finalize_context_management(
    context_management: Optional[Dict[str, Any]], tool_names: Iterable[str],
    to_wire: Optional[Callable[[str], str]] = None,
) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    """Bind ``exclude_tools`` to this request's wire tool names (OAuth renames them; a name not in
    ``tools`` is dropped) and return ``(context_management, betas)``."""
    if not context_management or not context_management.get("edits"):
        return None, []
    wire_names = set(tool_names)
    edits: List[Dict[str, Any]] = []
    for edit in context_management["edits"]:
        edit = dict(edit)
        if "exclude_tools" in edit:
            names = [to_wire(n) if to_wire else n for n in edit["exclude_tools"]]
            kept = [n for n in names if n in wire_names]
            if kept:
                edit["exclude_tools"] = kept
            else:
                edit.pop("exclude_tools")
        edits.append(edit)
    betas = [CONTEXT_MANAGEMENT_BETA]
    if any(edit.get("type") == COMPACT_EDIT for edit in edits):
        betas.append(COMPACTION_BETA)
    return {"edits": edits}, betas


def _is_compaction_block(block: Any) -> bool:
    return isinstance(block, dict) and block.get("type") == "compaction"


def restore_streamed_compaction(final_message: Any, assembled: Dict[str, Any]) -> None:
    """Repair the SDK's non-beta stream snapshot from Scout's own accumulator: it ignores
    ``compaction_delta`` (the summary arrives in one such delta, leaving the block empty) and keeps
    only the usage fields it knows from ``message_delta`` — ``usage.iterations`` (the billed
    compaction step) would be dropped."""
    content = getattr(final_message, "content", None)
    streamed = assembled.get("content") if isinstance(assembled, dict) else None
    if isinstance(content, list) and isinstance(streamed, list):
        for block, raw in zip(content, streamed):
            summary = raw.get("content") if _is_compaction_block(raw) else None
            if isinstance(summary, str) and summary and getattr(block, "type", None) == "compaction":
                try:
                    block.content = summary
                except (AttributeError, TypeError, ValueError):
                    logger.debug("streamed compaction summary could not be restored", exc_info=True)
    streamed_usage = assembled.get("usage") if isinstance(assembled, dict) else None
    usage = getattr(final_message, "usage", None)
    if isinstance(streamed_usage, dict) and usage is not None:
        for key in _STREAM_USAGE_EXTRAS:
            if streamed_usage.get(key) is not None and getattr(usage, key, None) is None:
                try:
                    setattr(usage, key, streamed_usage[key])
                except (AttributeError, TypeError, ValueError):
                    logger.debug("streamed usage.%s could not be restored", key, exc_info=True)


# Usage fields a ``message_delta`` may carry that the SDK snapshot does not merge.
_STREAM_USAGE_EXTRAS = ("iterations", "inference_geo", "speed")


def is_context_management_rejection(error: Any, status_code: Any = None) -> bool:
    """A structured 400 rejecting ``context_management`` / its betas (never a 5xx echo)."""
    from agent.native_compaction import _REJECTION_MARKERS
    text = str(error or "").lower()
    if not any(marker in text for marker in ("context_management", "context-management", "compact_2026", "compact-2026", "clear_tool_uses")):
        return False
    try:
        if status_code is not None and int(status_code) != 400:
            return False
    except (TypeError, ValueError):
        pass
    return any(marker in text for marker in _REJECTION_MARKERS)


def recover_context_management_rejection(agent: Any, api_error: Exception, retry_state: Any) -> bool:
    """One-shot recovery: disable server-side context management for the session and retry."""
    if (
        getattr(agent, "api_mode", None) != "anthropic_messages"
        or getattr(retry_state, "native_compaction_reject_retry_attempted", False)
        or anthropic_context_management(agent) is None
        or not is_context_management_rejection(api_error, getattr(api_error, "status_code", None))
    ):
        return False
    retry_state.native_compaction_reject_retry_attempted = True
    agent._anthropic_native_context_disabled = True
    logger.warning("%sAnthropic rejected context_management — server-side context editing/compaction "
                   "disabled for this session; local compression stays active", getattr(agent, "log_prefix", ""))
    return True


__all__ = [
    "COMPACTION_BETA", "CONTEXT_MANAGEMENT_BETA", "anthropic_context_management",
    "finalize_context_management", "is_context_management_rejection", "native_anthropic_mode",
    "note_compaction_capture", "recover_context_management_rejection", "restore_streamed_compaction", "supports_context_editing",
    "supports_server_compaction",
]
