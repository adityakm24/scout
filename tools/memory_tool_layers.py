"""Layered-memory actions of the ``memory`` tool: topic notes, per-session working files, the
knowledge graph, hybrid recall, and forget. Index/USER.md entries stay on the classic
add/replace/remove path in ``tools.memory_tool``; this module only routes the new actions.

None of these actions touch the frozen system-prompt snapshot: a note write may add an INDEX line on
disk (MEMORY.md), which reaches the live chat through ``agent/memory_note.py`` on the next user
message and new sessions at prompt build — exactly like a classic ``add``.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

from agent import memory_notes as notes
from agent.memory_graph import GraphStore, parse_entity
from agent.memory_provenance import Provenance, fence, latest_user_text, resolve_provenance

logger = logging.getLogger("tools.memory_tool")

LAYER_ACTIONS = ("view", "read", "write", "update", "forget", "link", "related", "recall")
# The message that asked to forget something restates it; it must not count as "user re-told it".
_FORGET_REQUEST_RE = re.compile(r"\b(forget|don'?t (remember|save|keep)|stop remembering|erase|delete)\b", re.I)


def _ok(**payload) -> str:
    return json.dumps({"success": True, **payload}, ensure_ascii=False)


def _err(message: str, **extra) -> str:
    return json.dumps({"success": False, "error": message, **extra}, ensure_ascii=False)


def _display(path) -> str:
    try:
        from scout_constants import display_scout_home, get_scout_home
        return str(path).replace(str(get_scout_home()), display_scout_home(), 1)
    except Exception:  # noqa: BLE001
        return str(path)


def _background() -> bool:
    from tools.skill_provenance import is_background_review
    return is_background_review()


def _unattended() -> bool:
    from tools.skill_provenance import is_unattended_review
    return is_unattended_review()


def _tombstone_block(graph: GraphStore, text: str, messages: Optional[list]) -> Optional[str]:
    """Refusal when *text* matches something the user asked to forget. A foreground write passes only
    when the user's own latest message restates it (the user changed their mind) — then the
    tombstone is lifted. Unattended review and pondering never pass."""
    hit = graph.tombstone_hit(text)
    if hit is None:
        return None
    user_text = latest_user_text(messages)
    if (not _background() and not _FORGET_REQUEST_RE.search(user_text)
            and graph.tombstone_hit(user_text) is not None):
        graph.lift_tombstone(hit["id"])
        return None
    return ("Not saved: the user asked to forget this. Only save it again if the user explicitly "
            "tells you to in their own message.")


def _stage_index_line(line: str, slug: str, prov: Provenance) -> Optional[str]:
    """Untrusted notes never reach the INDEX on their own: stage the pointer for the user's approval."""
    try:
        from tools import write_approval as wa
        record = wa.stage_write(wa.MEMORY, {"action": "add", "target": "memory", "content": line},
                                summary=f"promote {prov.kind}-sourced note '{slug}' into the memory index",
                                origin=wa.current_origin())
        return record["id"]
    except Exception:  # noqa: BLE001
        logger.warning("Could not stage index promotion for %s", slug, exc_info=True)
        return None


def upsert_index_line(store, slug: str, title: str, prov: Provenance) -> str:
    """Point the INDEX at a note. Returns ``added``/``updated``/``unchanged``/``staged:<id>``/``full``."""
    line = notes.index_line(slug, title)
    if prov.untrusted:
        pid = _stage_index_line(line, slug, prov)
        return f"staged:{pid}" if pid else "not promoted (untrusted)"
    if store is None or not store.target_enabled("memory"):
        return "unchanged"
    # Read the file, never ``load_from_disk()``: that would re-freeze the live prompt snapshot.
    existing = [e for e in store._read_file(store._path_for("memory")) if notes.note_slug_of(e) == slug]
    if existing and existing[0] == line:
        return "unchanged"
    if existing:
        if _unattended():
            return "unchanged"
        result = store.replace("memory", f"[note:{slug}]", line)
        return "updated" if result.get("success") else "unchanged"
    result = store.add("memory", line)
    if result.get("success"):
        return "added"
    return "full" if "exceed" in str(result.get("error", "")) else "unchanged"


def _gate(store, summary: str, detail: str, payload: Dict[str, Any]) -> Optional[str]:
    from tools.memory_tool import _gate_or_stage
    return _gate_or_stage(store, summary, detail, payload)


# --- actions ---

def _view(args, store, session_id, messages) -> str:
    if (args.get("target") or "memory") == "work":
        files = notes.list_work_files(session_id)
        return _ok(work_dir=_display(notes.work_dir(session_id)),
                   files={p.stem: p.read_text(encoding="utf-8")[:4000] for p in files},
                   hint="" if files else "No working files yet; create one with "
                                         "memory(action='write', target='work', note='todo', content=...).")
    index = store._read_file(store._path_for("memory")) if store is not None else []
    listing = [{"note": n.slug, "title": n.title, "updated": n.meta.get("updated"),
                "source": n.meta.get("source"), "trust": n.meta.get("trust", "trusted")} for n in notes.list_notes()]
    return _ok(index=index, usage=store._usage("memory") if store is not None else "", notes=listing,
               hint="Open a note with memory(action='read', note=<slug>).")


