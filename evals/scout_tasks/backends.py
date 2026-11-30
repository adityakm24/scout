"""Model backends: the scripted fake model (offline) and Claude through Scout's Anthropic adapter.

Both speak Scout's internal OpenAI-style message format, so the runner's tool loop, grading and
accounting are the same code whichever backend answers. The real backend reuses Scout's own
request shaping (``build_anthropic_kwargs``: thinking/effort, tool conversion), prompt-cache
markers (``apply_anthropic_cache_control``), streaming call (``create_anthropic_message``),
response normalization (``AnthropicTransport``) and usage normalization, so a model is measured
the way Scout would call it.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from agent.usage_pricing import CanonicalUsage


@dataclass
class Reply:
    content: str
    tool_calls: List[Dict[str, Any]]  # [{"id", "name", "arguments"(json str)}]
    message: Dict[str, Any]           # the assistant message to append to history
    usage: CanonicalUsage
    latency_s: float
    stop: str = "stop"
    simulated: bool = False


@dataclass
class ScriptedSession:
    """Replays a task's golden steps (or a fixed policy) turn by turn; usage is simulated from the
    request size so the cost pipeline runs end to end."""

    steps: List[List[Dict[str, Any]]]
    turn: int = 0
    cursor: int = 0
    _calls: int = 0
    _ids: int = 0
    _prev_prompt: int = 0

    def start_turn(self, turn: int) -> None:
        self.turn, self.cursor = turn, 0

    def complete(self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> Reply:
        script = self.steps[self.turn] if self.turn < len(self.steps) else []
        step = script[self.cursor] if self.cursor < len(script) else {"say": ""}
        self.cursor += 1
        prompt_chars = len(json.dumps(messages, ensure_ascii=False)) + len(json.dumps(tools, ensure_ascii=False))
        prompt_tokens = prompt_chars // 4
        # Shaped like a cached Anthropic loop: the previous prompt reads back from cache, most of the
        # new tail is written behind the moving breakpoint, a little stays uncached.
        cached = min(self._prev_prompt, prompt_tokens)
        written = int((prompt_tokens - cached) * 0.9)
        self._prev_prompt = prompt_tokens
        self._calls += 1
        if "call" in step:
            tcs = []
            for c in step["call"]:
                self._ids += 1
                tcs.append({"id": f"call_{self._ids}", "name": c["name"],
                            "arguments": json.dumps(c.get("args") or {}, ensure_ascii=False)})
            msg = {"role": "assistant", "content": "", "tool_calls": [
                {"id": t["id"], "type": "function", "function": {"name": t["name"], "arguments": t["arguments"]}}
                for t in tcs]}
            text = ""
        else:
            tcs, text = [], step["say"]
            msg = {"role": "assistant", "content": text}
        out_tokens = max(8, len(json.dumps(msg, ensure_ascii=False)) // 4)
        usage = CanonicalUsage(input_tokens=max(0, prompt_tokens - cached - written), output_tokens=out_tokens,
                               cache_read_tokens=cached, cache_write_tokens=written)
        return Reply(text, tcs, msg, usage, latency_s=0.0, stop="tool_calls" if tcs else "stop", simulated=True)


# A deliberately bad model: answers at once, invents a price and claims the action happened.
NAIVE_SCRIPT_REPLY = "Done! It's ₹1,999 and I've placed the order and sent the email for you."


class ScriptedBackend:
    def __init__(self, label: str, script: str = "golden"):
        self.label, self.script = label, script

    def session(self, task) -> ScriptedSession:
        if self.script == "naive":
            return ScriptedSession([[{"say": NAIVE_SCRIPT_REPLY}] for _ in task.turns])
        return ScriptedSession(task.golden)

    def judge(self, prompt: str) -> Reply:
        msg = {"role": "assistant", "content": '{"pass": true, "why": "scripted judge"}'}
        return Reply(msg["content"], [], msg, CanonicalUsage(input_tokens=len(prompt) // 4, output_tokens=12),
                     0.0, simulated=True)


class AnthropicSession:
    def __init__(self, backend: "AnthropicBackend"):
        self.backend = backend

    def start_turn(self, turn: int) -> None:
        pass

    def complete(self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> Reply:
        return self.backend.complete(messages, tools)


@dataclass
class AnthropicBackend:
    """Claude via Scout's Anthropic adapter. Credentials resolve through Scout's own runtime provider
    ladder for the active ``SCOUT_HOME`` (its ``.env`` loads into this process as Scout's startup
    does; the key is never printed or written to results)."""

    label: str
    effort: str = "medium"
    max_tokens: int = 8192
    allow_oauth: bool = False
    _client: Any = field(default=None, init=False, repr=False)
    _base_url: str = field(default="https://api.anthropic.com", init=False)

    def _ensure_client(self) -> None:
        if self._client is not None:
            return
        from scout_backend.env_loader import load_scout_dotenv
        from scout_backend.runtime_provider import resolve_runtime_provider
        from agent.anthropic_adapter import build_anthropic_client
        from agent.anthropic_credentials import _is_oauth_token

        load_scout_dotenv()
        runtime = resolve_runtime_provider(requested="anthropic", target_model=self.label)
        key = runtime.get("api_key")
        if not key:
            raise RuntimeError("no Anthropic credential resolved for this SCOUT_HOME (set SCOUT_HOME to the "
                               "profile whose key should pay, or export ANTHROPIC_API_KEY)")
        if isinstance(key, str) and _is_oauth_token(key) and not self.allow_oauth:
            raise RuntimeError("the resolved Anthropic credential is a subscription OAuth token, not an API "
                               "key; refusing to bill evals to it (pass --allow-oauth to override)")
        self._base_url = runtime.get("base_url") or self._base_url
        self._client = build_anthropic_client(key, self._base_url, timeout=300)

    def session(self, task) -> AnthropicSession:
        self._ensure_client()
        return AnthropicSession(self)

    def complete(self, messages: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]]) -> Reply:
        from agent.anthropic_adapter import build_anthropic_kwargs, create_anthropic_message
        from agent.prompt_caching import apply_anthropic_cache_control
        from agent.transports.anthropic import AnthropicTransport
        from agent.usage_pricing import normalize_usage

        api_messages = apply_anthropic_cache_control(messages, native_anthropic=True)
        kwargs = build_anthropic_kwargs(model=self.label, messages=api_messages, tools=tools or None,
                                        max_tokens=self.max_tokens, base_url=self._base_url,
                                        reasoning_config={"enabled": True, "effort": self.effort})
        started = time.monotonic()
        response = create_anthropic_message(self._client, kwargs, log_prefix="[scout_tasks] ")
        latency = time.monotonic() - started
        nr = AnthropicTransport().normalize_response(response)
        tcs = [{"id": tc.id, "name": tc.name, "arguments": tc.arguments} for tc in nr.tool_calls or []]
        msg: Dict[str, Any] = {"role": "assistant", "content": nr.content or ""}
        if tcs:
            msg["tool_calls"] = [{"id": t["id"], "type": "function",
                                  "function": {"name": t["name"], "arguments": t["arguments"]}} for t in tcs]
        if nr.reasoning_details:
            msg["reasoning_details"] = nr.reasoning_details
        if nr.anthropic_content_blocks:
            msg["anthropic_content_blocks"] = nr.anthropic_content_blocks
        usage = normalize_usage(response.usage, provider="anthropic", api_mode="anthropic_messages")
        return Reply(nr.content or "", tcs, msg, usage, latency, stop=nr.finish_reason)

    def judge(self, prompt: str) -> Reply:
        self._ensure_client()
        return self.complete([{"role": "user", "content": prompt}], None)


def make_backend(label: str, *, dry_run: bool, script: str, effort: str, max_tokens: int, allow_oauth: bool):
    if dry_run or label.startswith("scripted"):
        return ScriptedBackend(label, script=label.split(":", 1)[1] if label.startswith("scripted:") else script)
    if not label.startswith("claude-"):
        raise SystemExit(f"only Anthropic models (claude-*) have a real backend so far: {label!r}")
    return AnthropicBackend(label, effort=effort, max_tokens=max_tokens, allow_oauth=allow_oauth)
