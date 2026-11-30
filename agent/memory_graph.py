"""Lightweight temporal knowledge graph for memory (``<scout_home>/memories/graph.db``).

Entities (people, places, accounts, projects, preferences, ...) and typed relations between them,
Zep/Graphiti style: nothing is hard-deleted on update. A changed fact INVALIDATES the old row
(``invalidated_at`` + reason) and inserts the new one with its own ``valid_from``, so history stays
queryable. Single-valued relations (``lives_in``, ``works_at``, ...) supersede automatically: the
newer statement wins. Notes link to entities through ``note_links``.

"Forget" is the one exception to keep-history: the row is invalidated AND its text purged, and a
tombstone of HASHED distinctive words is recorded so pondering (and unattended review) cannot
re-learn the fact — the tombstone itself never stores the forgotten text.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from agent.memory_provenance import Provenance

ENTITY_TYPES = ("person", "place", "account", "project", "preference", "organization", "thing")
FUNCTIONAL_RELATIONS = frozenset({
    "lives_in", "works_at", "located_in", "email", "phone", "birthday", "timezone", "employer",
    "current_project", "status", "role", "home_airport", "partner", "manager"})
FORGOTTEN = "[forgotten]"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entities (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, norm TEXT NOT NULL, type TEXT NOT NULL DEFAULT 'thing',
    source TEXT, source_ref TEXT, trust TEXT NOT NULL DEFAULT 'trusted',
    created_at REAL NOT NULL, valid_from REAL NOT NULL, invalidated_at REAL);
CREATE INDEX IF NOT EXISTS idx_entities_norm ON entities(norm);
CREATE TABLE IF NOT EXISTS relations (
    id INTEGER PRIMARY KEY, src_id INTEGER NOT NULL, relation TEXT NOT NULL, dst_id INTEGER NOT NULL,
    fact TEXT, source TEXT, source_ref TEXT, trust TEXT NOT NULL DEFAULT 'trusted',
    created_at REAL NOT NULL, valid_from REAL NOT NULL, invalidated_at REAL, invalidated_reason TEXT);
CREATE INDEX IF NOT EXISTS idx_relations_src ON relations(src_id);
CREATE INDEX IF NOT EXISTS idx_relations_dst ON relations(dst_id);
CREATE TABLE IF NOT EXISTS note_links (
    id INTEGER PRIMARY KEY, note_slug TEXT NOT NULL, entity_id INTEGER NOT NULL,
    created_at REAL NOT NULL, invalidated_at REAL);
CREATE INDEX IF NOT EXISTS idx_note_links_slug ON note_links(note_slug);
CREATE TABLE IF NOT EXISTS tombstones (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, terms TEXT NOT NULL, created_at REAL NOT NULL);
"""


def graph_path() -> Path:
    from agent.memory_notes import memories_dir
    return memories_dir() / "graph.db"


def norm_name(name: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (name or "").lower()))


def parse_entity(raw: str) -> Tuple[str, str]:
    """``"person:Alice"`` -> ``("Alice", "person")``; a bare name is type ``thing``."""
    text = (raw or "").strip()
    kind, sep, rest = text.partition(":")
    if sep and kind.strip().lower() in ENTITY_TYPES and rest.strip():
        return rest.strip(), kind.strip().lower()
    return text, "thing"


def norm_relation(rel: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (rel or "").lower()).strip("_") or "related_to"


def _hash_terms(text: str) -> List[str]:
    from tools.memory_tool_store import _content_words

    words = _content_words(text) or set(re.findall(r"[a-z0-9]{2,}", (text or "").lower()))
    return sorted({hashlib.sha256(w.encode()).hexdigest()[:16] for w in words})


