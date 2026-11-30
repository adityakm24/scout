"""Topic notes and per-session working files: the on-disk layers under the MEMORY.md index.

Layout (all under the profile's ``<scout_home>/memories``, resolved per call):

- ``MEMORY.md`` — the always-loaded INDEX: one ``[note:<slug>] Title`` line per topic note plus a few
  always-relevant facts. Still owned by ``tools.memory_tool_store.MemoryStore`` (caps, locks, drift
  guard, approval gate) and frozen into the system prompt at session start like before.
- ``notes/<slug>.md`` — topic notes, opened on demand with ``memory(action="read", note=...)``.
  A ``key: <json>`` header carries title, provenance and timestamps; appended sections carry their
  own source marker so a trusted note that gains web content is visibly mixed.
- ``work/<session>/<name>.md`` — scratch files for one long task (goal/todo/findings; Manus-style
  external working memory). Never indexed, never pondered.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from agent.memory_provenance import Provenance

logger = logging.getLogger(__name__)

NOTE_LINK_RE = re.compile(r"^\[note:([a-z0-9][a-z0-9-]{0,63})\]")
_SLUG_MAX = 60
_HEADER_END = "---"
# Migration: entries longer than this leave the index for a topic note (index keeps a pointer).
_INLINE_FACT_MAX = 200
_LAYOUT_MARKER = ".index_layout"
_SECTION_MARK_RE = re.compile(r"^<!-- source: (.*?) -->$", re.M)


def memories_dir() -> Path:
    from tools import memory_tool  # get_memory_dir is the one profile-scoped resolver (tests patch it)
    return memory_tool.get_memory_dir()


def notes_dir() -> Path:
    return memories_dir() / "notes"


def work_dir(session_id: Optional[str]) -> Path:
    return memories_dir() / "work" / (slugify(session_id or "") or "no-session")


def _now_iso(ts: Optional[float] = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts if ts is not None else time.time()))


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return slug[:_SLUG_MAX].rstrip("-")


def index_line(slug: str, title: str) -> str:
    title = " ".join((title or slug).split())
    return f"[note:{slug}] {title[:100]}"


def note_slug_of(entry: str) -> Optional[str]:
    m = NOTE_LINK_RE.match(entry or "")
    return m.group(1) if m else None


@dataclass
class Note:
    slug: str
    title: str
    body: str
    meta: Dict[str, Any] = field(default_factory=dict)

    @property
    def provenance(self) -> Provenance:
        return Provenance.from_meta(self.meta)

    @property
    def untrusted(self) -> bool:
        return self.meta.get("trust") == "untrusted"

    def section_sources(self) -> List[str]:
        return _SECTION_MARK_RE.findall(self.body)


def _note_path(slug: str) -> Path:
    return notes_dir() / f"{slug}.md"


def _render(note: Note) -> str:
    meta = {"title": note.title, **note.meta}
    head = "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in meta.items())
    return f"{_HEADER_END}\n{head}\n{_HEADER_END}\n{note.body.strip()}\n"


def _parse(slug: str, raw: str) -> Note:
    meta: Dict[str, Any] = {}
    body = raw
    if raw.startswith(_HEADER_END + "\n"):
        head, sep, rest = raw[len(_HEADER_END) + 1:].partition(f"\n{_HEADER_END}\n")
        if sep:
            body = rest
            for line in head.splitlines():
                key, _, value = line.partition(":")
                if not key.strip():
                    continue
                try:
                    meta[key.strip()] = json.loads(value.strip())
                except ValueError:
                    meta[key.strip()] = value.strip()
    title = str(meta.pop("title", "") or slug)
    return Note(slug=slug, title=title, body=body.strip(), meta=meta)


def read_note(slug: str) -> Optional[Note]:
    path = _note_path(slug)
    try:
        return _parse(slug, path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None


def list_notes() -> List[Note]:
    d = notes_dir()
    if not d.is_dir():
        return []
    notes = []
    for path in sorted(d.glob("*.md")):
        try:
            notes.append(_parse(path.stem, path.read_text(encoding="utf-8-sig")))
        except (OSError, UnicodeDecodeError):
            logger.warning("Unreadable memory note skipped: %s", path)
    return notes


def _save(note: Note) -> Path:
    from scout_constants import mkdir_under_scout_home
    from tools.memory_tool_store import MemoryStore
    from utils import atomic_write_text

    path = _note_path(note.slug)
    mkdir_under_scout_home(path.parent)
    with MemoryStore._file_lock(path):
        atomic_write_text(path, _render(note), tmp_prefix=".note_")
    return path


def write_note(slug: str, title: str, body: str, prov: Provenance, *,
               entities: Optional[List[str]] = None) -> Note:
    """Create or overwrite a note; ``created`` survives an overwrite."""
    existing = read_note(slug)
    meta = {**prov.as_meta(), "created": (existing.meta.get("created") if existing else None) or _now_iso(),
            "updated": _now_iso()}
    if entities:
        meta["entities"] = sorted({e.strip() for e in entities if e and e.strip()})
    note = Note(slug=slug, title=title or (existing.title if existing else slug), body=body.strip(), meta=meta)
    _save(note)
    return note


def update_note(slug: str, text: str, prov: Provenance, *, old_text: Optional[str] = None) -> Optional[Note]:
    """Append *text* as a source-marked section, or (``old_text``) replace that span in place. The
    note's trust only ever moves down: one untrusted section makes the whole note untrusted."""
    note = read_note(slug)
    if note is None:
        return None
    if old_text:
        if old_text not in note.body:
            raise ValueError(f"old_text not found in note '{slug}'")
        note.body = note.body.replace(old_text, text.strip(), 1)
    else:
        note.body = f"{note.body}\n\n<!-- source: {prov.label()} · {_now_iso()[:10]} -->\n{text.strip()}"
    if prov.untrusted and not note.untrusted:
        note.meta.update(trust="untrusted", tainted_by=prov.tainted_by or f"{prov.kind} {prov.ref}".strip())
    note.meta["updated"] = _now_iso()
    _save(note)
    return note


