"""Without OpenShell, terminal/file/code calls are refused with the fix, never run on the host.

The default terminal backend is the OpenShell sandbox; with OpenShell missing every call used to come
back as a bare "not installed" the model could only repeat. The refusal now carries the install command
and the explicit unsandboxed opt-out (``terminal.backend: local``), and still runs nothing.
"""

from agent import nemoclaw_guardrails
from agent.agent_bridge import sandboxes


def test_missing_openshell_refusal_names_the_fix_and_runs_nothing(monkeypatch):
    def missing():
        raise sandboxes.SandboxUnavailable("OpenShell is required and the `openshell` program is not installed")

    ran = []
    monkeypatch.setattr(sandboxes, "openshell", missing)
    monkeypatch.setattr(sandboxes, "exec_in", lambda *args, **kwargs: ran.append(args))

    result = nemoclaw_guardrails.OpenShellEnvironment(cwd="/sandbox").execute("echo hi")

    assert result["returncode"] == 127 and not ran
    assert nemoclaw_guardrails.openshell_install_command() in result["output"]
    assert "terminal.backend: local" in result["output"]
