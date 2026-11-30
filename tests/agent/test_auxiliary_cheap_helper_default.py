"""Unpinned auxiliary tasks on a Claude main route resolve to Claude Haiku (same provider and
credentials); a pinned ``auxiliary.<task>.model`` wins, and a non-Claude main stays on main.

E2E through the real resolution chain (config.yaml in a temp SCOUT_HOME, real provider
registry, real client construction — no network: clients are built, never called).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import agent.auxiliary_client as aux
from agent.auxiliary_client_cheap_default import HAIKU_HELPER_MODEL


def _home(tmp_path, monkeypatch, config_yaml: str, **env: str):
    home = tmp_path / ".scout"
    home.mkdir()
    monkeypatch.setenv("SCOUT_HOME", str(home))
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    (home / "config.yaml").write_text(config_yaml)
    aux.shutdown_cached_clients()
    return home


def test_unpinned_aux_task_on_claude_main_resolves_to_haiku_and_a_pin_wins(tmp_path, monkeypatch):
    _home(tmp_path, monkeypatch,
          "model:\n  provider: anthropic\n  default: claude-sonnet-5-5\n"
          "auxiliary:\n  title_generation:\n    model: claude-sonnet-5-5\n",
          ANTHROPIC_API_KEY="sk-ant-api03-test-not-real")
    main_runtime = {"provider": "anthropic", "model": "claude-sonnet-5-5"}

    client, model = aux.get_text_auxiliary_client("compression", main_runtime=main_runtime)
    assert client is not None and model == HAIKU_HELPER_MODEL

    client, model = aux.get_text_auxiliary_client("title_generation", main_runtime=main_runtime)
    assert client is not None and model == "claude-sonnet-5-5"  # explicit pin wins

    # The background-review fork takes the same default on the parent's own credentials.
    from agent.background_review import _resolve_review_runtime
    parent = SimpleNamespace(
        provider="anthropic", model="claude-sonnet-5-5", _credential_pool=None, request_overrides={},
        max_tokens=None, _current_main_runtime=lambda: {"api_key": "parent-key", "api_mode": "anthropic_messages"})
    runtime = _resolve_review_runtime(parent, {"provider": "auto", "model": ""})
    assert (runtime["provider"], runtime["model"], runtime["api_key"], runtime["routed"]) == (
        "anthropic", HAIKU_HELPER_MODEL, "parent-key", True)


@pytest.mark.parametrize("provider, model, env", [
    ("openrouter", "openai/gpt-5.6", {"OPENROUTER_API_KEY": "sk-or-test-not-real"}),
    # Claude through an aggregator: the helper id is not known to be served there.
    ("openrouter", "anthropic/claude-sonnet-5.5", {"OPENROUTER_API_KEY": "sk-or-test-not-real"}),
])
def test_unpinned_aux_task_stays_on_a_non_anthropic_main(tmp_path, monkeypatch, provider, model, env):
    _home(tmp_path, monkeypatch, f"model:\n  provider: {provider}\n  default: {model}\n", **env)

    client, resolved = aux.get_text_auxiliary_client(
        "compression", main_runtime={"provider": provider, "model": model})

    assert client is not None and resolved == model