def delete_note(slug: str) -> bool:
    path = _note_path(slug)
    path.with_suffix(".md.lock").unlink(missing_ok=True)  # the lock's name would keep the slug
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False


def scrub_copies(needles: List[str], slug: str = "") -> int:
    """Forget must not survive in side copies: drop ponder snapshots, archived copies of the note,
    and every line naming a needle in backups, archives and working files. Returns files touched."""
    import shutil

    mem = memories_dir()
    touched = 0
    if (mem / ".ponder_backups").is_dir():
        shutil.rmtree(mem / ".ponder_backups", ignore_errors=True)
        touched += 1
    if slug:
        for p in (notes_dir() / ".archive").glob(f"{slug}.*.md"):
            p.unlink(missing_ok=True)
            touched += 1
    low = [n.lower() for n in needles if n]
    if not low:
        return touched
    files = list(mem.glob("*.bak*")) + list((notes_dir() / ".archive").glob("*.md")) + list(mem.glob("work/*/*.md"))
    for p in files:
        try:
            text = p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if not any(n in text.lower() for n in low):
            continue
        kept = [ln for ln in text.splitlines() if not any(n in ln.lower() for n in low)]
        p.write_text("\n".join(kept) + "\n", encoding="utf-8")
        touched += 1
    return touched


def archive_note(slug: str) -> Optional[Path]:
    """Move a pruned note to ``notes/.archive`` (restorable). Forget deletes; pruning archives."""
    from scout_constants import mkdir_under_scout_home

    src = _note_path(slug)
    if not src.exists():
        return None
    dest = mkdir_under_scout_home(notes_dir() / ".archive") / f"{slug}.{int(time.time())}.md"
    src.replace(dest)
    return dest


def remove_matching_lines(slug: str, needle: str) -> bool:
    """Drop every sentence and linked-entity name containing *needle* (case-insensitive); delete the
    note if nothing is left."""
    note = read_note(slug)
    if note is None:
        return False
    low = needle.lower()
    entities = [e for e in note.meta.get("entities") or [] if low not in str(e).lower()]
    if low not in note.body.lower() and low not in note.title.lower() and entities == note.meta.get("entities", []):
        return False
    note.meta["entities"] = entities
    if not entities:
        note.meta.pop("entities", None)
    kept = []
    for ln in note.body.splitlines():  # sentence-level: forgetting one fact keeps its neighbours
        if low in ln.lower():
            ln = " ".join(s for s in re.split(r"(?<=[.!?])\s+", ln) if low not in s.lower()).strip()
            if not ln:
                continue
        kept.append(ln)
    remaining = "\n".join(kept).strip()
    if not _SECTION_MARK_RE.sub("", remaining).strip() or low in note.title.lower():
        delete_note(slug)
        return True
    note.body = remaining
    note.meta["updated"] = _now_iso()
    _save(note)
    return True


