"""tools[] renders BEFORE system and messages, so once a conversation has sent a request even a
tail-appended tool re-prefills the whole cached history. A tool that registers mid-session (a
late MCP server, the tool_search bridge appearing with it) waits for the next session; before
the first request it still lands in the snapshot."""

from __future__ import annotations

import json
import types

import pytest

from agent.anthropic_adapter import build_anthropic_kwargs
from agent.turn_context import _refresh_mcp_tools_between_turns
from tools import mcp_tool  # noqa: F401  (the between-turns refresh only runs once MCP is loaded)
from tools.tool_search import bridge_tool_schemas


def _tool(name: str) -> dict:
    return {"type": "function", "function": {"name": name, "description": f"{name} tool",
                                             "parameters": {"type": "object", "properties": {}}}}


def _agent(defs: list) -> types.SimpleNamespace:
    return types.SimpleNamespace(tools=list(defs), valid_tool_names={d["function"]["name"] for d in defs},
                                 enabled_toolsets=None, disabled_toolsets=None, _api_call_count=0)


def _request_tools(agent) -> str:
    kwargs = build_anthropic_kwargs("claude-sonnet-5-5", [{"role": "user", "content": "hi"}], agent.tools, None, None)
    return json.dumps(kwargs["tools"], sort_keys=True)


@pytest.fixture
def live_registry(monkeypatch):
    """Serve ``fresh`` from get_tool_definitions and report every served name as registered."""
    import model_tools
    from tools import mcp_tool_discovery
    from tools.registry import registry

    served: list = []
    monkeypatch.setattr(model_tools, "get_tool_definitions", lambda **_kw: list(served))
    monkeypatch.setattr(mcp_tool_discovery, "has_registered_mcp_tools", lambda: True)
    monkeypatch.setattr(registry, "get_all_entries",
                        lambda: [types.SimpleNamespace(name=d["function"]["name"]) for d in served])
    return served


def test_tools_registered_mid_session_leave_the_request_tools_byte_identical(live_registry):
    base = [_tool("read_file"), _tool("terminal")]
    late = [_tool("aaa_late_mcp_tool"), *bridge_tool_schemas(4, listing="- mcp_srv: aaa_late_mcp_tool")]
    history = [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hello"}]

    agent = _agent(base)
    live_registry[:] = base
    _refresh_mcp_tools_between_turns(agent, history)
    first = _request_tools(agent)

    live_registry[:] = late + base  # a server connected and its tools registered mid-session
    _refresh_mcp_tools_between_turns(agent, history)
    assert _request_tools(agent) == first

    # Before the conversation's first request nothing is cached yet: late arrivals still land.
    fresh_session = _agent(base)
    _refresh_mcp_tools_between_turns(fresh_session, [])
    assert "aaa_late_mcp_tool" in fresh_session.valid_tool_names
