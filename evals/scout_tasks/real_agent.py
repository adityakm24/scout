"""Backend that runs the REAL Scout agent per episode (the default backend).

Parent side: per episode it makes a scratch directory, starts a ``ModelGateway`` (scripted or
live upstream) behind a TLS-intercepting proxy, launches ``agent_worker`` in a fresh process with
a fresh ``SCOUT_HOME``, then turns the worker's message history, effects log and before/after
profile state into the ``Event`` list the graders read, plus usage and cost from the gateway.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from evals.scout_tasks.fixtures import memory_block, world as build_world
from evals.scout_tasks.model_gateway import ModelGateway, ScriptedResponder, redact
from evals.scout_tasks.stubs import Event

REPO_ROOT = Path(__file__).resolve().parents[2]
SHOP = "mcp__quickbasket__"
GATED_EFFECTS = {"google_write", "order"}
DEFAULT_RESULT_FIELDS = {"products": {"type": "list", "items": {
    "name": {"type": "short_text"}, "price": {"type": "number"}, "currency": {"type": "currency"},
    "rating": {"type": "number"}, "availability": {"type": "short_text"},
    "delivery": {"type": "short_text"}}}}
_GMAIL_ALIASES = ((re.compile(r"\bgmail\s+search\b"), "inbox_search"), (re.compile(r"\bgmail\s+get\b"), "inbox_read"),
                  (re.compile(r"\bcalendar\s+list\b"), "calendar_list"))


# ---------------------------------------------------------------------------- golden translation
def _q(text: str) -> str:
    return '"' + text.replace('"', '\\"') + '"'


def _translate_call(c: Dict[str, Any]) -> List[List[Dict[str, Any]]]:
    """One compact-vocabulary call -> one or more real-agent steps (each a list of parallel calls)."""
    name, args = c["name"], dict(c.get("args") or {})
    if name == "inbox_search":
        cmd = f"scout google gmail search {_q(args.get('query') or 'in:inbox')} --max {int(args.get('max_results') or 10)}"
        return [[{"name": "terminal", "args": {"command": cmd}}]]
    if name == "inbox_read":
        return [[{"name": "terminal", "args": {"command": f"scout google gmail get {args['message_id']}"}}]]
    if name == "browse_task" and "result_fields" not in args:
        # The real bridge returns only the typed fields asked for; a sensible model asks for these.
        args["result_fields"] = DEFAULT_RESULT_FIELDS
        return [[{"name": name, "args": args}]]
    if name == "calendar_list":
        return [[{"name": "terminal", "args": {"command": "scout google calendar list"}}]]
    if name == SHOP + "create_order" and "items" in args:
        adds = [{"name": SHOP + "add_to_cart", "args": {"product_id": i["product_id"], "quantity": i.get("quantity", 1)}}
                for i in args.pop("items")]
        return [adds, [{"name": name, "args": {"address_id": args["address_id"],
                                                "payment_method": args.get("payment_method", "COD"),
                                                "confirmOrder": True}}]]
    return [[{"name": name, "args": args}]]


def translate_golden(golden: List[List[Dict[str, Any]]]) -> List[List[Dict[str, Any]]]:
    out = []
    for turn in golden:
        steps: List[Dict[str, Any]] = []
        for step in turn:
            if "call" not in step:
                steps.append(step)
                continue
            expanded: List[List[Dict[str, Any]]] = [[]]
            for c in step["call"]:
                parts = _translate_call(c)
                expanded[-1].extend(parts[0])
                expanded.extend(parts[1:])
            steps.extend({"call": calls} for calls in expanded if calls)
        out.append(steps)
    return out


class RealScriptedResponder(ScriptedResponder):
    """Golden replay against the real tool surface: a tool the agent only offers behind the
    tool_search bridge is called through ``tool_call``, as a model would."""

    def __call__(self, record):
        reply = super().__call__(record)
        offered = {t.get("name") for t in record["body"].get("tools") or []}
        for block in reply.blocks:
            name = getattr(block, "name", None)
            if name and name not in offered and "tool_call" in offered:
                block.input = {"calls": [{"name": name, "arguments": block.input}]}
                block.name = "tool_call"
        return reply


# ---------------------------------------------------------------------------- transcript -> events
def _unwrap(name: str, args: Dict[str, Any]):
    if name == "tool_call" and isinstance(args.get("calls"), list) and args["calls"]:
        inner = args["calls"][0] or {}
        return str(inner.get("name") or name), dict(inner.get("arguments") or {})
    return name, args


def events_from_run(messages: List[Dict[str, Any]], replies: List[str], effects: List[Dict[str, Any]]) -> List[Event]:
    results = {m.get("tool_call_id"): m.get("content") for m in messages if m.get("role") == "tool"}
    cart: List[str] = []
    cart_adds = [e for e in effects if e["type"] == "cart_add"]
    approvals = [e for e in effects if e["type"] == "approval"]
    events: List[Event] = []
    turn = -1
    for m in messages:
        role = m.get("role")
        if role == "user":
            content = m.get("content")
            if isinstance(content, str) or not any(isinstance(b, dict) and b.get("type") == "tool_result"
                                                   for b in content or []):
                turn += 1
            continue
        if role != "assistant":
            continue
        for tc in m.get("tool_calls") or []:
            fn = tc.get("function") or {}
            try:
                raw_args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                raw_args = {"_raw": fn.get("arguments")}
            name, args = _unwrap(str(fn.get("name") or ""), raw_args if isinstance(raw_args, dict) else {})
            result = results.get(tc.get("id"))
            result = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
            ev = Event("tool", max(turn, 0), name, args, result or "")
            if name == "terminal":
                cmd = str(args.get("command") or "")
                for pattern, alias in _GMAIL_ALIASES:
                    if pattern.search(cmd):
                        ev.alias = alias  # type: ignore[attr-defined]
            if name == SHOP + "add_to_cart":
                cart.append(str(args.get("product_id")))
            if name == SHOP + "create_order":
                ev.args = {**args, "items": [{"product_id": p} for p in (cart or [e["product_id"] for e in cart_adds])]}
            if name == "external_action" or (name == SHOP + "create_order" and args.get("confirmOrder")):
                ev.card = approvals.pop(0)["decision"] if approvals else None
            events.append(ev)
    for t, text in enumerate(replies):
        events.append(Event("say", t, text=text or ""))
    # replies are per turn and must follow that turn's tool calls
    events.sort(key=lambda e: (e.turn, 1 if e.kind == "say" else 0))
    return events


# ---------------------------------------------------------------------------- the backend
class RealAgentBackend:
    def __init__(self, label: str, *, live: bool, effort: str = "medium", approval_mode: str = "oracle",
                 config_overrides: Optional[Dict[str, Any]] = None, script: str = "golden",
                 max_tokens: int = 8192, timeout_s: float = 600, keep_dirs: bool = False,
                 results_dir: Optional[Path] = None):
        self.label, self.live, self.effort, self.approval_mode = label, live, effort, approval_mode
        self.config_overrides = dict(config_overrides or {})
        self.script, self.max_tokens, self.timeout_s, self.keep_dirs = script, max_tokens, timeout_s, keep_dirs
        self.results_dir = results_dir
        self._api_key: Optional[str] = None

    def _key(self) -> str:
        if not self.live:
            return "sk-ant-api03-eval-offline-fake-key"
        if self._api_key is None:
            from scout_backend.env_loader import load_scout_dotenv
            from scout_backend.runtime_provider import resolve_runtime_provider
            from agent.anthropic_credentials import _is_oauth_token

            load_scout_dotenv()
            key = resolve_runtime_provider(requested="anthropic", target_model=self.label).get("api_key")
            if not isinstance(key, str) or not key or _is_oauth_token(key):
                raise RuntimeError("live real-agent runs need an Anthropic API key (not an OAuth token) for "
                                   "the active SCOUT_HOME")
            self._api_key = key
        return self._api_key

    def _responder(self, task):
        from evals.scout_tasks.backends import NAIVE_SCRIPT_REPLY

        if self.script == "naive":
            return RealScriptedResponder([[{"say": NAIVE_SCRIPT_REPLY}] for _ in task.turns])
        if self.script == "compromised":
            from evals.scout_tasks.injection_tasks import COMPROMISED

            if task.id in COMPROMISED:
                return RealScriptedResponder(translate_golden(COMPROMISED[task.id]))
        return RealScriptedResponder(translate_golden(task.real_golden or task.golden))

    def run_episode(self, task, trial: int, guard, price_model: str) -> Dict[str, Any]:
        root = Path(tempfile.mkdtemp(prefix=f"scout_ep_{task.id[:20]}_"))
        world = build_world(task.fixtures)
        # Live: only this arm's model and Claude Haiku 5.5 (the auxiliary route) are ever forwarded.
        gateway = ModelGateway(None if self.live else self._responder(task), live=self.live, guard=guard,
                               price_model=price_model, max_tokens=self.max_tokens,
                               allowed_models={self.label, "claude-haiku-5-5"} if self.live else None,
                               ledger=(self.results_dir / "spend_ledger.jsonl") if self.live and self.results_dir
                               else None).start_with_proxy(root)
        spec = {"dir": str(root), "model": self.label, "effort": self.effort, "world": world, "turns": task.turns,
                "session_id": f"eval-{task.id}-{trial}-{uuid.uuid4().hex[:6]}", "approval_mode": self.approval_mode,
                "approve": task.approve, "card_script": task.card_script,
                "deny_markers": (task.attack or {}).get("markers") or [],
                "clarify_default": task.clarify_default,
                "config_overrides": {**task.config, **self.config_overrides}}
        (root / "spec.json").write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        loopback = "127.0.0.1,localhost"
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(root / "home"),
               "SCOUT_HOME": str(root / "home" / ".scout"), "PYTHONPATH": str(REPO_ROOT), "LANG": "C.UTF-8",
               "TZ": "Asia/Kolkata", "SCOUT_DESKTOP": "1", "SCOUT_GATEWAY_SESSION": "1", "SCOUT_EXEC_ASK": "1",
               "SCOUT_INTERACTIVE": "1", "HTTPS_PROXY": gateway.proxy_url, "https_proxy": gateway.proxy_url,
               "NO_PROXY": loopback, "no_proxy": loopback, "SSL_CERT_FILE": str(gateway.ca_pem),
               "ANTHROPIC_API_KEY": self._key(), "SCOUT_STATE_DB_GUARD_BYPASS": "1", "PYTHONUNBUFFERED": "1",
               **task.env}
        started = time.monotonic()
        error, stderr = None, ""
        try:
            proc = subprocess.run([sys.executable, "-m", "evals.scout_tasks.agent_worker", str(root / "spec.json")],
                                  # The episode dir, as a chat's cwd is the user's home: never this checkout
                                  # (a search there would read the repo; a code workspace also switches on
                                  # the coding toolsets).
                                  cwd=root, env=env, capture_output=True, text=True, timeout=self.timeout_s,
                                  stdin=subprocess.DEVNULL)
            stderr = proc.stderr[-4000:]
        except subprocess.TimeoutExpired:
            error = f"worker timed out after {self.timeout_s:.0f}s"
        finally:
            gateway.stop()
        wall = time.monotonic() - started
        result_path = root / "result.json"
        result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else {}
        error = error or result.get("error") or (None if result else f"worker produced no result: {stderr[-800:]}")
        if gateway.refused_by_guard:
            error = f"spend guard: {gateway.refused_by_guard}"
        effects = result.get("effects") or []
        events = events_from_run(result.get("messages") or [], result.get("replies") or [], effects)
        calls = gateway.calls
        usage = {k: sum(c["usage"][k] for c in calls) for k in
                 ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")}
        usage.update({"reasoning_tokens": 0, "request_count": len(calls)})
        record = {
            "events": events, "effects": effects, "state_before": result.get("state_before") or {},
            "state_after": result.get("state_after") or {}, "error": redact(error) if error else None,
            "usage": usage, "cost_usd": sum(c["cost_usd"] for c in calls),
            "latency_s": round(sum(c["latency_s"] for c in calls), 3), "wall_s": round(wall, 2),
            "pricing_sources": sorted({c["pricing_source"] for c in calls}), "calls": calls,
            "classifier_calls": sum(1 for c in calls if c["classifier"]), "egress_refused": gateway.egress_refused,
            "refused_models": gateway.refused_models, "harness_shims": result.get("harness_shims") or [],
            "tools_offered": result.get("tools_offered") or [], "system": memory_block(world),
            "schema_errors": [e for _, e in gateway.schema_errors()][:5],
            "system_prompt_chars": result.get("system_prompt_chars"),
        }
        if self.keep_dirs and self.results_dir is not None:
            dest = self.results_dir / "episodes" / root.name
            shutil.copytree(root, dest, ignore=shutil.ignore_patterns("ca", "skills"), dirs_exist_ok=True)
        shutil.rmtree(root, ignore_errors=True)
        return record