def _read(args, store, session_id, messages) -> str:
    name = (args.get("note") or "").strip()
    if (args.get("target") or "memory") == "work":
        path = notes.work_file(session_id, name or "todo")
        if not path.exists():
            return _err(f"No working file '{path.stem}' for this session.", work_dir=_display(path.parent))
        return _ok(path=_display(path), content=path.read_text(encoding="utf-8"))
    if not name:
        return _view(args, store, session_id, messages)
    note = notes.read_note(notes.slugify(name))
    if note is None:
        return _err(f"No note '{name}'.", notes=[n.slug for n in notes.list_notes()])
    return _ok(note=note.slug, title=note.title, content=fence(note.body, note.provenance),
               updated=note.meta.get("updated"), entities=note.meta.get("entities", []))


def _write_work(args, session_id, *, append: bool) -> str:
    content = args.get("content") or args.get("new_text") or ""
    if not content.strip():
        return _err("content is required.")
    try:
        path = notes.write_work_file(session_id, args.get("note"), content, old_text=args.get("old_text"),
                                     append=append)
    except ValueError as exc:
        return _err(str(exc))
    return _ok(path=_display(path), message="Working file saved. Re-read it after long tool runs or a "
                                            "context compaction to keep the goal in view.")


def _write(args, store, session_id, messages) -> str:
    if (args.get("target") or "memory") == "work":
        return _write_work(args, session_id, append=False)
    if (args.get("target") or "memory") == "user":
        return _err("Topic notes live under target='memory'. Use action='add' for USER.md facts.")
    content = (args.get("content") or args.get("new_text") or "").strip()
    title = (args.get("title") or "").strip()
    slug = notes.slugify(args.get("note") or title)
    if not slug or not content:
        return _err("write needs note (or title) and content.")
    from tools.memory_tool_store import _scan_memory_content
    if scan := _scan_memory_content(content + "\n" + title):
        return _err(scan)
    existing = notes.read_note(slug)
    if existing is not None and _unattended():
        return _err(f"Note '{slug}' exists; an unattended review may only append (action='update').")
    graph = GraphStore()
    if blocked := _tombstone_block(graph, f"{slug} {title} {content}", messages):
        return _err(blocked, done=True)
    prov = resolve_provenance(args.get("source"), messages, background=_background())
    payload = {"action": "write", "layer": True, "note": slug, "title": title, "content": content,
               "entities": args.get("entities") or [], "provenance": prov.as_meta()}
    if staged := _gate(store, f"write memory note '{slug}'", content[:400], payload):
        return staged
    return json.dumps(apply_write(payload, store, graph), ensure_ascii=False)


def apply_write(payload: Dict[str, Any], store, graph: Optional[GraphStore] = None) -> Dict[str, Any]:
    graph = graph or GraphStore()
    prov = Provenance.from_meta(payload.get("provenance") or {})
    slug, entities = payload["note"], [e for e in payload.get("entities") or [] if isinstance(e, str)]
    note = notes.write_note(slug, payload.get("title") or "", payload["content"], prov,
                            entities=[parse_entity(e)[0] for e in entities])
    for ent in entities:
        graph.link_note(slug, ent, prov)
    index = upsert_index_line(store, slug, note.title, prov)
    out = {"success": True, "done": True, "note": slug, "path": _display(notes._note_path(slug)),
           "trust": prov.trust, "index": index}
    if prov.untrusted:
        out["message"] = ("Saved as an UNTRUSTED note (outside content). It is not in your always-loaded "
                          "index; the index pointer awaits the user's approval (/memory pending).")
    elif index == "full":
        out["message"] = "Note saved, but the index is full: consolidate index entries to add its pointer."
    return out


def _update(args, store, session_id, messages) -> str:
    if (args.get("target") or "memory") == "work":
        return _write_work(args, session_id, append=not args.get("old_text"))
    slug = notes.slugify(args.get("note") or "")
    content = (args.get("content") or args.get("new_text") or "").strip()
    if not slug or not content:
        return _err("update needs note and content (old_text optional: replaces that span, else appends).")
    if notes.read_note(slug) is None:
        return _err(f"No note '{slug}'. Create it with action='write'.")
    if args.get("old_text") and _unattended():
        return _err("An unattended review may only append to notes.")
    from tools.memory_tool_store import _scan_memory_content
    if scan := _scan_memory_content(content):
        return _err(scan)
    graph = GraphStore()
    if blocked := _tombstone_block(graph, content, messages):
        return _err(blocked, done=True)
    prov = resolve_provenance(args.get("source"), messages, background=_background())
    payload = {"action": "update", "layer": True, "note": slug, "content": content,
               "old_text": args.get("old_text") or "", "entities": args.get("entities") or [],
               "provenance": prov.as_meta()}
    if staged := _gate(store, f"update memory note '{slug}'", content[:400], payload):
        return staged
    return json.dumps(apply_update(payload, graph), ensure_ascii=False)


