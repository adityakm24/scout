"""Anthropic billing rules on top of per-token rates, from captured-shape ``usage`` payloads.

Expected dollars are computed by hand from https://platform.claude.com/docs/en/about-claude/pricing
(Sonnet 5.5: $2 in / $10 out / $2.50 5m write / $4 1h write / $0.10 hit; Opus 5.5: $4 / $20;
Haiku 5.5 <=100K prompt: $0.10 / $0.50 / $0.125 / $0.20 / $0.01, >100K: $0.50 / $2.50 / $0.625 /
$1 / $0.05; web search $10 per 1,000; US-only inference 1.1x). A whole session — Sonnet main turn,
Haiku helper calls, a compaction iteration and a web search — must total the hand-computed sum.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from agent.usage_pricing import estimate_usage_cost, normalize_usage


def _cost(model: str, usage: dict) -> Decimal:
    result = estimate_usage_cost(model, normalize_usage(usage, provider="anthropic", api_mode="anthropic_messages"),
                                 provider="anthropic")
    assert result.status == "estimated", result
    return result.amount_usd


@pytest.mark.parametrize("model, usage, expected", [
    # Haiku 5.5's 100K tier counts uncached input + cache reads + cache writes (105K here): the whole
    # request pays the higher rates, cache hit included.
    ("claude-haiku-5-5", {"input_tokens": 20_000, "cache_read_input_tokens": 70_000,
                          "cache_creation_input_tokens": 15_000, "output_tokens": 1_000},
     Decimal("0.010") + Decimal("0.0035") + Decimal("0.009375") + Decimal("0.0025")),
    # 1-hour cache writes bill at 2x input ($4/M on Sonnet 5.5), not the 5-minute 1.25x.
    ("claude-sonnet-5-5", {"input_tokens": 1_000, "output_tokens": 500, "cache_creation_input_tokens": 10_000,
                           "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 10_000}},
     Decimal("0.002") + Decimal("0.040") + Decimal("0.005")),
    # The compaction step is billed though the top-level usage counts only the message iteration.
    ("claude-sonnet-5-5", {"input_tokens": 23_000, "output_tokens": 1_000, "iterations": [
        {"type": "compaction", "input_tokens": 180_000, "output_tokens": 3_500},
        {"type": "message", "input_tokens": 23_000, "output_tokens": 1_000}]},
     Decimal("0.046") + Decimal("0.010") + Decimal("0.360") + Decimal("0.035")),
    # Web search: $10 per 1,000 searches on top of tokens.
    ("claude-sonnet-5-5", {"input_tokens": 105, "output_tokens": 6_039, "cache_read_input_tokens": 7_123,
                           "cache_creation_input_tokens": 7_345, "server_tool_use": {"web_search_requests": 1}},
     Decimal("0.00021") + Decimal("0.06039") + Decimal("0.0007123") + Decimal("0.0183625") + Decimal("0.01")),
    # US-only inference bills every token category at 1.1x.
    ("claude-opus-5-5", {"input_tokens": 50_000, "output_tokens": 15_000, "inference_geo": "us"},
     (Decimal("0.20") + Decimal("0.30")) * Decimal("1.1")),
])
def test_anthropic_usage_payload_prices_to_the_published_rates(model, usage, expected):
    assert _cost(model, usage) == expected


def test_session_total_equals_main_turn_plus_helpers_plus_compaction_plus_search(tmp_path):
    from agent.aux_accounting import record_aux_usage, reset_accounting_context, set_accounting_context
    from agent.auxiliary_client import _anthropic_usage_as_chat
    from scout_state import SessionDB

    db = SessionDB(tmp_path / "state.db")
    db.create_session("s1", source="cli")
    main_usage = normalize_usage({
        "input_tokens": 2_000, "output_tokens": 800, "cache_read_input_tokens": 40_000,
        "cache_creation_input_tokens": 6_000,
        "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 6_000},
        "server_tool_use": {"web_search_requests": 2},
        "iterations": [{"type": "compaction", "input_tokens": 150_000, "output_tokens": 3_000},
                       {"type": "message", "input_tokens": 2_000, "output_tokens": 800}],
    }, provider="anthropic", api_mode="anthropic_messages")
    main_cost = estimate_usage_cost("claude-sonnet-5-5", main_usage, provider="anthropic")
    # Main-loop persistence (turn_usage.record_response_usage's delta).
    db.update_token_counts("s1", model="claude-sonnet-5-5", billing_provider="anthropic", api_call_count=1,
                           input_tokens=main_usage.input_tokens, output_tokens=main_usage.output_tokens,
                           cache_read_tokens=main_usage.cache_read_tokens,
                           cache_write_tokens=main_usage.cache_write_tokens,
                           estimated_cost_usd=float(main_cost.amount_usd), cost_status=main_cost.status,
                           cost_source=main_cost.source, web_search_requests=main_usage.web_search_requests)

    token = set_accounting_context(db, "s1")
    try:
        for task, raw in (
            ("title_generation", {"input_tokens": 300, "output_tokens": 20, "cache_read_input_tokens": 1_200}),
            ("compression", {"input_tokens": 90_000, "output_tokens": 4_000, "cache_creation_input_tokens": 20_000}),
        ):
            response = SimpleNamespace(model="claude-haiku-5-5", usage=_anthropic_usage_as_chat(raw))
            record_aux_usage(response, task, provider="anthropic")
    finally:
        reset_accounting_context(token)
    db.flush_token_counts()

    rows = db._read_all("SELECT task, estimated_cost_usd, cost_status, web_search_requests "
                        "FROM session_model_usage WHERE session_id = 's1'", ())
    hand = (
        # Sonnet 5.5 main: 2K in, 800 out, 40K hits, 6K 1h writes, compaction 150K in / 3K out, 2 searches.
        Decimal("0.004") + Decimal("0.008") + Decimal("0.004") + Decimal("0.024")
        + Decimal("0.300") + Decimal("0.030") + Decimal("0.02")
        # Haiku title (1.5K prompt, low tier): 300 in, 20 out, 1.2K hits.
        + Decimal("0.00003") + Decimal("0.00001") + Decimal("0.000012")
        # Haiku compression (110K prompt, high tier): 90K in, 4K out, 20K 5m writes.
        + Decimal("0.045") + Decimal("0.010") + Decimal("0.0125")
    )
    assert {row["task"]: row["cost_status"] for row in rows} == {
        "": "estimated", "title_generation": "estimated", "compression": "estimated"}
    assert sum(row["web_search_requests"] for row in rows) == 2
    assert sum(Decimal(str(row["estimated_cost_usd"])) for row in rows) == pytest.approx(hand, abs=Decimal("1e-9"))
