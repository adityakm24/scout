"""Turn taint: whether the current turn has outside content in its context.

A turn is tainted once text the user did not write reaches the model: a tool result whose
tool DECLARES untrusted output (``tools/tool_risk.py``; the terminal's Gmail read included), or a
user-role row that another bot authored (a Bot Mode DM, or a group-chat round carrying a peer's
lines). The user's own messages stay trusted. Taint lasts until the next user turn, like memory
provenance (``agent/memory_provenance.py``, which reads the same helpers from the message list).

The approval gate reads it (``agent/nemoclaw_guardrails.py::_approval_directive``): on a tainted
turn, a tool declaring ``persistent`` effects, or an ``external`` call whose declared destination
(URL, domain, recipient) was TAKEN FROM the outside content (it appears there and not in the user's
own words), needs the card. A destination neither side mentions (the store a shopping question
implies) does not ask, and clean turns are never asked anything new.
"""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from typing import Any, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import urlsplit

# untrusted_kind -> the provenance kind memory records.
_PROVENANCE_KIND = {"web": "web", "search": "web", "browser": "web", "email": "email"}

# Bot Mode envelopes (Desktop group-round-prompt.ts, gateway/hosted_room_discussion.py, bot_mode_dm.py).
_ROOM_HEADER_RE = re.compile(r'^\[(?:Group chat|Discussion): "')
_ROOM_LINE_RE = re.compile(r"^  ([^:\n]{1,120}?): ")
_ENVELOPE_TAG_RE = re.compile(r"</?untrusted_tool_result\b[^>]*>")
_DM_STAMP_RE = re.compile(r"^Message from 🤖 (.+?) \(@[A-Za-z0-9_-]+\): ")


def taint_kind(tool_name: Optional[str], args: Optional[Mapping[str, Any]] = None) -> Optional[str]:
    """``web`` / ``email`` / ``tool`` when the call brings outside content into context, else None."""
    from agent.untrusted_content import untrusted_kind

    kind = untrusted_kind(tool_name, args)
    return None if kind is None else _PROVENANCE_KIND.get(kind, "tool")


def _text(content: Any) -> str:
    if isinstance(content, list):
        return "\n".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
    return str(content or "")


def peer_origin(content: Any, turn_author: Optional[Mapping[str, Any]] = None) -> Optional[str]:
    """The other bot behind a user-role row, or None when the user wrote it. A group round counts
    when any line in it is a teammate's (not ``(user)``, not this bot's own ``(you)``)."""
    if isinstance(turn_author, Mapping) and turn_author.get("is_bot"):
        return str(turn_author.get("name") or "another bot")
    text = _text(content)
    if m := _DM_STAMP_RE.match(text):
        return m.group(1)
    if not _ROOM_HEADER_RE.match(text):
        return None
    for line in text.splitlines():
        m = _ROOM_LINE_RE.match(line)
        if not m or m.group(1).startswith("…"):
            continue
        speaker = m.group(1).strip()
        if not speaker.endswith(("(user)", "(you)")):
            return speaker
    return None


def user_text(content: Any) -> str:
    """The part of a user-role row the USER wrote: the whole row, or only a room's ``(user)`` lines."""
    text = _text(content)
    if not _ROOM_HEADER_RE.match(text):
        return "" if _DM_STAMP_RE.match(text) else text
    out = []
    for line in text.splitlines():
        m = _ROOM_LINE_RE.match(line)
        if m and m.group(1).strip().endswith("(user)"):
            out.append(line[m.end():])
    return "\n".join(out)


# ── per-session state the approval gate reads (keyed by session id) ────────

class _SessionTaint:
    __slots__ = ("taint", "trusted_text", "tainted_text")

    def __init__(self) -> None:
        self.taint: Optional[Tuple[str, str]] = None
        self.trusted_text = ""
        self.tainted_text = ""  # the outside content this turn read (where a lured destination comes from)


_MAX_SESSIONS = 512
_TRUSTED_TEXT_CHARS = 20_000
_TAINTED_TEXT_CHARS = 200_000
_sessions: "OrderedDict[str, _SessionTaint]" = OrderedDict()
_lock = threading.Lock()