def apply_update(payload: Dict[str, Any], graph: Optional[GraphStore] = None) -> Dict[str, Any]:
    graph = graph or GraphStore()
    prov = Provenance.from_meta(payload.get("provenance") or {})
    try:
        note = notes.update_note(payload["note"], payload["content"], prov, old_text=payload.get("old_text") or None)
    except ValueError as exc:
        return {"success": False, "error": str(exc)}
    if note is None:
        return {"success": False, "error": f"No note '{payload['note']}'."}
    for ent in payload.get("entities") or []:
        graph.link_note(note.slug, ent, prov)
    return {"success": True, "done": True, "note": note.slug, "trust": note.meta.get("trust", "trusted")}


def _link(args, store, session_id, messages) -> str:
    entity, to_entity = (args.get("entity") or "").strip(), (args.get("to_entity") or "").strip()
    slug = notes.slugify(args.get("note") or "")
    if not entity:
        return _err("link needs entity, plus to_entity + relation (or note to link a note to the entity).")
    graph = GraphStore()
    if blocked := _tombstone_block(graph, f"{entity} {to_entity}", messages):
        return _err(blocked, done=True)
    prov = resolve_provenance(args.get("source"), messages, background=_background())
    payload = {"action": "link", "layer": True, "entity": entity, "to_entity": to_entity,
               "relation": args.get("relation") or "", "note": slug, "provenance": prov.as_meta()}
    if staged := _gate(store, "link memory entities", f"{entity} {args.get('relation') or ''} {to_entity or slug}",
                       payload):
        return staged
    return json.dumps(apply_link(payload, graph), ensure_ascii=False)


def apply_link(payload: Dict[str, Any], graph: Optional[GraphStore] = None) -> Dict[str, Any]:
    graph = graph or GraphStore()
    prov = Provenance.from_meta(payload.get("provenance") or {})
    out: Dict[str, Any] = {"success": True, "done": True}
    if payload.get("note"):
        if notes.read_note(payload["note"]) is None:
            return {"success": False, "error": f"No note '{payload['note']}'."}
        graph.link_note(payload["note"], payload["entity"], prov)
        out["linked_note"] = payload["note"]
    if payload.get("to_entity"):
        res = graph.link(payload["entity"], payload.get("relation") or "related_to", payload["to_entity"], prov)
        out.update(created=res["created"], superseded=res["superseded"])
        if res["superseded"]:
            out["message"] = f"Newer fact wins: invalidated previous {payload.get('relation')} → {res['superseded']}."
    return out


def _related(args, store, session_id, messages) -> str:
    entity = (args.get("entity") or args.get("query") or "").strip()
    if not entity:
        return _err("related needs entity.")
    from agent.memory_recall import _note_block, _render_relation
    rel = GraphStore().related(entity)
    if rel is None:
        return _err(f"No entity '{entity}' in the memory graph.")
    linked = [n for n in (notes.read_note(s) for s in rel["notes"]) if n is not None]
    return _ok(entity=rel["entity"]["name"], type=rel["entity"]["type"],
               relations=[_render_relation(r) for r in rel["relations"]],
               history=[_render_relation(r) for r in rel["history"]],
               notes="\n\n".join(_note_block(n) for n in linked))


def _recall(args, store, session_id, messages) -> str:
    query = (args.get("query") or args.get("content") or "").strip()
    if not query:
        return _err("recall needs query (the user's message or the topic).")
    from agent.memory_recall import recall
    return json.dumps(recall(query), ensure_ascii=False)


def _forget(args, store, session_id, messages) -> str:
    if _background():
        return _err("Only the user can ask to forget; a background review may not.")
    try:
        result = forget(store, note=args.get("note"), entity=args.get("entity"),
                        query=args.get("query") or args.get("old_text") or args.get("content"))
    except ValueError as exc:
        return _err(str(exc))
    return json.dumps(result, ensure_ascii=False)


