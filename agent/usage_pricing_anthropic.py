"""Anthropic Messages billing rules that sit on top of per-token rates.

Applied by ``usage_pricing.estimate_usage_cost`` on the ``anthropic`` billing route only, per
response (they read ``CanonicalUsage.raw_usage``, the single-response detail):

- **Server-side compaction**: the top-level ``usage`` counts only the message iteration; the
  compaction step is a separate entry in ``usage.iterations`` and is billed too. Each iteration is
  priced on its own (Haiku 5.5's 100K tier is per request/iteration).
- **US-only inference**: ``usage.inference_geo == "us"`` (set per request or by the workspace's
  default geo) bills every token category at 1.1x; global routing is standard.
- **Web search**: $10 per 1,000 searches (``usage.server_tool_use.web_search_requests``), on top of
  tokens. Tool search and web fetch carry no per-use fee — their content counts as input tokens.

Source: https://platform.claude.com/docs/en/about-claude/pricing (snapshot 2026-11).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Callable, Iterator, Optional, Tuple

WEB_SEARCH_USD_PER_REQUEST = Decimal("0.01")
INFERENCE_GEO_US_MULTIPLIER = Decimal("1.1")


def _field(obj: Any, key: str) -> Any:
    return obj.get(key) if isinstance(obj, dict) else getattr(obj, key, None)


def _count(obj: Any, *path: str) -> int:
    for key in path:
        obj = _field(obj, key) if obj is not None else None
    try:
        return max(0, int(obj or 0))
    except (TypeError, ValueError):
        return 0


def compaction_iterations(raw_usage: Optional[dict]) -> Iterator[Any]:
    """Canonical usage of each ``compaction`` entry in ``usage.iterations``."""
    from agent.usage_pricing import CanonicalUsage
    for item in (raw_usage or {}).get("iterations") or ():
        if _field(item, "type") != "compaction":
            continue
        cache_write = _count(item, "cache_creation_input_tokens")
        yield CanonicalUsage(
            input_tokens=_count(item, "input_tokens"), output_tokens=_count(item, "output_tokens"),
            cache_read_tokens=_count(item, "cache_read_input_tokens"), cache_write_tokens=cache_write,
            cache_write_1h_tokens=min(cache_write, _count(item, "cache_creation", "ephemeral_1h_input_tokens")),
        )


def anthropic_billing_adjustments(
    amount: Decimal, entry: Any, usage: Any,
    token_amount: Callable[[Any, Any], Tuple[Decimal, Optional[tuple]]],
) -> Tuple[Decimal, Optional[tuple]]:
    """``amount`` (the message iteration's token cost) plus compaction iterations, the US-geo
    multiplier and per-search fees: ``(amount, None)`` or ``(amount, notes)`` when unpriceable."""
    raw = usage.raw_usage if isinstance(usage.raw_usage, dict) else {}
    for iteration in compaction_iterations(raw):
        extra, missing = token_amount(entry, iteration)
        if missing is not None:
            return amount, missing
        amount += extra
    if str(raw.get("inference_geo") or "").strip().lower() == "us":
        amount *= INFERENCE_GEO_US_MULTIPLIER
    return amount + Decimal(usage.web_search_requests) * WEB_SEARCH_USD_PER_REQUEST, None


__all__ = ["INFERENCE_GEO_US_MULTIPLIER", "WEB_SEARCH_USD_PER_REQUEST", "anthropic_billing_adjustments",
           "compaction_iterations"]