class GraphStore:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else graph_path()

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        from scout_constants import mkdir_under_scout_home

        mkdir_under_scout_home(self.path.parent)
        with closing(sqlite3.connect(str(self.path), timeout=10)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA secure_delete = ON")  # forgotten text must not linger in free pages
            conn.executescript(_SCHEMA)
            with conn:
                yield conn

    # --- entities ---

    def _find(self, conn, name: str, etype: Optional[str] = None) -> Optional[sqlite3.Row]:
        rows = conn.execute("SELECT * FROM entities WHERE norm = ? AND invalidated_at IS NULL ORDER BY id",
                            (norm_name(name),)).fetchall()
        if etype and etype != "thing":
            typed = [r for r in rows if r["type"] == etype]
            rows = typed or [r for r in rows if r["type"] == "thing"]
        return rows[0] if rows else None

    def _upsert(self, conn, name: str, etype: str, prov: Provenance, now: float) -> int:
        row = self._find(conn, name, etype)
        if row is not None:
            if row["type"] == "thing" and etype != "thing":
                conn.execute("UPDATE entities SET type = ? WHERE id = ?", (etype, row["id"]))
            return int(row["id"])
        cur = conn.execute(
            "INSERT INTO entities (name, norm, type, source, source_ref, trust, created_at, valid_from) "
            "VALUES (?,?,?,?,?,?,?,?)", (name, norm_name(name), etype, prov.kind, prov.ref, prov.trust, now, now))
        return int(cur.lastrowid)

    def find_entity(self, raw: str) -> Optional[Dict[str, Any]]:
        name, etype = parse_entity(raw)
        with self._db() as conn:
            row = self._find(conn, name, etype)
            return dict(row) if row else None

    def valid_entities(self) -> List[Dict[str, Any]]:
        with self._db() as conn:
            rows = conn.execute(
                "SELECT e.*, (SELECT COUNT(*) FROM relations r WHERE r.invalidated_at IS NULL AND "
                "(r.src_id = e.id OR r.dst_id = e.id)) AS relation_count FROM entities e "
                "WHERE e.invalidated_at IS NULL ORDER BY e.name").fetchall()
            return [dict(r) for r in rows]

    def mentioned_entities(self, text: str) -> List[Dict[str, Any]]:
        """Valid entities whose full name occurs in *text* as whole words."""
        hay = f" {norm_name(text)} "
        return [e for e in self.valid_entities() if e["norm"] and f" {e['norm']} " in hay]

    # --- relations ---

    def link(self, src: str, relation: str, dst: str, prov: Provenance, *, fact: str = "",
             now: Optional[float] = None) -> Dict[str, Any]:
        now = time.time() if now is None else now
        rel = norm_relation(relation)
        (sname, stype), (dname, dtype) = parse_entity(src), parse_entity(dst)
        with self._db() as conn:
            sid, did = self._upsert(conn, sname, stype, prov, now), self._upsert(conn, dname, dtype, prov, now)
            existing = conn.execute(
                "SELECT id FROM relations WHERE src_id=? AND relation=? AND dst_id=? AND invalidated_at IS NULL",
                (sid, rel, did)).fetchone()
            if existing:
                return {"created": False, "relation_id": existing["id"], "superseded": []}
            superseded = []
            if rel in FUNCTIONAL_RELATIONS:
                for old in conn.execute(
                        "SELECT r.id, e.name FROM relations r JOIN entities e ON e.id = r.dst_id WHERE r.src_id=? "
                        "AND r.relation=? AND r.dst_id != ? AND r.invalidated_at IS NULL", (sid, rel, did)).fetchall():
                    conn.execute("UPDATE relations SET invalidated_at=?, invalidated_reason=? WHERE id=?",
                                 (now, f"superseded by newer {rel}", old["id"]))
                    superseded.append(old["name"])
            cur = conn.execute(
                "INSERT INTO relations (src_id, relation, dst_id, fact, source, source_ref, trust, created_at, "
                "valid_from) VALUES (?,?,?,?,?,?,?,?,?)",
                (sid, rel, did, fact or None, prov.kind, prov.ref, prov.trust, now, now))
            return {"created": True, "relation_id": cur.lastrowid, "superseded": superseded}

    def invalidate(self, src: str, relation: str, dst: str, reason: str, *, now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        with self._db() as conn:
            s, d = self._find(conn, *parse_entity(src)), self._find(conn, *parse_entity(dst))
            if s is None or d is None:
                return 0
            return conn.execute(
                "UPDATE relations SET invalidated_at=?, invalidated_reason=? WHERE src_id=? AND relation=? "
                "AND dst_id=? AND invalidated_at IS NULL", (now, reason[:200], s["id"], norm_relation(relation),
                                                            d["id"])).rowcount

    def link_note(self, slug: str, entity: str, prov: Provenance, *, now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        name, etype = parse_entity(entity)
        with self._db() as conn:
            eid = self._upsert(conn, name, etype, prov, now)
            if not conn.execute("SELECT 1 FROM note_links WHERE note_slug=? AND entity_id=? AND invalidated_at IS NULL",
                                (slug, eid)).fetchone():
                conn.execute("INSERT INTO note_links (note_slug, entity_id, created_at) VALUES (?,?,?)",
                             (slug, eid, now))
            return eid

    def rename_note(self, old: str, new: str) -> None:
        with self._db() as conn:
            conn.execute("UPDATE note_links SET note_slug=? WHERE note_slug=? AND invalidated_at IS NULL", (new, old))

    def related(self, raw: str, *, history: int = 5) -> Optional[Dict[str, Any]]:
        """The entity, its currently-valid neighbours (both directions), linked notes, and the most
        recent invalidated relations (temporal history)."""
        name, etype = parse_entity(raw)
        with self._db() as conn:
            ent = self._find(conn, name, etype)
            if ent is None:
                return None
            q = ("SELECT r.*, s.name AS src_name, d.name AS dst_name, d.type AS dst_type, s.type AS src_type "
                 "FROM relations r JOIN entities s ON s.id = r.src_id JOIN entities d ON d.id = r.dst_id "
                 "WHERE (r.src_id = :id OR r.dst_id = :id) ")
            valid = conn.execute(q + "AND r.invalidated_at IS NULL ORDER BY r.valid_from DESC", {"id": ent["id"]})
            past = conn.execute(q + "AND r.invalidated_at IS NOT NULL AND s.name != :f AND d.name != :f "
                                "ORDER BY r.invalidated_at DESC LIMIT :n", {"id": ent["id"], "f": FORGOTTEN, "n": history})
            notes = conn.execute("SELECT DISTINCT note_slug FROM note_links WHERE entity_id=? AND invalidated_at IS NULL",
                                 (ent["id"],)).fetchall()
            return {"entity": dict(ent), "relations": [dict(r) for r in valid], "history": [dict(r) for r in past],
                    "notes": [r["note_slug"] for r in notes]}

    def snapshot(self, limit: int = 200) -> List[Dict[str, Any]]:
        with self._db() as conn:
            rows = conn.execute(
                "SELECT s.name AS src, s.type AS src_type, r.relation, d.name AS dst, d.type AS dst_type, r.trust, "
                "r.valid_from FROM relations r JOIN entities s ON s.id=r.src_id JOIN entities d ON d.id=r.dst_id "
                "WHERE r.invalidated_at IS NULL ORDER BY r.valid_from DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]

    # --- forget ---

    def _purge_entity(self, conn, eid: int, now: float) -> int:
        conn.execute("UPDATE entities SET invalidated_at=COALESCE(invalidated_at, ?), name=?, norm='', "
                     "source_ref=NULL WHERE id=?", (now, FORGOTTEN, eid))
        n = conn.execute("UPDATE relations SET invalidated_at=COALESCE(invalidated_at, ?), invalidated_reason="
                         "'forgotten', fact=NULL, source_ref=NULL WHERE src_id=? OR dst_id=?", (now, eid, eid)).rowcount
        conn.execute("UPDATE note_links SET invalidated_at=COALESCE(invalidated_at, ?) WHERE entity_id=?", (now, eid))
        return n + 1

    def forget_entity(self, raw: str, *, now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        with self._db() as conn:
            rows = conn.execute("SELECT id FROM entities WHERE norm=? AND norm != ''",
                                (norm_name(parse_entity(raw)[0]),)).fetchall()
            return sum(self._purge_entity(conn, r["id"], now) for r in rows)

    def forget_text(self, text: str, *, now: Optional[float] = None) -> int:
        """Purge entities whose name contains *text* and relations whose fact mentions it."""
        now = time.time() if now is None else now
        needle = norm_name(text)
        if not needle:
            return 0
        with self._db() as conn:
            count = sum(self._purge_entity(conn, r["id"], now) for r in conn.execute(
                "SELECT id FROM entities WHERE norm != '' AND (' ' || norm || ' ') LIKE ?",
                (f"% {needle} %",)).fetchall())
            count += conn.execute("UPDATE relations SET invalidated_at=COALESCE(invalidated_at, ?), "
                                  "invalidated_reason='forgotten', fact=NULL WHERE lower(fact) LIKE ?",
                                  (now, f"%{text.lower()}%")).rowcount
            return count

    def forget_note(self, slug: str, *, now: Optional[float] = None) -> int:
        now = time.time() if now is None else now
        with self._db() as conn:
            return conn.execute("UPDATE note_links SET invalidated_at=COALESCE(invalidated_at, ?), "
                                "note_slug='forgotten:' || id WHERE note_slug=?", (now, slug)).rowcount

    # --- tombstones ---

    def add_tombstone(self, kind: str, text: str) -> None:
        terms = _hash_terms(text)
        if not terms:
            return
        with self._db() as conn:
            conn.execute("INSERT INTO tombstones (kind, terms, created_at) VALUES (?,?,?)",
                         (kind, " ".join(terms), time.time()))

    def tombstone_hit(self, text: str) -> Optional[Dict[str, Any]]:
        """The tombstone whose every hashed term occurs in *text*, else None."""
        have = set(_hash_terms(text))
        if not have:
            return None
        with self._db() as conn:
            for row in conn.execute("SELECT * FROM tombstones ORDER BY id").fetchall():
                terms = set(row["terms"].split())
                if terms and terms <= have:
                    return dict(row)
        return None

    def lift_tombstone(self, tomb_id: int) -> None:
        with self._db() as conn:
            conn.execute("DELETE FROM tombstones WHERE id=?", (tomb_id,))