def unique_slug(base: str) -> str:
    slug = slugify(base) or "note"
    candidate, n = slug, 2
    while _note_path(candidate).exists():
        candidate = f"{slug[:_SLUG_MAX - 4]}-{n}"
        n += 1
    return candidate


# --- working files (per session) ---

def work_file(session_id: Optional[str], name: Optional[str]) -> Path:
    return work_dir(session_id) / f"{slugify(name or 'todo') or 'todo'}.md"


def write_work_file(session_id: Optional[str], name: Optional[str], content: str, *,
                    old_text: Optional[str] = None, append: bool = False) -> Path:
    from scout_constants import mkdir_under_scout_home
    from utils import atomic_write_text

    path = work_file(session_id, name)
    mkdir_under_scout_home(path.parent)
    current = path.read_text(encoding="utf-8") if path.exists() else ""
    if old_text:
        if old_text not in current:
            raise ValueError(f"old_text not found in {path.name}")
        text = current.replace(old_text, content, 1)
    else:
        text = f"{current.rstrip()}\n{content}\n" if append and current else content
    atomic_write_text(path, text, tmp_prefix=".work_")
    return path


def list_work_files(session_id: Optional[str]) -> List[Path]:
    d = work_dir(session_id)
    return sorted(d.glob("*.md")) if d.is_dir() else []


# --- one-time migration: flat MEMORY.md -> index + topic notes ---

def ensure_index_layout(store: Any) -> Optional[Dict[str, Any]]:
    """Move long MEMORY.md entries into topic notes, leaving an index pointer for each. Runs once per
    profile (marker file), before the session's prompt snapshot is taken, under the MEMORY.md lock.
    Non-destructive: the original file is copied to ``MEMORY.md.pre-index.bak`` first, short entries
    stay verbatim, and a file with external drift is left untouched (retried next load)."""
    mem_dir = memories_dir()
    marker = mem_dir / _LAYOUT_MARKER
    if marker.exists():
        return None
    path = mem_dir / "MEMORY.md"
    from scout_constants import mkdir_under_scout_home
    from tools.memory_tool_store import ENTRY_DELIMITER, MemoryStore
    from utils import atomic_write_text

    mkdir_under_scout_home(mem_dir)
    with MemoryStore._file_lock(path):
        raw, ok = MemoryStore._read_raw_checked(path)
        if not ok:
            return None
        entries = MemoryStore._parse_entries(raw)
        # Same drift rule as MemoryStore._detect_external_drift: no tool-written entry is longer
        # than the whole-file cap, so such a file came from an external writer — leave it alone.
        limit = store._char_limit("memory")
        if raw.strip() and (raw.strip() != ENTRY_DELIMITER.join(entries) or max(map(len, entries)) > limit):
            logger.warning("MEMORY.md has external drift; index migration postponed")
            return None
        moved = []
        if any(len(e) > _INLINE_FACT_MAX and not note_slug_of(e) for e in entries):
            backup = mem_dir / "MEMORY.md.pre-index.bak"
            if backup.exists():
                backup = mem_dir / f"MEMORY.md.pre-index.{int(time.time())}.bak"
            backup.write_text(raw, encoding="utf-8")
            prov = Provenance(kind="migration", ref="MEMORY.md")
            new_entries = []
            for entry in entries:
                if len(entry) <= _INLINE_FACT_MAX or note_slug_of(entry):
                    new_entries.append(entry)
                    continue
                title = re.split(r"(?<=[.!?:;])\s", entry, maxsplit=1)[0][:80].rstrip(" .:;")
                slug = unique_slug(" ".join(title.split()[:6]))
                write_note(slug, title, entry, prov)
                new_entries.append(index_line(slug, title))
                moved.append(slug)
            atomic_write_text(path, ENTRY_DELIMITER.join(new_entries), tmp_prefix=".mem_")
        marker.write_text("1\n", encoding="utf-8")
    if moved:
        logger.info("Memory index migration moved %d entr%s into topic notes", len(moved),
                    "y" if len(moved) == 1 else "ies")
    return {"moved": moved}
