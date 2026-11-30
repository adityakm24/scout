"""A group chat seats at most ``bot_mode.max_group_members`` bots, enforced by the gateway.

The Desktop's dialogs read the cap from ``profiles.list`` and refuse past it, but membership is each
bot's ``ui_meta['scout-bots'].groups`` written through ``profiles.configure``, so a stale or older
client must be stopped there too — and gateway-hosted rooms are created under the same cap.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import scout_yaml as yaml

import tui_gateway.server as server


def _bot(home: Path, groups: list[str]) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "profile.yaml").write_text(
        yaml.safe_dump({"ui_meta": {"scout-bots": {"shape": "cloud", "groups": groups}}}), encoding="utf-8")


@pytest.fixture
def root(tmp_path, monkeypatch) -> Path:
    root = tmp_path / ".scout"
    root.mkdir()
    (root / "config.yaml").write_text(yaml.safe_dump({"bot_mode": {"max_group_members": 2}}), encoding="utf-8")
    _bot(root / "profiles" / "alpha", ["Core"])
    _bot(root / "profiles" / "beta", ["Core"])
    _bot(root / "profiles" / "gamma", [])
    monkeypatch.setenv("SCOUT_HOME", str(root))
    return root


def _join(name: str, groups: list[str]) -> dict:
    return server._methods["profiles.configure"](1, {
        "name": name, "ui_meta": {"scout-bots": {"shape": "cloud", "groups": groups}}})


def test_a_bot_cannot_join_a_full_group_chat_but_other_saves_still_land(root):
    listed = server._methods["profiles.list"](1, {"include_sessions": False})["result"]
    assert listed["group_member_limit"] == 2

    refused = _join("gamma", ["Core"])
    assert "max_group_members" in refused["error"]["message"]
    assert yaml.safe_load((root / "profiles" / "gamma" / "profile.yaml").read_text())["ui_meta"]["scout-bots"]["groups"] == []

    # A bot already seated keeps saving (the cap guards joins, not rooms seated before it was lowered),
    # and a room with a free seat still takes a new member.
    assert server._methods["profiles.configure"](1, {
        "name": "alpha", "ui_meta": {"scout-bots": {"shape": "star", "groups": ["Core"]}}})["result"]["ok"] is True
    assert _join("gamma", ["Research"])["result"]["ok"] is True


def test_hosted_rooms_are_created_under_the_same_cap(root):
    from gateway import hosted_room_discussion as discussion

    members = [{"member_id": f"m-{p}", "profile": p, "handle": p} for p in ("alpha", "beta", "gamma")]
    with pytest.raises(discussion.DiscussionValidationError, match="at most 2 bots"):
        discussion.validate_roster(members, local_profiles=["alpha", "beta", "gamma"])
    # A stored room is only held to the structural ceiling, so lowering the cap never breaks it.
    assert len(discussion.validate_roster(
        members, local_profiles=["alpha", "beta", "gamma"], max_members=discussion.MAX_DISCUSSION_MEMBERS)) == 3
