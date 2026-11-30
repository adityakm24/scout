"""Smart trigger for the automatic background memory review: an interval-due review runs only
when the turns since the last review hold something worth remembering, and the routed review
replays only those turns (``auxiliary.background_review.trigger``)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from agent.background_review import _digest_history
from run_agent import AIAgent


def _turn(user: str, reply: str) -> list:
    return [{"role": "user", "content": user}, {"role": "assistant", "content": reply}]


def _fake_agent() -> SimpleNamespace:
    return SimpleNamespace(_delegate_depth=0, session_id="s1", _spawn_background_review_now=MagicMock())


@pytest.fixture
def review_home(tmp_path, monkeypatch):
    home = tmp_path / ".scout"
    home.mkdir()
    monkeypatch.setenv("SCOUT_HOME", str(home))

    def write(trigger: str) -> None:
        (home / "config.yaml").write_text(
            f"auxiliary:\n  background_review:\n    trigger: {trigger}\n    defer: never\n")
    return write


def test_smart_trigger_skips_an_idle_window_and_reviews_only_turns_since_the_last_review(review_home):
    from agent.background_review import _background_review_task_config
    from agent.background_review_gate import gate_memory_review

    review_home("smart")
    agent = _fake_agent()
    idle = _turn("list the files in src", "a.py b.py")
    assert gate_memory_review(agent, idle, _background_review_task_config())[0] is False

    first = idle + _turn("I'm vegetarian, remember that", "Noted.")
    assert gate_memory_review(agent, first, _background_review_task_config())[0] is True
    AIAgent._spawn_background_review(agent, first, review_memory=True)
    assert agent._spawn_background_review_now.call_args.kwargs["review_since"] == 0

    second = first + _turn("my sister Priya just moved to Lisbon", "Nice!")
    assert gate_memory_review(agent, second, _background_review_task_config())[0] is True
    AIAgent._spawn_background_review(agent, second, review_memory=True)
    since = agent._spawn_background_review_now.call_args.kwargs["review_since"]
    replay = " ".join(str(m["content"]) for m in _digest_history(second, since=since))
    assert "Priya" in replay and "vegetarian" not in replay

    # Nothing new since that review: the next interval-due review is vetoed.
    third = second + _turn("thanks", "You're welcome.")
    assert gate_memory_review(agent, third, _background_review_task_config())[0] is False


def test_always_trigger_keeps_the_interval_review(review_home):
    from agent.background_review import _background_review_task_config
    from agent.background_review_gate import gate_memory_review

    review_home("always")
    idle = _turn("list the files in src", "a.py b.py")
    assert gate_memory_review(_fake_agent(), idle, _background_review_task_config())[0] is True
