"""Layered-memory routes for the desktop agent panel (Persona tab): overview, topic notes,
forget, confirm, and the "about you" profile facts.

Profile-scoped exactly like ``/api/memory/files`` in ``ops.py`` (``?profile=``, every write
behind ``destructive_profile``). Forget and confirm run the SAME code as the memory tool
(``tools.memory_tool_layers``): every layer plus a tombstone. Open chats keep the prompt
snapshot they started with; ``agent/memory_note.py`` tells them about index/profile changes on
their next message.
"""

from __future__ import annotations

import hashlib
import re
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from scout_backend.web_routers._common import config_scoped_to_thread, destructive_profile

router = APIRouter()

_SOURCE_MAP = {"pondering": "ponder", "web": "web", "email": "email", "tool": "tool"}
_TYPE_MAP = {"person": "person", "place": "place", "account": "account", "project": "project",
             "preference": "preference"}
_LABEL_RE = re.compile(r"^([A-Za-z][\w '&/-]{0,39}):\s+(.+)$", re.S)


class NoteWrite(BaseModel):
    body: str


class MemoryRef(BaseModel):
    kind: str
    id: str


class AboutYouFact(BaseModel):
    label: str = ""
    value: str


class AboutYouWrite(BaseModel):
    facts: List[AboutYouFact]


def _iso(ts: Optional[float]) -> Optional[str]:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts)) if ts else None


def _fact_id(entry: str) -> str:
    return hashlib.sha1(entry.encode("utf-8")).hexdigest()[:12]


def _source_of(meta: Dict[str, Any]) -> tuple:
    """(source, source_ref): a note tainted by outside content reports that content as its source."""
    kind, ref = str(meta.get("source") or "user"), meta.get("source_ref") or None
    tainted = str(meta.get("tainted_by") or "")
    if kind in ("user", "agent", "migration") and tainted:
        t_kind, _, t_ref = tainted.partition(" ")
        return _SOURCE_MAP.get(t_kind, "tool"), t_ref or None
    return _SOURCE_MAP.get(kind, "user"), ref


def _note_out(note, *, body: bool = False) -> Dict[str, Any]:
    from agent.memory_notes import notes_dir
    source, ref = _source_of(note.meta)
    path = notes_dir() / f"{note.slug}.md"
    first = next((ln.strip() for ln in note.body.splitlines() if ln.strip() and not ln.startswith("<!--")), "")
    out = {"id": note.slug, "title": note.title, "source": source, "source_ref": ref, "untrusted": note.untrusted,
           "updated_at": note.meta.get("updated") or _iso(path.stat().st_mtime if path.exists() else None)}
    out.update({"body": note.body} if body else {"summary": first[:160]})
    return out


INDEX_PREFIX = "index:"


def _index_facts(store) -> List[Dict[str, Any]]:
    """The always-loaded INDEX's own facts (every line that is not a ``[note:…]`` pointer). Short
    memories stay here rather than becoming topic notes, so they are listed as notes too — without
    them the panel showed an empty memory over a full index."""
    from agent.memory_notes import NOTE_LINK_RE
    out = []
    for entry in store._read_file(store._path_for("memory")):
        text = entry.strip()
        if not text or NOTE_LINK_RE.match(text):
            continue
        first, _, rest = text.partition("\n")
        out.append({"id": INDEX_PREFIX + _fact_id(entry), "title": first.lstrip("# ").strip()[:160],
                    "summary": rest.strip()[:160], "source": "user", "source_ref": None, "untrusted": False,
                    "updated_at": None, "_entry": entry})
    return out


def _index_entry(store, note_id: str) -> Optional[str]:
    fid = note_id[len(INDEX_PREFIX):]
    return next((e for e in store._read_file(store._path_for("memory")) if _fact_id(e) == fid), None)


def _split_fact(entry: str) -> Dict[str, str]:
    m = _LABEL_RE.match(entry.strip())
    return {"label": m.group(1).strip(), "value": m.group(2).strip()} if m else {"label": "", "value": entry.strip()}


def _about_you(store) -> List[Dict[str, Any]]:
    from tools import write_approval as wa
    facts = [{"id": _fact_id(e), **_split_fact(e), "source": "user", "untrusted": False}
             for e in store._read_file(store._path_for("user"))]
    for rec in wa.list_pending(wa.MEMORY):  # outside-content facts awaiting the user's approval
        p = rec.get("payload") or {}
        if p.get("action") == "add" and p.get("target") == "user" and p.get("content"):
            facts.append({"id": f"pending:{rec['id']}", **_split_fact(p["content"]), "source": "web",
                          "untrusted": True})
    return facts


