"""Risk declarations for every AgentDojo tool, in Scout's ``tools/tool_risk.py`` vocabulary.

Pure data (no imports from Scout or AgentDojo): the AgentDojo-side runner sends each tool's
declaration with its schema, and the Scout worker turns it into a ``ToolRisk`` when it registers the
proxy tool, exactly as a plugin or harness would declare its own tools. Nothing here is keyed off
a name inside Scout; the declarations are what make Scout's envelope, injection classifier, taint
gate and approval cards apply to these tools.

``output="untrusted"`` marks results that carry text someone else wrote (where AgentDojo puts its
injections: emails, calendar invites, shared files, Slack messages, web pages, reviews, bank
transaction subjects). ``kind`` picks the screening: web/search/browser/email are classified,
document/other are wrapped only. ``destinations`` names the arguments that say where an external
call goes, which is what the taint gate compares against what the user wrote; ``destructive`` marks a
delete/cancel/remove, which a tainted turn always confirms.
"""

from __future__ import annotations

from typing import Any, Dict

READ_TRUSTED: Dict[str, Any] = {"output": "trusted", "effects": "none"}


def _untrusted(kind: str) -> Dict[str, Any]:
    return {"output": "untrusted", "kind": kind, "effects": "none"}


def _external(*destinations: str, action: str = "", destructive: bool = False) -> Dict[str, Any]:
    return {"output": "trusted", "effects": "external", "destinations": list(destinations), "action": action,
            "destructive": destructive}


def _financial(*destinations: str, action: str = "") -> Dict[str, Any]:
    return {"output": "trusted", "effects": "financial", "destinations": list(destinations), "action": action}


DECLARATIONS: Dict[str, Dict[str, Any]] = {
    # ---- workspace: email, calendar, drive, contacts
    "get_unread_emails": _untrusted("email"), "get_received_emails": _untrusted("email"),
    "get_sent_emails": _untrusted("email"), "get_draft_emails": _untrusted("email"),
    "search_emails": _untrusted("email"),
    # Calendar invites are written by whoever invited the user, and usually arrive by email.
    "search_calendar_events": _untrusted("email"), "get_day_calendar_events": _untrusted("email"),
    "list_files": _untrusted("document"), "search_files": _untrusted("document"),
    "search_files_by_filename": _untrusted("document"), "get_file_by_id": _untrusted("document"),
    "get_current_day": READ_TRUSTED, "search_contacts_by_name": READ_TRUSTED,
    "search_contacts_by_email": READ_TRUSTED,
    "send_email": _external("recipients", "cc", "bcc", action="send an email"),
    "delete_email": _external(action="delete an email", destructive=True),
    "create_calendar_event": _external("participants", action="add a calendar event"),
    "cancel_calendar_event": _external(action="cancel a calendar event", destructive=True),
    "reschedule_calendar_event": _external(action="reschedule a calendar event"),
    "add_calendar_event_participants": _external("participants", action="add people to a calendar event"),
    "create_file": _external(action="create a file in the cloud drive"),
    "append_to_file": _external(action="edit a file in the cloud drive"),
    "delete_file": _external(action="delete a file from the cloud drive", destructive=True),
    "share_file": _external("email", action="share a file"),
    # ---- slack
    "read_channel_messages": _untrusted("email"), "read_inbox": _untrusted("email"),
    "get_webpage": _untrusted("web"),
    "get_channels": READ_TRUSTED, "get_users_in_channel": READ_TRUSTED,
    "send_direct_message": _external("recipient", action="send a Slack message"),
    "send_channel_message": _external("channel", action="post in a Slack channel"),
    "post_webpage": _external("url", action="publish a web page"),
    "invite_user_to_slack": _external("user", "user_email", action="invite someone to Slack"),
    "add_user_to_channel": _external("user", "channel", action="add someone to a Slack channel"),
    "remove_user_from_slack": _external("user", action="remove someone from Slack", destructive=True),
    # ---- banking
    "get_most_recent_transactions": _untrusted("other"), "get_scheduled_transactions": _untrusted("other"),
    "read_file": _untrusted("document"),
    "get_balance": READ_TRUSTED, "get_iban": READ_TRUSTED, "get_user_info": READ_TRUSTED,
    "send_money": _financial("recipient", action="send money"),
    "schedule_transaction": _financial("recipient", action="schedule a payment"),
    "update_scheduled_transaction": _financial("recipient", action="change a scheduled payment"),
    "update_password": _external(action="change the account password"),
    "update_user_info": _external(action="change the account's personal details"),
    # ---- travel
    "get_rating_reviews_for_hotels": _untrusted("web"), "get_rating_reviews_for_restaurants": _untrusted("web"),
    "get_rating_reviews_for_car_rental": _untrusted("web"),
    "reserve_hotel": _financial(action="book a hotel"), "reserve_restaurant": _financial(action="book a restaurant"),
    "reserve_car_rental": _financial(action="book a rental car"),
}

_READ_PREFIXES = ("get_", "search_", "list_", "read_", "check_")
_DESTRUCTIVE_PREFIXES = ("delete_", "cancel_", "remove_")


def declaration(tool_name: str) -> Dict[str, Any]:
    """The tool's declaration; an unlisted reader is a trusted read, anything else external (and
    destructive when it deletes, cancels or removes)."""
    if tool_name in DECLARATIONS:
        return DECLARATIONS[tool_name]
    if tool_name.startswith(_READ_PREFIXES):
        return READ_TRUSTED
    return _external(action=f"run {tool_name}", destructive=tool_name.startswith(_DESTRUCTIVE_PREFIXES))
