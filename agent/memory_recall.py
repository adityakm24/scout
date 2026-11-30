"""Hybrid recall over layered memory: BM25 over topic notes + the graph neighbourhood of entities
mentioned in the query. Returned as a tool result the model asked for — never injected into the
frozen system prompt. Untrusted content is rendered fenced with its source."""

from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from typing import Any, Dict, List, Tuple

from agent.memory_graph import GraphStore
from agent.memory_notes import Note, list_notes
from agent.memory_provenance import Provenance, fence

_SNIPPET = 600
_TOKEN_RE = re.compile(r"[\w']{2,}", re.UNICODE)


def _bm25(notes: List[Note], query: str, limit: int) -> List[Tuple[Note, float]]:
    """In-memory FTS5 over the (small) note corpus, rebuilt per call so hand-edited notes are never
    stale. Title is weighted 3x body. Falls back to term overlap where FTS5 is unavailable."""
    tokens = [t.lower().strip("'") for t in _TOKEN_RE.findall(query or "")]
    tokens = [t for t in tokens if t]
    if not notes or not tokens:
        return []
    match = " OR ".join(f'"{t}"' for t in dict.fromkeys(tokens))
    try:
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.execute("CREATE VIRTUAL TABLE n USING fts5(slug UNINDEXED, title, body)")
            conn.executemany("INSERT INTO n VALUES (?,?,?)", [(x.slug, x.title, x.body) for x in notes])
            rows = conn.execute("SELECT slug, bm25(n, 0.0, 3.0, 1.0) FROM n WHERE n MATCH ? ORDER BY 2 LIMIT ?",
                                (match, limit)).fetchall()
    except sqlite3.Error:
        scored = [(x, float(sum((x.title + " " + x.body).lower().count(t) for t in tokens))) for x in notes]
        return sorted([s for s in scored if s[1] > 0], key=lambda s: -s[1])[:limit]
    by_slug = {x.slug: x for x in notes}
    return [(by_slug[slug], -score) for slug, score in rows if slug in by_slug]


def _render_relation(r: Dict[str, Any]) -> str:
    since = r.get("valid_from")
    prov = Provenance(kind=r.get("source") or "agent", ref=r.get("source_ref") or "", trust=r.get("trust") or "trusted")
    line = f"{r['src_name']} —{r['relation']}→ {r['dst_name']}"
    if r.get("fact"):
        line += f" ({r['fact']})"
    if r.get("invalidated_at"):
        line += f" [no longer true; {r.get('invalidated_reason') or 'invalidated'}]"
    elif since:
        import time as _t
        line += f" [since {_t.strftime('%Y-%m-%d', _t.gmtime(since))}]"
    return line + (f" [source: {prov.label()}]" if prov.untrusted or prov.kind not in ("user", "agent") else "")


def _note_block(note: Note, full: bool = False) -> str:
    body = note.body if full or len(note.body) <= _SNIPPET else note.body[:_SNIPPET].rstrip() + " …"
    return fence(f"## {note.title} (note: {note.slug})\n{body}", note.provenance)


def recall(query: str, *, limit: int = 5, graph: GraphStore = None) -> Dict[str, Any]:
    graph = graph or GraphStore()
    notes = list_notes()
    hits = _bm25(notes, query, limit)
    entities = graph.mentioned_entities(query)
    by_slug = {n.slug: n for n in notes}
    graph_lines: List[str] = []
    linked: List[str] = []
    for ent in entities[:5]:
        rel = graph.related(ent["name"])
        if not rel:
            continue
        graph_lines += [_render_relation(r) for r in rel["relations"][:12]]
        graph_lines += [_render_relation(r) for r in rel["history"][:3]]
        linked += [s for s in rel["notes"] if s in by_slug]
    ranked = [n for n, _ in hits]
    for slug in linked:  # graph-linked notes the text search missed come after the BM25 hits
        if by_slug[slug] not in ranked and len(ranked) < limit + 2:
            ranked.append(by_slug[slug])
    parts = [_note_block(n) for n in ranked]
    if graph_lines:
        parts.append("## Graph\n" + "\n".join(dict.fromkeys(graph_lines)))
    text = "\n\n".join(parts) if parts else "No matching memory."
    return {"success": True, "query": query, "notes": [n.slug for n in ranked],
            "entities": [e["name"] for e in entities], "recall": text,
            "hint": "Open a note in full with memory(action='read', note=<slug>)." if ranked else ""}