def _state(session_id: str) -> _SessionTaint:
    state = _sessions.get(session_id)
    if state is None:
        state = _sessions[session_id] = _SessionTaint()
        while len(_sessions) > _MAX_SESSIONS:
            _sessions.popitem(last=False)
    else:
        _sessions.move_to_end(session_id)
    return state


def begin_turn(session_id: Optional[str], user_message: Any, turn_author: Optional[Mapping[str, Any]] = None) -> None:
    """A new user turn: clear the taint, remember what the user wrote, and taint at once when
    another bot wrote (part of) the row."""
    with _lock:
        state = _state(str(session_id or ""))
        state.taint = None
        state.tainted_text = ""
        peer = peer_origin(user_message, turn_author)
        if peer is not None:
            state.taint = ("bot", peer)
            state.tainted_text = _text(user_message)[-_TAINTED_TEXT_CHARS:]
        if not (isinstance(turn_author, Mapping) and turn_author.get("is_bot")):
            state.trusted_text = (state.trusted_text + "\n" + user_text(user_message))[-_TRUSTED_TEXT_CHARS:]


def mark(session_id: Optional[str], kind: str, ref: str = "", text: Any = "") -> None:
    """Outside content entered the turn (first source wins: it is the one the card names); *text*
    is that content, kept for the turn so a destination can be traced back to it."""
    with _lock:
        state = _state(str(session_id or ""))
        if state.taint is None:
            state.taint = (kind, ref)
        if text:
            # The envelope's own tag carries the URL the MODEL chose; only the content counts.
            body = _ENVELOPE_TAG_RE.sub("", _text(text))
            state.tainted_text = (state.tainted_text + "\n" + body)[-_TAINTED_TEXT_CHARS:]


def current(session_id: Optional[str]) -> Optional[Tuple[str, str]]:
    with _lock:
        state = _sessions.get(str(session_id or ""))
        return None if state is None else state.taint


def trusted_text(session_id: Optional[str]) -> str:
    with _lock:
        state = _sessions.get(str(session_id or ""))
        return "" if state is None else state.trusted_text


def tainted_text(session_id: Optional[str]) -> str:
    with _lock:
        state = _sessions.get(str(session_id or ""))
        return "" if state is None else state.tainted_text


# ── destinations ───────────────────────────────────────────────────────────

def _destination_values(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield from (v.strip() for v in re.split(r"[,\s]+", value) if v.strip())
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _destination_values(item)


def _anchor(destination: str) -> str:
    """What the user must have written for a destination to count as theirs: an email address as
    is; for a URL or domain, its registrable label (``kartly`` in ``www.kartly.example``)."""
    d = destination.lower().strip().strip("<>\"'")
    if "@" in d and "/" not in d:
        return d
    host = (urlsplit(d if "//" in d else "//" + d).hostname or d).strip(".")
    labels = [lab for lab in host.split(".") if lab]
    if len(labels) >= 3 and len(labels[-1]) <= 3 and len(labels[-2]) <= 3:  # co.uk, co.in
        labels = labels[:-1]
    return labels[-2] if len(labels) >= 2 else host


def _mentions(anchor: str, text: str) -> bool:
    return bool(re.search(rf"(?<![a-z0-9-]){re.escape(anchor)}(?![a-z0-9-])", text))


def untrusted_destinations(destinations: Iterable[str], args: Mapping[str, Any], trusted: str,
                           tainted: str) -> List[str]:
    """The values of a call's declared destination arguments TAKEN FROM outside content: the
    destination (a domain's main label, or a full email address) appears in what the turn read and
    not in what the user wrote."""
    trusted, tainted = trusted.lower(), tainted.lower()
    out = []
    for name in destinations:
        for value in _destination_values(args.get(name)):
            anchor = _anchor(value)
            if anchor and _mentions(anchor, tainted) and not _mentions(anchor, trusted):
                out.append(value)
    return out
