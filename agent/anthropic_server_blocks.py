"""Server-side Anthropic content blocks: capture, durable storage, and per-request replay.

Some response blocks are state the API needs back verbatim on later requests:

- ``compaction`` — a server compaction summary; everything before it is dropped server-side.
- ``server_tool_use`` + ``tool_search_tool_result`` — a server tool search and the tool references
  it loaded; without them the loaded tools vanish from the conversation and calls to them fail.

Live, they ride ``anthropic_content_blocks`` (the ordered block list) on the assistant row. That
list holds raw, unredacted text and tool inputs, so it is never persisted; instead the server blocks
alone are kept as ``anthropic_server_blocks`` (redacted, persisted in state.db's column of the same
name) and spliced back into the rebuilt turn when a session is reloaded from disk. A request whose
route lacks the feature (kill switch, model switch, third-party endpoint) gets the blocks stripped —
such a route rejects them, and the full local history is still there.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

COMPACTION_TYPE = "compaction"
TOOL_SEARCH_TYPES = frozenset({"server_tool_use", "tool_search_tool_result"})
SERVER_BLOCK_TYPES = frozenset({COMPACTION_TYPE}) | TOOL_SEARCH_TYPES


def _block_type(block: Any) -> Optional[str]:
    return block.get("type") if isinstance(block, dict) else None


def has_server_blocks(blocks: Any) -> bool:
    return isinstance(blocks, list) and any(_block_type(b) in SERVER_BLOCK_TYPES for b in blocks)


def durable_server_blocks(ordered_blocks: Any) -> Optional[List[Dict[str, Any]]]:
    """The server blocks of a captured turn, in order, redacted for storage (None when there are none)."""
    if not has_server_blocks(ordered_blocks):
        return None
    from agent.redact import redact_sensitive_text
    durable: List[Dict[str, Any]] = []
    for block in ordered_blocks:
        kind = _block_type(block)
        if kind == COMPACTION_TYPE and isinstance(block.get("content"), str):
            durable.append({**block, "content": redact_sensitive_text(block["content"])})
        elif kind == "server_tool_use":
            query = block.get("input") if isinstance(block.get("input"), dict) else {}
            durable.append({**block, "input": {k: redact_sensitive_text(v) if isinstance(v, str) else v
                                               for k, v in query.items()}})
        elif kind in TOOL_SEARCH_TYPES:
            durable.append(dict(block))
    return durable or None


def splice_server_blocks(blocks: List[Dict[str, Any]], server_blocks: Any) -> List[Dict[str, Any]]:
    """Rebuild a reloaded turn: compaction summaries first (they head the turn that produced them),
    tool-search calls/results right before the first ``tool_use`` (the call that used what they
    loaded), else at the end."""
    if not isinstance(server_blocks, list) or not server_blocks:
        return blocks
    from agent.anthropic_message_convert import _sanitize_replay_block
    clean = [b for b in (_sanitize_replay_block(raw) for raw in server_blocks) if b is not None]
    head = [b for b in clean if b["type"] == COMPACTION_TYPE]
    search = [b for b in clean if b["type"] in TOOL_SEARCH_TYPES]
    first_tool_use = next((i for i, b in enumerate(blocks) if _block_type(b) == "tool_use"), len(blocks))
    return head + blocks[:first_tool_use] + search + blocks[first_tool_use:]


def apply_server_block_replay(
    anthropic_messages: List[Dict[str, Any]], *, compaction_active: bool, tool_search_active: bool,
) -> None:
    """Shape replayed server blocks for THIS request, in place (never the stored history).

    Compaction active: start the request at the newest assistant turn carrying a summary (the
    server drops everything before it anyway; pruning keeps the body small and the prefix stable).
    A feature this request does not enable has its blocks stripped."""
    dropped = set()
    if not compaction_active:
        dropped.add(COMPACTION_TYPE)
    if not tool_search_active:
        dropped |= TOOL_SEARCH_TYPES
    if dropped:
        _strip(anthropic_messages, dropped)
    if compaction_active:
        for index in range(len(anthropic_messages) - 1, 0, -1):
            message = anthropic_messages[index]
            content = message.get("content") if message.get("role") == "assistant" else None
            if isinstance(content, list) and any(_block_type(b) == COMPACTION_TYPE for b in content):
                del anthropic_messages[:index]
                return


def _strip(anthropic_messages: Iterable[Dict[str, Any]], dropped: set) -> None:
    for message in anthropic_messages:
        content = message.get("content")
        if message.get("role") != "assistant" or not isinstance(content, list):
            continue
        kept = [b for b in content if _block_type(b) not in dropped]
        if len(kept) != len(content):
            from agent.anthropic_message_convert import _EMPTY_TEXT_PLACEHOLDER, _text_block
            message["content"] = kept or [_text_block(_EMPTY_TEXT_PLACEHOLDER)]


__all__ = [
    "COMPACTION_TYPE", "SERVER_BLOCK_TYPES", "TOOL_SEARCH_TYPES", "apply_server_block_replay",
    "durable_server_blocks", "has_server_blocks", "splice_server_blocks",
]
