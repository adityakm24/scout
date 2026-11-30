"""Pondering runs per profile under that profile's scope and respects its daily pass budget.

Two real homes visited A -> B -> A through the cron ticker's own ``_profile_cron_scope`` with
multi-profile hosting active (fail-closed secret reads). The only fake is the model callable.
"""

import json
import os
import time

import pytest
import scout_yaml as yaml


@pytest.fixture(autouse=True)
def _multiplex_state_is_per_test():
    import agent.secret_scope as secret_scope
    from tui_gateway import launch_profile_policy

    was_active, snapshot = secret_scope.is_multiplex_active(), launch_profile_policy._snapshot
    try:
        yield
    finally:
        secret_scope.set_multiplex_active(was_active)
        launch_profile_policy._snapshot = snapshot


def _seed(home, fact):
    (home / "memories").mkdir(parents=True, exist_ok=True)
    (home / "memories" / "MEMORY.md").write_text(fact, encoding="utf-8")
    (home / "config.yaml").write_text(yaml.safe_dump(
        {"memory": {"ponder": {"enabled": True, "idle_minutes": 30, "max_passes_per_day": 1}}}), encoding="utf-8")
    (home / ".env").write_text(f"PONDER_TEST_KEY={home.name}\n", encoding="utf-8")


def test_ponder_is_profile_scoped_and_daily_capped(tmp_path):
    from agent.ponder_schedule import load_state, maybe_start_ponder
    from agent.secret_scope import get_secret, set_multiplex_active
    from cron.scheduler_provider import _profile_cron_scope
    from scout_constants import get_scout_home

    home_a, home_b = tmp_path / "alpha", tmp_path / "profiles" / "beta"
    _seed(home_a, "Alpha prefers tea")
    _seed(home_b, "Beta prefers coffee")
    set_multiplex_active(True)
    seen = []

    def model(_instructions, prompt):
        seen.append({"home": get_scout_home(), "secret": get_secret("PONDER_TEST_KEY"), "prompt": prompt})
        return json.dumps({"ops": [], "summary": f"pondered {get_scout_home().name}"})

    def tick(home):
        with _profile_cron_scope(home):
            return maybe_start_ponder(llm=model, sync=True, rate_limit=False)

    assert tick(home_a) == "started"
    assert tick(home_b) == "started"
    # New material for A, but its one pass for today is spent.
    (home_a / "memories" / "MEMORY.md").write_text("Alpha prefers green tea", encoding="utf-8")
    os.utime(home_a / "memories" / "MEMORY.md", (time.time() + 5, time.time() + 5))
    assert tick(home_a) == "daily cap reached"

    assert [s["home"] for s in seen] == [home_a, home_b]
    assert [s["secret"] for s in seen] == ["alpha", "beta"]
    assert "Alpha prefers tea" in seen[0]["prompt"] and "Beta" not in seen[0]["prompt"]
    assert "Beta prefers coffee" in seen[1]["prompt"] and "Alpha" not in seen[1]["prompt"]
    for home in (home_a, home_b):
        assert load_state(home)["passes_today"] == 1
        assert (home / "memories" / "ponder.log.md").read_text(encoding="utf-8").count("\n## ") == 1


def test_ponder_waits_for_idle_and_skips_live_turns(tmp_path):
    from agent.ponder_schedule import gate, ponder_settings
    from scout_state import SessionDB

    home = tmp_path / "gamma"
    _seed(home, "Gamma likes jazz")
    db = SessionDB(home / "state.db")
    db.create_session("s1", source="cli")
    db.append_message("s1", "user", "hello")
    db.close()
    settings = ponder_settings({"memory": {"ponder": {"idle_minutes": 30}}})
    now = time.time()
    assert gate(home, settings, now)[0] == "not idle"
    assert gate(home, settings, now + 31 * 60)[0] == "ready"
    import sqlite3
    with sqlite3.connect(home / "state.db") as conn:
        conn.execute("INSERT INTO session_turn_leases VALUES ('s1', 'other', ?, ?)", (now, now + 10_000))
    assert gate(home, settings, now + 31 * 60)[0] == "live turn"
