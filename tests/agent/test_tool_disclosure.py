"""Progressive tool disclosure is chosen per route from provider capability data.

On the native Anthropic route every tool is sent, the deferrable ones with ``defer_loading``, plus
the server tool search tool — Scout's bridge tools are not — and the request's tool list is
byte-stable for the conversation. Server-side blocks (tool-search results, compaction summaries)
survive a reload from state.db (A -> reload -> B). Other routes keep the bridge unchanged.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from anthropic._models import construct_type
from anthropic.types import Message

import model_tools  # noqa: F401  (registers the built-in tools the deferral policy reads)
from agent.anthropic_adapter import build_anthropic_kwargs
from agent.tool_disclosure import ANTHROPIC_TOOL_SEARCH_TOOL, request_tools, resolve_strategy, search_guidance
from agent.transports.anthropic import AnthropicTransport
from tools.tool_search import bridge_tool_schemas


def _tool(name: str) -> dict:
    return {"type": "function", "function": {"name": name, "description": f"{name} tool",
                                             "parameters": {"type": "object", "properties": {}}}}


def _agent(provider="anthropic", model="claude-sonnet-5-5", api_mode="anthropic_messages", tools=()):
    tools = list(tools)
    return SimpleNamespace(provider=provider, model=model, api_mode=api_mode, _anthropic_base_url=None,
                           tools=tools, valid_tool_names={t["function"]["name"] for t in tools},
                           enabled_toolsets=None, disabled_toolsets=None)


@pytest.fixture
def served(monkeypatch, tmp_path):
    home = tmp_path / ".scout"
    home.mkdir()
    monkeypatch.setenv("SCOUT_HOME", str(home))
    hidden: list = []  # what the bridge assembly hid out of agent.tools
    monkeypatch.setattr(model_tools, "get_tool_definitions", lambda **_kw: list(hidden))
    return hidden


def _request(agent, cache_marker=True) -> dict:
    sent = [dict(t) for t in agent.tools]
    if cache_marker:
        sent[-1]["cache_control"] = {"type": "ephemeral"}
    tools, tool_search = request_tools(agent, sent)
    messages = [{"role": "system", "content": "You are Scout."}, {"role": "user", "content": "hi"}]
    return build_anthropic_kwargs(agent.model, messages, tools, None, None, tool_search=tool_search,
                                  tool_search_guidance=search_guidance(agent) if tool_search else None)


def test_native_route_defers_all_but_always_loaded_and_freezes_the_list(served):
    """Also: the system prompt tells the model which deferred tools exist and to search before
    claiming one is missing (a model never searches for what it does not know exists)."""
    served[:] = [_tool("session_search")]  # deferred by the bridge, so not in agent.tools
    agent = _agent(tools=[_tool("terminal"), _tool("memory"), _tool("web_search"), _tool("skill_view"),
                          *bridge_tool_schemas(1, listing="- session_search")])
    first = _request(agent)

    names = [t["name"] for t in first["tools"]]
    assert ANTHROPIC_TOOL_SEARCH_TOOL in first["tools"] and "tool_search" not in names  # no Scout bridge
    deferred = {t["name"] for t in first["tools"] if t.get("defer_loading")}
    assert deferred == {"web_search", "skill_view", "session_search"}
    loaded = [t for t in first["tools"] if not t.get("defer_loading")]
    assert {t["name"] for t in loaded} == {"terminal", "memory", "tool_search_tool_bm25"}
    assert names.index("tool_search_tool_bm25") == len(loaded) - 1  # loaded tools, search tool, deferred
    assert not any("cache_control" in t for t in first["tools"] if t.get("defer_loading"))
    assert any("cache_control" in t for t in loaded)
    assert deferred <= agent.valid_tool_names  # a tool loaded by search is callable by its own name

    guidance = first["system"][-1]["text"]
    assert "tool_search_tool_bm25" in guidance
    assert all(name in guidance for name in deferred)
    assert json.dumps(_request(agent)["system"]) == json.dumps(first["system"])

    served.append(_tool("aaa_late_tool"))  # registered mid-session
    later = _request(agent)
    assert json.dumps(later["tools"]) == json.dumps(first["tools"])
    assert json.dumps(later["system"]) == json.dumps(first["system"])
    assert "aaa_late_tool" not in json.dumps(later)


def test_other_routes_keep_the_bridge_and_a_plugin_can_declare_native(served, monkeypatch):
    bridge = [_tool("terminal"), *bridge_tool_schemas(3)]
    for agent in (_agent(provider="openrouter", api_mode="chat_completions", tools=bridge),
                  _agent(model="claude-3-5-haiku-20241022", tools=bridge)):  # no server tool search
        assert resolve_strategy(agent) == "bridge"
        assert request_tools(agent, bridge) == (bridge, False)

    import providers
    profile = SimpleNamespace(native_tool_disclosure="native_anthropic")
    real = providers.get_provider_profile
    monkeypatch.setattr(providers, "get_provider_profile", lambda name: profile if name == "acme" else real(name))
    assert resolve_strategy(_agent(provider="acme", tools=bridge)) == "native_anthropic"


def _response(content: list) -> Message:
    return construct_type(type_=Message, value={
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5", "content": content,
        "stop_reason": "tool_use", "usage": {"input_tokens": 1, "output_tokens": 1}})


def test_server_blocks_survive_a_reload_from_state_db(served, tmp_path):
    from agent.anthropic_context_management import anthropic_context_management
    from scout_state import SessionDB

    summary = "Summary: migrating billing; the user wants Slack updates."
    captured = AnthropicTransport().normalize_response(_response([
        {"type": "compaction", "content": summary},
        {"type": "text", "text": "Let me find a Slack tool."},
        {"type": "server_tool_use", "id": "srvtoolu_1", "name": "tool_search_tool_bm25",
         "input": {"query": "slack send message"}},
        {"type": "tool_search_tool_result", "tool_use_id": "srvtoolu_1", "content": {
            "type": "tool_search_tool_search_result",
            "tool_references": [{"type": "tool_reference", "tool_name": "session_search"}]}},
        {"type": "tool_use", "id": "toolu_1", "name": "session_search", "input": {"query": "billing"}},
    ]))
    turn = {"role": "assistant", "content": captured.content,
            "tool_calls": [{"id": "toolu_1", "type": "function",
                            "function": {"name": "session_search", "arguments": '{"query": "billing"}'}}],
            "anthropic_content_blocks": captured.provider_data["anthropic_content_blocks"],
            "anthropic_server_blocks": captured.provider_data["anthropic_server_blocks"]}
    history = [{"role": "user", "content": "update slack on the billing migration"}, turn,
               {"role": "tool", "tool_call_id": "toolu_1", "content": "found 2 sessions"}]
    agent = _agent(tools=[_tool("terminal")])
    agent.compression_enabled, agent._anthropic_native_context_mode = True, "auto"
    agent.context_compressor = SimpleNamespace(threshold_tokens=500_000)

    def server_view(messages):  # what the API is sent: server blocks of the request, in order
        tools, tool_search = request_tools(agent, list(agent.tools))
        kwargs = build_anthropic_kwargs(agent.model, messages, tools, None, None, tool_search=tool_search,
                                        context_management=anthropic_context_management(agent, messages))
        assert "compact_20260112" in json.dumps(kwargs["extra_body"]["context_management"])
        blocks = [b for m in kwargs["messages"] for b in m["content"] if isinstance(m["content"], list)]
        return [b for b in blocks if b["type"] in ("compaction", "server_tool_use", "tool_search_tool_result")]

    live = server_view(history)  # A: the live session

    db = SessionDB(tmp_path / "state.db")
    db.create_session("s1", source="cli")
    db.append_messages_batch("s1", history)
    reloaded = db.get_messages_as_conversation("s1")  # B: a session rebuilt from disk
    assert not any("anthropic_content_blocks" in m for m in reloaded)  # raw ordered blocks never persist

    assert server_view(reloaded) == live
    assert [b["type"] for b in live] == ["compaction", "server_tool_use", "tool_search_tool_result"]
