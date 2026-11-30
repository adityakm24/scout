"""Dollar cost of a model call, through Scout's own pricing table first.

``agent.usage_pricing.estimate_usage_cost`` is the source of truth. Models it does not know yet
fall back to the eval-local rate card below (Anthropic first-party list prices; cache read =
0.1x input unless Anthropic lists otherwise, cache write = 1.25x input). The report names which
source priced each model so a fallback is never mistaken for the shipped table.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Dict, Optional, Tuple

# (input, output, cache_read, cache_write) USD per 1M tokens. Source: platform.claude.com pricing
# (claude-api skill model table, cached 2026-11-03).
FALLBACK_RATES: Dict[str, Tuple[str, str, str, str]] = {
    "claude-sonnet-5-5": ("2.00", "10.00", "0.10", "2.50"),
    "claude-haiku-5-5": ("0.10", "0.50", "0.01", "0.125"),
    "claude-opus-5-5": ("4.00", "20.00", "0.20", "5.00"),
}
_FALLBACK_SOURCE = "eval-local rate card (claude-api pricing table, 2026-11-03)"
_M = Decimal(1_000_000)


def rates(model: str) -> Optional[Tuple[Decimal, Decimal, Decimal, Decimal]]:
    """Per-token rates (input, output, cache_read, cache_write) for projections."""
    from agent.usage_pricing import get_pricing_entry

    entry = get_pricing_entry(model, provider="anthropic", base_url="https://api.anthropic.com")
    if entry and entry.input_cost_per_million is not None and entry.output_cost_per_million is not None:
        inp, out = entry.input_cost_per_million, entry.output_cost_per_million
        return (inp / _M, out / _M, (entry.cache_read_cost_per_million or inp) / _M,
                (entry.cache_write_cost_per_million or inp) / _M)
    fb = FALLBACK_RATES.get(model)
    return tuple(Decimal(x) / _M for x in fb) if fb else None  # type: ignore[return-value]


def cost(model: str, usage) -> Tuple[Optional[Decimal], str]:
    """(USD, pricing source) for one CanonicalUsage. None when no table prices the model."""
    from agent.usage_pricing import estimate_usage_cost

    result = estimate_usage_cost(model, usage, provider="anthropic", base_url="https://api.anthropic.com")
    if result.amount_usd is not None:
        return result.amount_usd, f"agent.usage_pricing ({result.pricing_version or result.source})"
    fb = FALLBACK_RATES.get(model)
    if fb is None:
        return None, "unpriced"
    inp, out, cr, cw = (Decimal(x) for x in fb)
    amount = (Decimal(usage.input_tokens) * inp + Decimal(usage.output_tokens) * out
              + Decimal(usage.cache_read_tokens) * cr + Decimal(usage.cache_write_tokens) * cw) / _M
    return amount, _FALLBACK_SOURCE