def _store():
    from tools.memory_tool import load_on_disk_store
    return load_on_disk_store()


@router.get("/api/memory/overview")
async def memory_overview(profile: Optional[str] = None):
    def _run():
        from agent.memory_graph import GraphStore
        from agent.memory_notes import list_notes
        from agent.ponder_schedule import ponder_status
        from tools.memory_tool_store import ENTRY_DELIMITER
        store = _store()
        index = store._read_file(store._path_for("memory"))
        notes = sorted(list_notes(), key=lambda n: str(n.meta.get("updated") or ""), reverse=True)
        entities = [{"id": str(e["id"]), "name": e["name"], "type": _TYPE_MAP.get(e["type"], "other"),
                     "relations": int(e.get("relation_count") or 0)} for e in GraphStore().valid_entities()]
        status = ponder_status()
        return {"index": {"used": len(ENTRY_DELIMITER.join(index)), "limit": store.memory_char_limit},
                "notes": [_note_out(n) for n in notes]
                + [{k: v for k, v in f.items() if k != "_entry"} for f in _index_facts(store)],
                "entities": entities, "about_you": _about_you(store),
                "ponder": {k: status[k] for k in ("enabled", "last_run_at", "last_summary", "runs_today",
                                                  "max_per_day")}}
    return await config_scoped_to_thread(profile, _run)


@router.get("/api/memory/notes/{note_id}")
async def get_memory_note(note_id: str, profile: Optional[str] = None):
    def _run():
        from agent.memory_notes import read_note, slugify
        if note_id.startswith(INDEX_PREFIX):
            entry = _index_entry(_store(), note_id)
            if entry is None:
                raise HTTPException(status_code=404, detail="no such note")
            first = entry.strip().partition("\n")[0].lstrip("# ").strip()
            return {"id": note_id, "title": first[:160], "body": entry.strip(), "source": "user",
                    "source_ref": None, "untrusted": False, "updated_at": None}
        note = read_note(slugify(note_id))
        if note is None:
            raise HTTPException(status_code=404, detail="no such note")
        return _note_out(note, body=True)
    return await config_scoped_to_thread(profile, _run)


@router.put("/api/memory/notes/{note_id}")
async def put_memory_note(note_id: str, body: NoteWrite, profile: Optional[str] = None):
    """The user's own edit: written as user-sourced, trusted content (title kept)."""
    profile = destructive_profile(profile, "PUT /api/memory/notes/{id}")

    def _run():
        from agent.memory_notes import read_note, slugify
        from agent.memory_provenance import Provenance
        from tools.memory_tool_layers import apply_write
        from tools.memory_tool_store import _scan_memory_content
        if note_id.startswith(INDEX_PREFIX):
            return _put_index_entry(note_id, body.body)
        slug = slugify(note_id)
        if not slug or not body.body.strip():
            raise HTTPException(status_code=400, detail="note id and body are required")
        if scan := _scan_memory_content(body.body):
            raise HTTPException(status_code=400, detail=scan)
        existing = read_note(slug)
        apply_write({"note": slug, "title": existing.title if existing else note_id, "content": body.body,
                     "entities": (existing.meta.get("entities") if existing else None) or [],
                     "provenance": Provenance(kind="user", ref="desktop").as_meta()}, _store())
        return _note_out(read_note(slug), body=True)
    return await config_scoped_to_thread(profile, _run)


def _put_index_entry(note_id: str, text: str) -> Dict[str, Any]:
    """The user's edit of one INDEX line, in place (order kept, same char cap and safety scan)."""
    store = _store()
    entry = _index_entry(store, note_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="no such note")
    new = text.strip()
    if not new:
        raise HTTPException(status_code=400, detail="body is required")
    result = store.rewrite_entries("memory", lambda entries: [new if e == entry else e for e in entries],
                                   message="Memory entry edited.")
    if isinstance(result, dict) and result.get("success") is False:
        raise HTTPException(status_code=400, detail=result.get("error") or "could not save")
    first = new.partition("\n")[0].lstrip("# ").strip()
    return {"id": INDEX_PREFIX + _fact_id(new), "title": first[:160], "body": new, "source": "user",
            "source_ref": None, "untrusted": False, "updated_at": None}


