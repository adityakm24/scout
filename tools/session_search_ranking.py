"""Relevance re-ranking for session_search discovery (relevance mode only; ``sort`` keeps its order).

FTS rows arrive in BM25 order without the raw scores, so the BM25 term is the row's rank position
(reciprocal-rank, the standard fusion form). It is multiplied by an exponential recency decay on the
matched message's timestamp and boosted when the hit lives in the bot's own canonical chat
("Bot Chat"). Cron stays a strict lower tier, as before (#19434): interactive sessions always win when
both match. The result schema is untouched — only row order changes.
"""

from __future__ import annotations

import math
import time
from typing import Any, Callable, Dict, List, Optional

_RRF_K = 20.0
_HALF_LIFE_DAYS = 45.0
_RECENCY_FLOOR = 0.35  # an old exact match must still beat a fresh weak one
_CANONICAL_BOOST = 1.5


def recency_weight(ts: Optional[float], now: float) -> float:
    if not ts:
        return _RECENCY_FLOOR
    age_days = max(0.0, (now - float(ts)) / 86400.0)
    return _RECENCY_FLOOR + (1.0 - _RECENCY_FLOOR) * math.pow(0.5, age_days / _HALF_LIFE_DAYS)


def rerank(rows: List[Dict[str, Any]], *, is_canonical: Callable[[str], bool], demoted_sources: tuple,
           now: Optional[float] = None) -> List[Dict[str, Any]]:
    now = time.time() if now is None else now
    scored = []
    for pos, row in enumerate(rows):
        score = 1.0 / (_RRF_K + pos + 1)
        score *= recency_weight(row.get("timestamp") or row.get("session_started"), now)
        if is_canonical(row.get("session_id") or ""):
            score *= _CANONICAL_BOOST
        demoted = (row.get("source") or "") in demoted_sources
        scored.append((demoted, -score, pos, row))
    return [row for *_, row in sorted(scored, key=lambda t: t[:3])]
