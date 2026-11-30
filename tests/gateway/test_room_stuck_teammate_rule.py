"""Every room envelope tells a member to pick up a teammate's failed work itself rather than bounce
it back: the hosted Discussion prompt and the eval's mirror of the desktop group round carry the same
rule (the desktop's own copy is covered by its vitest suite)."""

from evals.scout_tasks.tasks import group_prompt
from gateway import hosted_room_discussion as hrd


def _rule(prompt: str) -> str:
    return next(line for line in prompt.splitlines() if "tool failed or it is stuck" in line)


def test_room_prompts_say_to_take_over_a_stuck_teammates_work(monkeypatch):
    room = group_prompt("Inbox Crew", "scout", ["mail-checker"], ["Mail Checker: my Gmail search timed out."])
    member = type("M", (), {"member_id": "m1", "handle": "scout"})()
    peer = type("M", (), {"member_id": "m2", "handle": "mail-checker"})()
    discussion = type("R", (), {"name": "Inbox Crew", "members": [member, peer]})()
    hosted = hrd._build_prompt(room=discussion, member=member, messages=[], watermark=0, seen_through_seq=0)
    assert _rule(room) == _rule(hosted)
    assert "do not hand it back" in _rule(room)
