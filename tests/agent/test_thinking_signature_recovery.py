"""A rejected thinking signature is retried without ANY replayed thinking.

Interleaved turns carry their signed thinking in ``anthropic_content_blocks``; the recovery used to
strip only ``reasoning_details``, so the retry re-sent the same signed block and failed the same way.
"""

from types import SimpleNamespace

from agent.anthropic_message_convert import convert_messages_to_anthropic
from agent.error_classifier import FailoverReason
from agent.turn_recovery import _recover_format_errors
from agent.turn_retry_state import TurnRetryState


def test_retry_after_a_rejected_signature_replays_no_signed_thinking():
    signed = {"type": "thinking", "thinking": "Look it up.", "signature": "sig_1"}
    tool_use = {"type": "tool_use", "id": "tc_1", "name": "t", "input": {}}
    canonical = [
        {"role": "user", "content": "find the price"},
        {"role": "assistant", "content": "", "anthropic_content_blocks": [signed, tool_use],
         "reasoning_details": [signed], "tool_calls": [{"id": "tc_1", "function": {"name": "t", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "tc_1", "content": "page"},
    ]
    api_messages = [dict(m) for m in canonical]
    agent = SimpleNamespace(log_prefix="", _vprint=lambda *a, **k: None)

    repaired = _recover_format_errors(agent, Exception("400"), SimpleNamespace(reason=FailoverReason.thinking_signature),
                                      TurnRetryState(), canonical, api_messages)

    assert repaired is True
    _, wire = convert_messages_to_anthropic(api_messages, base_url="https://api.anthropic.com", model="claude-opus-5-5")
    assert not [b for m in wire for b in (m["content"] if isinstance(m["content"], list) else ()) if b.get("signature")]
    assert canonical[1]["anthropic_content_blocks"][0] is signed  # stored history keeps its thinking
