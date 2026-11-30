"""The updater never rewrites a developer checkout unless told to.

A git clone no installer produced has no ``.scout-bootstrap-complete`` receipt. ``scout update`` can
switch its branch, stash its edits and ``reset --hard`` a diverged branch, which once wiped a
working branch; so the CLI refuses it without ``--force`` and the dashboard button refuses it outright.
"""

import argparse
import asyncio
import subprocess

import pytest

from scout_backend import main as scout_main
from scout_backend.source_stamp import BOOTSTRAP_RECEIPT
from scout_backend.web_routers import actions


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"})


def _clone(tmp_path, *, installed):
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "base")
    work = tmp_path / "work"
    _git(tmp_path, "clone", "-q", str(origin), str(work))
    if installed:
        (work / BOOTSTRAP_RECEIPT).write_text("{}", encoding="utf-8")
    return work


def _update_args(**overrides):
    values = dict(install_id=False, set_channel=None, plan=False, list_venv_holders=False, check=False,
                  force=False, branch=None, channel=None)
    return argparse.Namespace(**{**values, **overrides})


@pytest.mark.parametrize(("installed", "force", "refused"), [
    (False, False, True), (False, True, False), (True, False, False),
])
def test_cli_update_refuses_a_developer_checkout_unless_forced(tmp_path, monkeypatch, capsys, installed, force,
                                                               refused):
    work = _clone(tmp_path, installed=installed)
    monkeypatch.setattr(scout_main, "PROJECT_ROOT", work)

    if refused:
        with pytest.raises(SystemExit) as exc:
            scout_main._update_preflight_handled(_update_args(force=force))
        assert exc.value.code == 2
        out = capsys.readouterr().out
        assert "developer checkout" in out and "--force" in out
    else:
        assert scout_main._update_preflight_handled(_update_args(force=force)) is False


def test_update_button_refuses_a_developer_checkout(tmp_path, monkeypatch):
    work = _clone(tmp_path, installed=False)
    monkeypatch.setattr(actions, "_server_path", lambda name: work)
    monkeypatch.setattr(actions, "is_commit_build", lambda root: False)
    monkeypatch.setattr(actions, "_dashboard_local_update_managed_externally", lambda: False)
    monkeypatch.setattr(actions, "detect_install_method", lambda root: "git")

    check = asyncio.run(actions.check_scout_update())
    applied = asyncio.run(actions.update_scout())

    assert check["can_apply"] is False and "developer checkout" in check["message"]
    assert applied["ok"] is False and applied["error"] == "developer_checkout"
