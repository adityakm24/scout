"""Cheap, deterministic gate for the automatic background MEMORY review.

The turn-interval nudge (``memory.nudge_interval``, default 10) used to spawn a review fork
whenever it elapsed, even when the turns since the last review held nothing a memory could be
made of ("what's 2+2", a file listing). Under ``auxiliary.background_review.trigger: smart`` (the
default) an interval-due memory review only runs when the messages since the last review show
at least one signal worth remembering; ``always`` keeps the old behavior. No model call: the gate
is a handful of regexes over the review window, so a veto costs nothing and a false hit costs
one review that answers "Nothing to save." (recall over precision, like ``turn_context``'s
``_MEMORY_WORTHY``). The gate only ever VETOES a review the interval already made due, so the
interval stays the upper bound on review frequency. Skill reviews keep their own trigger.

Signals, over the window since the last review:
- the user stated a fact/preference/standing instruction, or corrected the agent;
- a new person, place or account appeared (email, phone, @handle, a capitalised name after
  "with"/"in"/... that the earlier conversation never mentioned);
- a task completed (a ``todo`` item marked completed);
- a tool failed and the user spoke afterwards (the correction is often the lesson).

The review cursor (``agent._background_review_cursor``) marks how far the previous review read;
it is re-anchored by content fingerprint so in-place compaction cannot shift it onto unreviewed
turns. ``review_window_start`` hands the same window to the routed review digest.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Mapping, Optional, Tuple

TRIGGER_SMART = "smart"
TRIGGER_ALWAYS = "always"

_CORRECTION = re.compile(
    r"(?i)(?:^|\b)(?:no,|nope\b|actually\b|that'?s (?:wrong|not right|incorrect|not it)\b|"
    r"not what i (?:asked|meant|wanted)\b|i meant\b|you (?:forgot|missed|misunderstood|got it wrong)\b|"
    r"wrong (?:one|file|person|answer|again)\b|instead of\b|please don'?t\b)")
_CONTACT = re.compile(
    r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}"          # email
    r"|(?<![\w@])@[A-Za-z_][\w.]{2,}"         # @handle
    r"|\+?\d[\d\s().-]{8,}\d"                 # phone number
    r"|(?i:\b(?:my|our|the) (?:\w+ )?(?:account|username|user ?name|login|handle|profile)\b)")
# A capitalised name right after a relational/locative word — "with Priya", "in Lisbon".
_NAMED = re.compile(
    r"\b(?:with|met|meet|meeting|call|email|text|tell|ask|named|called|from|in|at|to|near|visit(?:ing)?)"
    r"\s+((?:[A-Z][a-z]{2,})(?:\s+[A-Z][a-z]{2,})?)")
_NOT_NAMES = frozenset({
    "The", "This", "That", "Then", "There", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
    "Saturday", "Sunday", "January", "February", "March", "April", "June", "July", "August",
    "September", "October", "November", "December", "Python", "Markdown", "English",
})
_ERROR_MARKERS = re.compile(r'(?i)^\s*(?:error\b|traceback\b)|"error"\s*:|"success"\s*:\s*false|"status"\s*:\s*"error"')
_KNOWN_TEXT_CHARS = 200_000
_FINGERPRINT_CHARS = 200


def trigger_mode(task_cfg: Optional[Mapping[str, Any]]) -> str:
    """``auxiliary.background_review.trigger``: ``smart`` (default) or ``always``."""
    raw = str((task_cfg or {}).get("trigger", TRIGGER_SMART) or TRIGGER_SMART).strip().lower()
    return raw if raw in (TRIGGER_SMART, TRIGGER_ALWAYS) else TRIGGER_SMART


def _text(message: Any) -> str:
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, list):
        content = " ".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return content if isinstance(content, str) else ""


def _fingerprint(message: Any) -> str:
    return f"{message.get('role')}:{_text(message)[:_FINGERPRINT_CHARS]}" if isinstance(message, dict) else ""


def review_window_start(agent: Any, messages: List[Dict[str, Any]]) -> int:
    """Index of the first message the previous review did not read (0 = review everything).

    The cursor is an index plus the fingerprint of the message just before it; when compaction
    rewrote the transcript the fingerprint is searched for, and a miss reviews the whole
    (already compacted) snapshot rather than skip turns nobody read."""
    cursor = getattr(agent, "_background_review_cursor", None)
    if not isinstance(cursor, tuple) or len(cursor) != 2:
        return 0
    index, fingerprint = cursor
    if not isinstance(index, int) or index <= 0 or not fingerprint:
        return 0
    if index <= len(messages) and _fingerprint(messages[index - 1]) == fingerprint:
        return index
    for position in range(len(messages) - 1, -1, -1):
        if _fingerprint(messages[position]) == fingerprint:
            return position + 1
    return 0


def advance_review_cursor(agent: Any, messages: List[Dict[str, Any]]) -> None:
    """Record that a review read ``messages`` up to its end."""
    if messages:
        agent._background_review_cursor = (len(messages), _fingerprint(messages[-1]))


def _user_signal(text: str, known_text: str) -> Optional[str]:
    from agent.turn_context import _MEMORY_WORTHY
    if _MEMORY_WORTHY.search(text):
        return "user_fact"
    if _CORRECTION.search(text):
        return "user_correction"
    if _CONTACT.search(text):
        return "new_entity"
    for match in _NAMED.finditer(text):
        name = match.group(1)
        if name.split()[0] not in _NOT_NAMES and name not in known_text:
            return "new_entity"
    return None


def _completed_todo(message: Dict[str, Any]) -> bool:
    for call in message.get("tool_calls") or ():
        function = (call.get("function") or {}) if isinstance(call, dict) else {}
        if function.get("name") != "todo":
            continue
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except ValueError:
                continue
        todos = arguments.get("todos") if isinstance(arguments, dict) else None
        if any(isinstance(item, dict) and str(item.get("status", "")).lower() == "completed"
               for item in todos or ()):
            return True
    return False


def memory_worthy_signal(messages: List[Dict[str, Any]], start: int) -> Optional[str]:
    """First memory-worthy signal in ``messages[start:]`` (a short reason), or None."""
    known_text = " ".join(_text(m) for m in messages[:start])[-_KNOWN_TEXT_CHARS:]
    saw_tool_error = False
    for message in messages[start:]:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        if role == "user":
            if saw_tool_error:
                return "corrected_tool_error"
            reason = _user_signal(_text(message), known_text)
            if reason:
                return reason
        elif role == "assistant" and _completed_todo(message):
            return "task_completed"
        elif role == "tool" and _ERROR_MARKERS.search(_text(message)[:2_000]):
            saw_tool_error = True
    return None


def gate_memory_review(
    agent: Any, messages: List[Dict[str, Any]], task_cfg: Optional[Mapping[str, Any]],
) -> Tuple[bool, Optional[str]]:
    """``(run_memory_review, reason)`` for an automatic, interval-due memory review."""
    if trigger_mode(task_cfg) == TRIGGER_ALWAYS:
        return True, TRIGGER_ALWAYS
    reason = memory_worthy_signal(messages, review_window_start(agent, messages))
    return reason is not None, reason


__all__ = [
    "TRIGGER_ALWAYS", "TRIGGER_SMART", "advance_review_cursor", "gate_memory_review",
    "memory_worthy_signal", "review_window_start", "trigger_mode",
]
