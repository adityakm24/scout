"""Relevance-mode discovery ranks by BM25 rank x recency decay x the bot's canonical-chat boost,
keeps cron a strict lower tier (#19434), and leaves the result schema untouched."""

import json
import time

from scout_state import SessionDB
from tools.session_search_tool import session_search


def _session(db, sid, source, title, content, age_days):
    ts = time.time() - age_days * 86400
    db.create_session(sid, source=source)
    db.append_message(sid, role="user", content=content)
    db.append_message(sid, role="assistant", content="Noted.")
    db._conn.execute("UPDATE sessions SET started_at=?, title=? WHERE id=?", (ts, title, sid))
    db._conn.execute("UPDATE messages SET timestamp=? WHERE session_id=?", (ts, sid))
    db._conn.commit()


def test_recent_and_canonical_chat_outrank_stale_hits_and_cron_stays_last(tmp_path):
    db = SessionDB(tmp_path / "state.db")
    _session(db, "old", "cli", "Old planning", "garden budget garden budget plan", 400)
    _session(db, "recent", "cli", "Recent planning", "garden budget plan", 2)
    _session(db, "bot", "desktop", db.CANONICAL_BOT_CHAT_TITLE, "garden budget plan", 30)
    _session(db, "cron", "cron", "Daily brief", "garden budget garden budget", 0)

    out = json.loads(session_search(query="garden budget", limit=4, db=db))
    order = [r["session_id"] for r in out["results"]]

    assert out["success"] and len(order) == 4
    assert order.index("bot") < order.index("old") and order.index("recent") < order.index("old")
    assert order[-1] == "cron"
    # Temporal sort is the caller's explicit choice and is not re-ranked.
    newest = json.loads(session_search(query="garden budget", limit=4, db=db, sort="newest"))
    assert [r["session_id"] for r in newest["results"]][:1] == ["recent"]
