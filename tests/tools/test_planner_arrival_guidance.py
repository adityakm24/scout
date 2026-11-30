"""Arrival-relative reminders follow the live ETA: the planner's reminder_add takes minutes_before and
hands it to the commute arrival reminder (so a model that never searches for the deferred commute tool
still sets a real arrival trigger), and it names the commute tool only when the session has it."""

from model_tools import _apply_dynamic_schemas
from tools.planner_tool import PLANNER_SCHEMA


def _planner_description(*others):
    defs = [{"type": "function", "function": PLANNER_SCHEMA},
            *({"type": "function", "function": {"name": n, "description": n}} for n in others)]
    return next(d for d in _apply_dynamic_schemas(defs) if d["function"]["name"] == "planner")["function"]["description"]


def test_planner_points_arrival_reminders_at_the_commute_tool_only_when_present():
    assert "minutes_before" in PLANNER_SCHEMA["parameters"]["properties"]
    assert "live" in PLANNER_SCHEMA["parameters"]["properties"]["minutes_before"]["description"]
    with_commute = _planner_description("set_commute_arrival_reminder", "start_commute_eta_sync")
    assert "set_commute_arrival_reminder" in with_commute and "tool search" in with_commute
    assert "set_commute_arrival_reminder" not in _planner_description("terminal")
