"""Bot Mode policy knobs every surface must answer the same way.

Install-wide limits live in the install root's ``config.yaml`` under ``bot_mode`` (rooms and
delegation chains span profiles, so one profile's config cannot own them): ``max_group_members``
(bots seated in one group chat) and ``max_delegation_hops`` (bot-to-bot ``message_agent`` hops a
request may travel). Per-bot settings ride the bot's own ``ui_meta['scout-bots']`` block in
profile.yaml, beside the rest of its Bot Mode settings: ``chiefOfStaff`` (the primary bot routes
specialist work to teammates; default on) and ``computerAccess`` (what a viewer may do with the bot's
computer: ``status`` text only, ``preview`` live view, ``takeover`` live view + control; default
``preview``). Every reader resolves at call time and never raises.
"""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_MAX_GROUP_MEMBERS = 6
# Structural ceiling: the room engines and the gateway's member projections are sized for at most this
# many seats, whatever config.yaml asks for.
GROUP_MEMBER_CEILING = 12
MIN_GROUP_MEMBERS = 2
DEFAULT_MAX_DELEGATION_HOPS = 2
MAX_DELEGATION_HOPS_CEILING = 8

COMPUTER_ACCESS_STATUS = "status"
COMPUTER_ACCESS_PREVIEW = "preview"
COMPUTER_ACCESS_TAKEOVER = "takeover"
COMPUTER_ACCESS_LEVELS = (COMPUTER_ACCESS_STATUS, COMPUTER_ACCESS_PREVIEW, COMPUTER_ACCESS_TAKEOVER)
DEFAULT_COMPUTER_ACCESS = COMPUTER_ACCESS_PREVIEW


def _root(home: str | os.PathLike | None) -> Path:
    from tools.bot_mode_probe import _resolve_home, _scout_root

    return _scout_root(_resolve_home(home))


def _bot_mode_config(home: str | os.PathLike | None) -> dict:
    from tools.bot_mode_probe import _read_yaml_dict

    block = (_read_yaml_dict(_root(home) / "config.yaml", "bot_mode") or {}).get("bot_mode")
    return block if isinstance(block, dict) else {}


def _bounded_int(raw: object, default: int, low: int, high: int) -> int:
    if isinstance(raw, bool):
        return default
    try:
        value = int(str(raw).strip()) if isinstance(raw, str) else int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return min(max(value, low), high)


def max_group_members(home: str | os.PathLike | None = None) -> int:
    """Seats in one group chat (``bot_mode.max_group_members``), clamped to [2, ceiling]."""
    try:
        raw = _bot_mode_config(home).get("max_group_members")
    except Exception:
        return DEFAULT_MAX_GROUP_MEMBERS
    return _bounded_int(raw, DEFAULT_MAX_GROUP_MEMBERS, MIN_GROUP_MEMBERS, GROUP_MEMBER_CEILING)


def max_delegation_hops(home: str | os.PathLike | None = None) -> int:
    """Bot-to-bot hops one request may travel (``bot_mode.max_delegation_hops``), clamped to [1, ceiling]."""
    try:
        raw = _bot_mode_config(home).get("max_delegation_hops")
    except Exception:
        return DEFAULT_MAX_DELEGATION_HOPS
    return _bounded_int(raw, DEFAULT_MAX_DELEGATION_HOPS, 1, MAX_DELEGATION_HOPS_CEILING)


def _bot_meta(profile_dir: Path) -> dict:
    from tools.bot_mode_probe import _bots_meta, _read_yaml_dict

    return _bots_meta(_read_yaml_dict(profile_dir / "profile.yaml", "scout-bots")) or {}


def chief_of_staff_enabled(home: str | os.PathLike | None = None) -> bool:
    """Whether the primary bot (the default profile) routes specialist work to teammates. Only an
    explicit ``chiefOfStaff: false`` on its Bot Mode meta turns it off."""
    try:
        return _bot_meta(_root(home)).get("chiefOfStaff") is not False
    except Exception:
        return True


def computer_access(home: str | os.PathLike | None = None) -> str:
    """The bot's computer access level for viewers, read from ``home``'s own profile.yaml (the
    serving profile when None). Anything unrecognised reads as the default, Preview."""
    try:
        from scout_constants import get_scout_home

        profile_dir = Path(home) if home else get_scout_home()
        level = str(_bot_meta(profile_dir).get("computerAccess") or "").strip().lower()
    except Exception:
        return DEFAULT_COMPUTER_ACCESS
    return level if level in COMPUTER_ACCESS_LEVELS else DEFAULT_COMPUTER_ACCESS


def _meta_groups(meta: object) -> set[str]:
    """Group chats a Bot Mode meta block seats the bot in: canonical ``groups`` (else the legacy
    ``group`` scalar), the same read as the Desktop's ``botGroups``."""
    if not isinstance(meta, dict):
        return set()
    values = meta.get("groups") if isinstance(meta.get("groups"), list) else [meta.get("group")]
    return {value.strip() for value in values if isinstance(value, str) and value.strip()}


def group_join_refusal(profile_dir: str | os.PathLike, incoming_meta: object) -> str | None:
    """Why writing ``incoming_meta`` as ``profile_dir``'s Bot Mode meta would over-fill a group chat,
    or None. Only groups the bot newly JOINS are checked (an unrelated save never fails over a room
    seated before the cap was lowered), against the bots of this install already seated there."""
    from tools.bot_mode_probe import _roster

    profile_dir = Path(profile_dir)
    joining = _meta_groups(incoming_meta) - _meta_groups(_bot_meta(profile_dir))
    if not joining:
        return None
    limit = max_group_members(profile_dir)
    me = profile_dir.resolve()
    seated: dict[str, int] = dict.fromkeys(joining, 0)
    for _name, other in _roster(_root(profile_dir)):
        if other.resolve() == me:
            continue
        for group in _meta_groups(_bot_meta(other)) & joining:
            seated[group] += 1
    full = sorted(group for group, count in seated.items() if count >= limit)
    if not full:
        return None
    names = ", ".join(f"“{group}”" for group in full)
    return (f"Group chat {names} already seats {limit} bots, the limit (bot_mode.max_group_members). "
            "Remove a bot from it first.")
