"""Folder-scoped write approval: "allow writes in this folder for this session".

A write_file / patch approval card offers ``once``, ``folder`` and ``deny``. ``folder`` records a
session approval on the key ``plugin_rule:nemoclaw.write.folder:<real folder>``; later writes
whose REAL target (symlinks resolved, ``..`` collapsed) lies inside that folder or below it skip
the card for the rest of the session. Never covered, whatever was granted:

- anything under the profile's Scout home (config.yaml, auth, sessions) and any ``.env*`` file;
- a target whose real path leaves the folder (``../outside``, a symlink pointing elsewhere);
- the filesystem root or the home directory itself (too broad to offer as "a folder").

Only host paths get the scope: a container backend's paths cannot be resolved from here, so its
cards keep the plain behaviour. Grants live in the approval module's per-session set and are
never written to the permanent allowlist (``tools/approval.py::_persist_choice`` downgrades).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

FOLDER_CHOICE = "folder"
FOLDER_RULE_PREFIX = "nemoclaw.write.folder:"
FOLDER_CHOICES = ("once", FOLDER_CHOICE, "deny")
PROTECTED_CHOICES = ("once", "deny")


def _approval_key(folder: str) -> str:
    """The approval gate namespaces plugin rule keys with ``plugin_rule:``."""
    return f"plugin_rule:{FOLDER_RULE_PREFIX}{folder}"


def folder_rule_key(folder: str) -> str:
    return f"{FOLDER_RULE_PREFIX}{folder}"


def is_folder_rule_key(pattern_key: str) -> bool:
    return pattern_key.startswith((FOLDER_RULE_PREFIX, f"plugin_rule:{FOLDER_RULE_PREFIX}"))


def resolve_write_target(path: str, task_id: str = "default") -> Optional[str]:
    """The real absolute host path a write to *path* lands on, or ``None`` when it cannot be
    resolved on this host (container backends, SSH, an unusable path)."""
    if not isinstance(path, str) or not path.strip():
        return None
    try:
        from tools.file_tools_paths import _resolve_path_for_task, _terminal_env_type_for_task, _uses_container_paths

        if _uses_container_paths(task_id) or _terminal_env_type_for_task(task_id) == "ssh":
            return None
        resolved = _resolve_path_for_task(path.strip(), task_id)
    except Exception:
        return None
    if not isinstance(resolved, Path):
        return None
    return os.path.realpath(resolved)


def _within(path: str, folder: str) -> bool:
    try:
        return os.path.commonpath([path, folder]) == folder
    except ValueError:  # different drives on Windows
        return False


def is_protected_target(target: str) -> bool:
    """Targets no folder grant may ever cover."""
    if os.path.basename(target).startswith(".env"):
        return True
    from scout_constants import get_scout_home

    return _within(target, os.path.realpath(get_scout_home()))


def offerable_folder(target: str) -> Optional[str]:
    """The folder a ``folder`` grant for *target* would cover, or ``None`` when the scope must not
    be offered (protected target, or a folder as broad as / or the home directory)."""
    if is_protected_target(target):
        return None
    folder = os.path.dirname(target)
    broad = {os.path.realpath(os.sep), os.path.realpath(str(Path.home()))}
    if not folder or folder in broad:
        return None
    return folder


def _session_grants(session_key: str) -> set:
    from tools import approval

    with approval._lock:
        return set(approval._session_approved.get(session_key, set()))


def covering_grant(session_key: str, target: str) -> Optional[str]:
    """The granted folder that covers *target* in this session, or ``None``. Walks the real
    target's ancestors, so a grant on ``/proj`` covers ``/proj/sub/file`` but never a path that
    only looks inside ``/proj`` before symlinks and ``..`` are resolved."""
    if is_protected_target(target):
        return None
    grants = _session_grants(session_key)
    if not grants:
        return None
    folder = os.path.dirname(target)
    while folder:
        if _approval_key(folder) in grants:
            return folder
        parent = os.path.dirname(folder)
        if parent == folder:
            return None
        folder = parent
    return None


def grant_folder(session_key: str, folder: str) -> None:
    """Record a folder grant for the session (what choosing ``folder`` on the card does)."""
    from tools.approval import approve_session

    approve_session(session_key, _approval_key(folder))


def effective_choice(choice: str, choices) -> str:
    """Map a reply onto what a card that offered *choices* may grant. A folder card turns any
    remembering reply (``folder``, or ``session``/``always`` from an older surface) into a
    session-only grant on its folder key; a reply the card never offered grants one operation."""
    if not choices:
        return choice
    if choice in (FOLDER_CHOICE, "session", "always"):
        return "session" if FOLDER_CHOICE in choices else "once"
    return choice if choice in choices else "once"
