"""The live browser screen forwards a viewer's input only while that viewer holds the lease."""

import asyncio
import json

import pytest

from scout_backend.web_routers import browser_screen


@pytest.fixture(autouse=True)
def _fresh_lease():
    from tools.bot_desktop import lease

    lease._reset_for_tests()
    yield
    lease._reset_for_tests()


class _Viewer:
    def __init__(self, messages):
        self.messages = list(messages)

    async def receive_text(self):
        if not self.messages:
            raise asyncio.CancelledError
        return json.dumps(self.messages.pop(0))


def test_only_the_lease_holder_drives_the_browser(monkeypatch):
    from tools.bot_desktop import lease

    holder = {"id": "a"}
    monkeypatch.setattr(lease, "viewer_may_send_input", lambda viewer_id, **k: viewer_id == holder["id"])
    click = {"type": "mousePressed", "x": 5, "y": 6, "button": "left", "clickCount": 1}

    def forwarded(viewer_id):
        sent = []
        msgs = _Viewer([click])

        async def run():
            while True:
                msg = json.loads(await msgs.receive_text())
                if lease.viewer_may_send_input(viewer_id):
                    sent.extend(browser_screen._input_commands(msg))

        try:
            asyncio.run(run())
        except asyncio.CancelledError:
            pass
        return sent

    assert forwarded("a") == [("Input.dispatchMouseEvent", {**click, "type": "mousePressed", "modifiers": 0})]
    assert forwarded("b") == []


def test_a_reconnecting_viewer_keeps_the_control_it_took(monkeypatch):
    """A dropped socket must not turn the person in control into a watcher: the id comes back."""
    from tools.bot_desktop import lease

    monkeypatch.setattr(browser_screen, "_running", lambda: True)
    _set_access("takeover")  # control exists only at the Takeover level
    first = asyncio.run(browser_screen.browser_screen_observe())
    lease.acquire(first["viewer_id"])

    again = asyncio.run(browser_screen.browser_screen_observe(browser_screen.ObserveRequest(viewer_id=first["viewer_id"])))
    forged = asyncio.run(browser_screen.browser_screen_observe(browser_screen.ObserveRequest(viewer_id="made-up")))

    assert again["viewer_id"] == first["viewer_id"] and lease.viewer_may_send_input(again["viewer_id"])
    assert forged["viewer_id"] != "made-up"  # only an id this server minted can be reclaimed


def test_the_agent_stops_mid_action_once_the_person_takes_control(monkeypatch):
    """The lease was checked once per tool call, so a click, keystroke or screenshot already under way
    landed on the person for another second or two."""
    from agent.agent_bridge.browser_screen import BrowserScreen, ScreenUnavailable
    from tools.bot_desktop import lease

    sent = []

    class _Socket:
        def __init__(self):
            self.last_id = 0

        def send(self, raw):
            msg = json.loads(raw)
            self.last_id = msg["id"]
            sent.append(msg["method"])

        def recv(self, timeout=None):
            return json.dumps({"id": self.last_id, "result": {}})

    agent_screen, person_screen = BrowserScreen(agent=True), BrowserScreen()
    agent_screen._ws, person_screen._ws = _Socket(), _Socket()
    agent_screen.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 1, "y": 1})
    lease.acquire("viewer")

    try:
        agent_screen.call("Input.dispatchKeyEvent", {"type": "keyDown"})
        raise AssertionError("the agent acted after the person took control")
    except ScreenUnavailable:
        pass
    person_screen.call("Input.dispatchKeyEvent", {"type": "keyDown"})
    assert sent == ["Input.dispatchMouseEvent", "Input.dispatchKeyEvent"]


def _set_access(level: str) -> None:
    from scout_constants import get_scout_home

    (get_scout_home() / "profile.yaml").write_text(
        f"ui_meta:\n  scout-bots:\n    computerAccess: {level}\n", encoding="utf-8")


def test_the_bots_computer_access_level_gates_pixels_and_control(monkeypatch):
    """Status serves no live view at all; Preview serves the view but never control; Takeover both.
    The gate is the backend, where frames and input are served — not the Computer tab."""
    from fastapi import HTTPException

    from tools.bot_desktop import lease

    monkeypatch.setattr(browser_screen, "_running", lambda: True)
    monkeypatch.setattr(browser_screen, "_page_text", lambda: {"title": "Docs", "url": "https://example.com"})

    _set_access("status")
    status = asyncio.run(browser_screen.browser_screen_status())
    assert status["access"] == "status" and status["page"]["title"] == "Docs"
    with pytest.raises(HTTPException) as refused:
        asyncio.run(browser_screen.browser_screen_observe())
    assert refused.value.status_code == 403

    _set_access("preview")
    viewer = asyncio.run(browser_screen.browser_screen_observe())["viewer_id"]
    with pytest.raises(HTTPException) as refused:
        asyncio.run(browser_screen.browser_screen_lease(browser_screen.LeaseRequest(viewer_id=viewer, take=True)))
    assert refused.value.status_code == 403 and not lease.human_holds()

    _set_access("takeover")
    asyncio.run(browser_screen.browser_screen_lease(browser_screen.LeaseRequest(viewer_id=viewer, take=True)))
    assert browser_screen._input_allowed(viewer)


def test_lowering_the_level_hands_control_back_so_the_agent_resumes(monkeypatch):
    from tools.bot_desktop import lease

    monkeypatch.setattr(browser_screen, "_running", lambda: True)
    monkeypatch.setattr(browser_screen, "_page_text", lambda: None)
    _set_access("takeover")
    viewer = asyncio.run(browser_screen.browser_screen_observe())["viewer_id"]
    asyncio.run(browser_screen.browser_screen_lease(browser_screen.LeaseRequest(viewer_id=viewer, take=True)))
    assert lease.human_holds()

    _set_access("preview")
    browser_screen._access_seen.clear()  # past the stream's re-read interval
    assert not browser_screen._input_allowed(viewer)
    assert not lease.human_holds()  # the agent's screen actions are admitted again

    # A Bot Desktop screen takeover shares the lease but is not this screen's to hand back.
    lease.acquire("bot-desktop-viewer")
    assert not browser_screen._input_allowed(viewer) and lease.human_holds()