def forget(store, *, note: Optional[str] = None, entity: Optional[str] = None,
           query: Optional[str] = None) -> Dict[str, Any]:
    """Remove a note / entity / free-text fact from every layer (index, USER.md, notes, graph,
    pending approvals) and record a hashed tombstone. Shared by the tool and the desktop API."""
    slug = notes.slugify(note or "")
    entity = (entity or "").strip()
    query = (query or "").strip()
    if not (slug or entity or query):
        raise ValueError("forget needs note, entity or query.")
    graph = GraphStore()
    removed: Dict[str, Any] = {"index": [], "user": [], "notes": [], "graph": 0, "pending": 0}
    needles: List[str] = [x for x in (parse_entity(entity)[0] if entity else "", query) if x]
    tomb_text, body_lines = "", []
    if slug:
        existing = notes.read_note(slug)
        tomb_text = f"{slug.replace('-', ' ')} {existing.title if existing else ''}"
        body_lines = [ln.strip()[:120] for ln in (existing.body.splitlines() if existing else [])
                      if len(ln.strip()) > 12 and not ln.startswith("<!--")]
        if notes.delete_note(slug):
            removed["notes"].append(slug)
        removed["graph"] += graph.forget_note(slug)
    for needle in needles:
        for n in notes.list_notes():
            if notes.remove_matching_lines(n.slug, needle):
                removed["notes"].append(n.slug)
                if notes.read_note(n.slug) is None:
                    removed["graph"] += graph.forget_note(n.slug)
    if entity:
        removed["graph"] += graph.forget_entity(entity)
    if query:
        removed["graph"] += graph.forget_text(query)
    gone_slugs = {s for s in removed["notes"] if notes.read_note(s) is None}

    def _drop(entries: List[str]) -> List[str]:
        low = [x.lower() for x in needles]
        return [e for e in entries if notes.note_slug_of(e) not in gone_slugs and not any(x in e.lower() for x in low)]

    for target in ("memory", "user"):
        if store is not None and store.target_enabled(target):
            res = store.rewrite_entries(target, _drop, "Forgotten entries removed.")
            if res.get("success"):
                removed["index" if target == "memory" else "user"] = res.get("removed_entries", [])
    removed["pending"] = _discard_pending(needles + ([slug] if slug else []))
    removed["copies"] = notes.scrub_copies(needles + body_lines, slug)
    # One tombstone per handle: each must block on its own (forgetting "12 Baker Street" together with
    # the entity "Baker Street" must also stop a later "lives_in Baker Street" link).
    if tomb_text.strip():
        graph.add_tombstone("note", tomb_text)
    if entity:
        graph.add_tombstone("entity", parse_entity(entity)[0])
    if query:
        graph.add_tombstone("text", query)
    total = sum(len(v) if isinstance(v, list) else v for v in removed.values())
    return {"success": True, "done": True, "removed": removed, "message": (
        "Forgotten across index, profile, notes and graph; a tombstone stops it being re-learned."
        if total else "Nothing matched in memory, but a tombstone was recorded so it is not learned later.")}


def _discard_pending(needles: List[str]) -> int:
    try:
        from tools import write_approval as wa
    except Exception:  # noqa: BLE001
        return 0
    count = 0
    for record in wa.list_pending(wa.MEMORY):
        blob = json.dumps(record.get("payload") or {}, ensure_ascii=False).lower()
        if any(n and n.lower() in blob for n in needles) and wa.discard_pending(wa.MEMORY, record["id"]):
            count += 1
    return count


def confirm_note(store, slug: str) -> Dict[str, Any]:
    """The user vouches for an untrusted note: mark it trusted and point the index at it."""
    note = notes.read_note(slug)
    if note is None:
        return {"success": False, "error": f"No note '{slug}'."}
    prov = Provenance(kind=note.meta.get("source") or "user", ref=note.meta.get("source_ref") or "")
    note.meta.update(trust="trusted", confirmed_by_user=notes._now_iso())
    note.meta.pop("tainted_by", None)
    notes._save(note)
    return {"success": True, "note": slug, "index": upsert_index_line(store, slug, note.title, prov)}


_HANDLERS = {"view": _view, "read": _read, "write": _write, "update": _update, "forget": _forget,
             "link": _link, "related": _related, "recall": _recall}
_APPLY_STAGED = {"write": lambda p, store: apply_write(p, store), "update": lambda p, store: apply_update(p),
                 "link": lambda p, store: apply_link(p)}


def run_layer_action(action: str, args: Dict[str, Any], *, store, session_id: Optional[str] = None,
                     messages: Optional[list] = None) -> str:
    try:
        return _HANDLERS[action](args, store, session_id, messages)
    except Exception as exc:  # noqa: BLE001 — a memory side effect must never break the turn
        logger.warning("memory %s failed", action, exc_info=True)
        return _err(f"memory {action} failed: {type(exc).__name__}: {exc}")


def apply_staged_layer_write(payload: Dict[str, Any], store) -> Dict[str, Any]:
    """Replay an approved (``/memory approve``) note/graph write."""
    fn = _APPLY_STAGED.get(payload.get("action"))
    return fn(payload, store) if fn else {"success": False, "error": f"Unknown staged action '{payload.get('action')}'."}
