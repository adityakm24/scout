""""Allow writes in this folder for this session": one folder grant covers later writes whose REAL
target is inside the folder, and nothing else — not ``../outside``, not a symlink leading out of
it, not the Scout home inside it. Real NemoClaw hook → plugin directive → approval gate path."""

import os

import pytest

import scout_backend.lifecycle as lifecycle
import tools.approval as approval
import tools.approval_context as approval_context
from agent import nemoclaw_guardrails as nemo
from scout_backend.plugins import _dispatch_pre_tool_call_hooks


@pytest.fixture
def gate(monkeypatch, tmp_path):
    """Route pre_tool_call to the NemoClaw hook and answer the card with *reply*; record prompts."""
    session = "sess-folder-scope"
    monkeypatch.setattr(approval_context, "get_current_session_key", lambda default="default": session)
    monkeypatch.setattr(approval, "get_current_session_key", lambda default="default": session)
    monkeypatch.setattr(approval, "_yolo_active", lambda: False)
    monkeypatch.setattr(approval_context, "_get_approval_mode", lambda: "manual")
    monkeypatch.setattr(approval, "_presence", lambda cb=None: (None, True, False, False))
    monkeypatch.setattr(lifecycle, "invoke_hook", lambda name, **kw: (
        [nemo._on_pre_tool_call(**kw)] if name == "pre_tool_call" else []))
    monkeypatch.setenv("SCOUT_HOME", str(tmp_path / "proj" / ".scout"))
    prompts = []

    def ask(command, description, **kwargs):
        prompts.append((description, kwargs))
        return state["reply"]

    state = {"reply": "deny"}
    monkeypatch.setattr(approval, "prompt_dangerous_approval", ask)
    with approval._lock:
        approval._session_approved.pop(session, None)
    yield state, prompts
    with approval._lock:
        approval._session_approved.pop(session, None)


def _write(path):
    return _dispatch_pre_tool_call_hooks("write_file", {"path": str(path), "content": "x"})[0]


def test_folder_grant_covers_siblings_only(gate, tmp_path):
    state, prompts = gate
    proj, outside = tmp_path / "proj", tmp_path / "outside"
    (proj / "sub").mkdir(parents=True)
    outside.mkdir()
    os.symlink(outside, proj / "link")

    state["reply"] = "folder"
    assert _write(proj / "a.txt") is None
    description, kwargs = prompts[-1]
    assert os.path.realpath(proj / "a.txt") in description
    assert kwargs["allow_session"] is True and kwargs["allow_permanent"] is False

    state["reply"] = "deny"
    asked = len(prompts)
    assert _write(proj / "b.txt") is None            # sibling: covered, no card
    assert _write(proj / "sub" / "c.txt") is None    # below the folder: covered
    assert len(prompts) == asked

    for escape in (proj / ".." / "outside" / "d.txt", proj / "link" / "e.txt", proj / ".scout" / "config.yaml",
                   proj / ".env"):
        assert _write(escape) is not None, escape    # asked again, and the reply (deny) blocks it
    assert len(prompts) == asked + 3                 # .env never reaches a card: hard-blocked by policy
    assert not any(k.startswith("plugin_rule:nemoclaw.write.folder:") and k.endswith("outside")
                   for k in approval._session_approved.get("sess-folder-scope", set()))
    assert not approval._is_permanently_approved(f"plugin_rule:nemoclaw.write.folder:{os.path.realpath(proj)}")
