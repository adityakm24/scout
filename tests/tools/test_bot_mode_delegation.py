"""Bot Mode delegation: the primary bot's chief-of-staff routing and the ``message_agent`` loop guard.

The primary bot (default profile) is told to route specialist work to the teammate whose role fits,
until its Bot Mode meta says ``chiefOfStaff: false``; every delivery carries a hop count, so a request
cannot travel past ``bot_mode.max_delegation_hops`` nor bounce back to the agent that delegated it.
"""

import json
import shlex
import textwrap
from pathlib import Path

import pytest

from tools import bot_mode_dm, bot_mode_probe, bot_relay


@pytest.fixture(autouse=True)
def _fresh_probe_cache():
    bot_mode_probe._reset_cache_for_tests()
    yield
    bot_mode_probe._reset_cache_for_tests()


def _bot(home: Path, description: str, *, extra: str = "") -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "profile.yaml").write_text(textwrap.dedent(f"""\
        description: {description}
        ui_meta:
          scout-bots:
            shape: cloud
        """) + extra, encoding="utf-8")


def _install(tmp_path: Path) -> Path:
    root = tmp_path / ".scout"
    _bot(root, "the user's primary agent")
    _bot(root / "profiles" / "researcher", "deep web research and source digests")
    _bot(root / "profiles" / "coder", "writes and reviews code")
    return root


class _Agent:
    def __init__(self, home: Path, author: dict | None = None):
        db = type("DB", (), {"db_path": str(home / "state.db"), "get_session_title": lambda self, sid: "Bot Chat"})
        self._session_db = db()
        self.session_id = "sess-1"
        self._session_title_hint = "Bot Chat"
        self._bot_mode_protocol = True
        self._turn_author = author
        self.tools, self.valid_tool_names = [], set()


def test_primary_bot_routes_specialist_work_until_chief_of_staff_is_turned_off(tmp_path):
    root = _install(tmp_path)

    primary = bot_mode_probe.get_bot_mode_protocol_section(root)
    teammate = bot_mode_probe.get_bot_mode_protocol_section(root / "profiles" / "researcher")
    assert "chief of staff" in primary and "Approvals stay with the agent that acts" in primary
    assert "deep web research" in primary  # the roles it routes by
    assert "chief of staff" not in teammate  # only the primary bot routes

    _bot(root, "the user's primary agent", extra="    chiefOfStaff: false\n")
    # Same process: the setting re-stamps the capability epoch, and the rebuilt section drops the routing.
    assert "chief of staff" not in bot_mode_probe.get_bot_mode_protocol_section(root)


def test_message_agent_stops_at_the_hop_limit_and_never_bounces_back_to_the_delegator(tmp_path, monkeypatch):
    root = _install(tmp_path)
    monkeypatch.setattr(bot_relay, "_scout_backend", lambda: "scout")
    sent = []

    def fake_terminal_tool(command, **kwargs):
        sent.append(command)
        return json.dumps({"output": "started", "session_id": f"proc_{len(sent)}"})

    import tools.terminal_tool as terminal_tool_module

    monkeypatch.setattr(terminal_tool_module, "terminal_tool", fake_terminal_tool)
    researcher = root / "profiles" / "researcher"

    def send(home: Path, author: dict | None, target: str) -> dict:
        return json.loads(bot_mode_dm.message_agent_tool(target=target, message="Need a digest.", agent=_Agent(home, author)))

    def author_of(command: str) -> dict:
        parts = shlex.split(command)
        return json.loads(parts[parts.index("--author") + 1])

    # user → scout → researcher: hop 1, the author bytes older recipients already know.
    assert send(root, None, "researcher")["status"] == "queued"
    assert author_of(sent[-1]) == {"id": "bot:default", "name": "scout", "is_bot": True}

    # researcher (asked by scout) → scout again: refused, its answer already goes back.
    from_scout = {"id": "bot:default", "name": "scout", "is_bot": True}
    back = send(researcher, from_scout, "scout")
    assert back["reason"] == "hop_limit" and "automatically" in back["error"]

    # researcher → coder: hop 2, within the default limit, and the count rides along.
    assert send(researcher, from_scout, "coder")["status"] == "queued"
    assert author_of(sent[-1])["hops"] == 2

    # coder (at hop 2) → anyone: past bot_mode.max_delegation_hops (2); nothing is sent.
    before = len(sent)
    over = send(root / "profiles" / "coder", {"id": "bot:researcher", "name": "researcher", "is_bot": True, "hops": 2},
                "default")
    assert over["reason"] == "hop_limit" and len(sent) == before