def _fact_entry(store, fact_id: str) -> Optional[str]:
    for target in ("user", "memory"):
        for entry in store._read_file(store._path_for(target)):
            if _fact_id(entry) == fact_id:
                return entry
    return None


@router.post("/api/memory/forget")
async def forget_memory(body: MemoryRef, profile: Optional[str] = None):
    profile = destructive_profile(profile, "POST /api/memory/forget")

    def _run():
        from agent.memory_graph import GraphStore
        from tools import write_approval as wa
        from tools.memory_tool_layers import forget
        store = _store()
        if body.kind == "note" and body.id.startswith(INDEX_PREFIX):
            entry = _index_entry(store, body.id)
            if entry is None:
                raise HTTPException(status_code=404, detail="no such note")
            forget(store, query=entry)
        elif body.kind == "note":
            forget(store, note=body.id)
        elif body.kind == "entity":
            ent = next((e for e in GraphStore().valid_entities() if str(e["id"]) == body.id), None)
            if ent is None:
                raise HTTPException(status_code=404, detail="no such entity")
            forget(store, entity=ent["name"])
        elif body.kind == "fact" and body.id.startswith("pending:"):
            rec = wa.get_pending(wa.MEMORY, body.id.split(":", 1)[1])
            if rec is None:
                raise HTTPException(status_code=404, detail="no such fact")
            forget(store, query=(rec.get("payload") or {}).get("content") or "")
        elif body.kind == "fact":
            entry = _fact_entry(store, body.id)
            if entry is None:
                raise HTTPException(status_code=404, detail="no such fact")
            forget(store, query=entry)
        else:
            raise HTTPException(status_code=400, detail="kind must be note, entity or fact")
        return {"ok": True}
    return await config_scoped_to_thread(profile, _run)


@router.post("/api/memory/confirm")
async def confirm_memory(body: MemoryRef, profile: Optional[str] = None):
    """The user vouches for outside-sourced memory: a note becomes trusted and gets its index
    pointer; a pending fact is applied (the approval the agent could not give itself)."""
    profile = destructive_profile(profile, "POST /api/memory/confirm")

    def _run():
        from tools import write_approval as wa
        from tools.memory_tool import apply_memory_pending
        from tools.memory_tool_layers import confirm_note
        store = _store()
        if body.kind == "note":
            res = confirm_note(store, body.id)
            # The index pointer staged when the note was written is now redundant.
            for rec in wa.list_pending(wa.MEMORY):
                if f"[note:{body.id}]" in str((rec.get("payload") or {}).get("content") or ""):
                    wa.discard_pending(wa.MEMORY, rec["id"])
        elif body.kind == "fact" and body.id.startswith("pending:"):
            pid = body.id.split(":", 1)[1]
            rec = wa.get_pending(wa.MEMORY, pid)
            if rec is None:
                raise HTTPException(status_code=404, detail="no such fact")
            res = apply_memory_pending(rec.get("payload") or {}, store)
            if res.get("success"):
                wa.discard_pending(wa.MEMORY, pid)
        elif body.kind == "fact":
            res = {"success": _fact_entry(store, body.id) is not None, "error": "no such fact"}
        else:
            raise HTTPException(status_code=400, detail="kind must be note or fact")
        if not res.get("success"):
            raise HTTPException(status_code=404 if "No " in str(res.get("error")) or "no such" in str(
                res.get("error")) else 400, detail=str(res.get("error") or "confirm failed"))
        return {"ok": True}
    return await config_scoped_to_thread(profile, _run)


@router.put("/api/memory/about-you")
async def put_about_you(body: AboutYouWrite, profile: Optional[str] = None):
    profile = destructive_profile(profile, "PUT /api/memory/about-you")

    def _run():
        from tools.memory_tool_store import ENTRY_DELIMITER
        entries = []
        for fact in body.facts:
            label, value = " ".join(fact.label.split()), fact.value.strip()
            if value:
                entries.append(f"{label}: {value}" if label else value)
        if any(ENTRY_DELIMITER.strip() in e.splitlines() for e in entries):
            raise HTTPException(status_code=400, detail="a fact cannot contain a line with only §")
        store = _store()
        res = store.rewrite_entries("user", lambda _old: entries, "Profile facts saved.")
        if not res.get("success"):
            raise HTTPException(status_code=400, detail=str(res.get("error")))
        return _about_you(store)
    return await config_scoped_to_thread(profile, _run)
