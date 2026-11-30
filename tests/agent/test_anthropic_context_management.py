"""Anthropic server-side context management on the native Claude route: clear old tool results
first, server compaction below the local trigger, and a compaction summary captured from the
response is replayed on later requests — without rewriting local history."""

from __future__ import annotations

import copy
import json
from types import SimpleNamespace

from anthropic._models import construct_type
from anthropic.types import Message

from agent.anthropic_adapter import build_anthropic_kwargs
from agent.anthropic_context_management import (
    COMPACTION_BETA, CONTEXT_MANAGEMENT_BETA, anthropic_context_management, note_compaction_capture,
    restore_streamed_compaction,
)
from agent.relay_llm import AnthropicStreamAccumulator
from agent.transports.anthropic import AnthropicTransport

_SUMMARY = "Summary: the user is migrating the billing service; tests pass on branch x."


def _tool(name: str) -> dict:
    return {"type": "function", "function": {"name": name, "description": name,
                                             "parameters": {"type": "object", "properties": {}}}}


def _sdk_message(content: list) -> Message:
    return construct_type(type_=Message, value={
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5", "content": content,
        "stop_reason": "end_turn", "usage": {"input_tokens": 1, "output_tokens": 1}})


def test_native_claude_request_carries_edits_and_replays_compaction_without_rewriting_history():
    agent = SimpleNamespace(
        api_mode="anthropic_messages", provider="anthropic", model="claude-sonnet-5-5", _anthropic_base_url=None,
        compression_enabled=True, context_compressor=SimpleNamespace(threshold_tokens=500_000),
        _anthropic_native_context_mode="auto")
    context_management = anthropic_context_management(agent)
    clear, compact = context_management["edits"]
    assert clear["type"] == "clear_tool_uses_20250919" and clear["keep"] == {"type": "tool_uses", "value": 3}
    assert clear["trigger"]["value"] < compact["trigger"]["value"] < 500_000  # local compressor stays fallback

    captured = AnthropicTransport().normalize_response(
        _sdk_message([{"type": "compaction", "content": _SUMMARY}, {"type": "text", "text": "Continuing."}]))
    history = [
        {"role": "user", "content": "start the migration"}, {"role": "assistant", "content": "on it"},
        {"role": "user", "content": "keep going"},
        {"role": "assistant", "content": "Continuing.",
         "anthropic_content_blocks": captured.provider_data["anthropic_content_blocks"]},
        {"role": "user", "content": "what is left?"},
    ]
    before = copy.deepcopy(history)
    tools = [_tool("memory"), _tool("terminal")]

    kwargs = build_anthropic_kwargs("claude-sonnet-5-5", history, tools, None, None,
                                    context_management=context_management)
    sent = kwargs["extra_body"]["context_management"]
    assert sent["edits"][0]["exclude_tools"] == ["memory"]  # only tools this request declares
    betas = kwargs["extra_headers"]["anthropic-beta"]
    assert CONTEXT_MANAGEMENT_BETA in betas and COMPACTION_BETA in betas
    assert kwargs["messages"][0]["content"][0] == {"type": "compaction", "content": _SUMMARY}
    assert history == before

    third_party = build_anthropic_kwargs("claude-sonnet-5-5", history, tools, None, None,
                                         base_url="https://api.minimax.io/anthropic",
                                         context_management=context_management)
    assert "context_management" not in third_party.get("extra_body", {})
    assert "compaction" not in json.dumps(third_party["messages"])

    # A surface that replays history from state.db drops the in-memory summary: re-sending the
    # compaction edit would re-summarize every request, so it stands down (clearing stays on).
    note_compaction_capture(agent, history[3]["anthropic_content_blocks"])
    assert len(anthropic_context_management(agent, history)["edits"]) == 2
    reloaded = [{k: v for k, v in m.items() if k != "anthropic_content_blocks"} for m in history]
    assert [e["type"] for e in anthropic_context_management(agent, reloaded)["edits"]] == ["clear_tool_uses_20250919"]


def test_streamed_compaction_summary_survives_the_sdk_snapshot():
    accumulator = AnthropicStreamAccumulator()
    for event in (
        {"type": "message_start", "message": {"id": "msg_1", "role": "assistant", "model": "m"}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "compaction", "content": None}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "compaction_delta", "content": _SUMMARY}},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
    ):
        accumulator.observe(event)
    final = _sdk_message([{"type": "compaction", "content": None}, {"type": "text", "text": "ok"}])

    restore_streamed_compaction(final, accumulator.finalize())

    blocks = AnthropicTransport().normalize_response(final).provider_data["anthropic_content_blocks"]
    assert blocks[0] == {"type": "compaction", "content": _SUMMARY}
