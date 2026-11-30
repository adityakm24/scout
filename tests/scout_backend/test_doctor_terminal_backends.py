"""Invariants for the terminal-backend doctor lines (tools-runtime-30): each failure names the backend in
plain words and points at `scout setup terminal`, never at raw TERMINAL_* env vars."""

import pytest

from scout_backend import doctor_tools

@pytest.fixture
def issues():
    return []

def _joined(capsys) -> str:
    return capsys.readouterr().out

def test_docker_backend_ready_when_only_podman_resolves(monkeypatch, capsys, issues):
    """A podman-only machine runs the 'docker' backend, so doctor reports Podman as ready."""
    monkeypatch.setattr(doctor_tools, "find_docker", lambda: "/usr/bin/podman")
    probed: list[list[str]] = []
    monkeypatch.setattr(doctor_tools, "_run_ok", lambda cmd, timeout, **kw: probed.append(cmd) or True)
    doctor_tools._check_docker_backend("docker", False, issues)
    out = _joined(capsys)
    assert "Podman (reachable)" in out
    assert not issues
    assert probed == [["/usr/bin/podman", "version"]]


def test_configured_openshell_backend_is_checked_without_terminal_env(monkeypatch, capsys):
    """The backend config.yaml selects is what doctor checks, even when TERMINAL_ENV was never exported."""
    import tools.terminal_tool as terminal_tool
    from agent import nemoclaw_guardrails
    from agent.agent_bridge import sandboxes
    from scout_constants import get_scout_home

    def missing():
        raise sandboxes.SandboxUnavailable("OpenShell is required and the `openshell` program is not installed")

    get_scout_home().mkdir(parents=True, exist_ok=True)
    (get_scout_home() / "config.yaml").write_text("terminal:\n  backend: openshell\n", encoding="utf-8")
    monkeypatch.delenv("TERMINAL_ENV", raising=False)
    monkeypatch.setattr(terminal_tool, "_terminal_config_bridge_attempted", False)
    monkeypatch.setattr(sandboxes, "openshell", missing)

    finding = doctor_tools._check_terminal_backend(False)

    assert any(nemoclaw_guardrails.openshell_install_command() in issue for issue in finding.issues)
