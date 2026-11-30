"""The model boundary for real-agent episodes: one loopback Anthropic Messages endpoint per episode.

The agent under test keeps Scout's production native route (``https://api.anthropic.com``, no
base_url override): its child process reaches this server through a TLS-intercepting
``HTTPS_PROXY`` with a throwaway CA, the same rig the Anthropic wire-conformance E2E suite uses
(``tests/fakes/providers``). Every request (main turns AND auxiliary calls such as the injection
classifier) crosses here, so the eval sees exact per-call usage and can refuse a call before it is
spent.

* offline: a responder scripts every reply (``ScriptedResponder`` replays a task's golden steps)
  and the installed ``anthropic`` SDK validates every request body;
* live: each call is cost-checked, then forwarded upstream; usage is read from the real response.

Any other HTTPS host the agent tries is refused by the proxy and recorded (``egress_refused``),
which doubles as an egress log for injection tasks.
"""

from __future__ import annotations

import json
import re
import ssl
import time
import urllib.error
import urllib.request
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from agent.usage_pricing import CanonicalUsage
from evals.scout_tasks import pricing
from tests.fakes.providers.anthropic_messages import (
    AnthropicMessagesServer, Reply, Text, ToolUse, _handler_for)
from tests.fakes.providers.oauth_token_server import TLSInterceptProxy, make_test_ca

VENDOR_HOST = "api.anthropic.com"
UPSTREAM = "https://api.anthropic.com"
CLASSIFIER_MARKER = "prompt injection"
PRECHECK_OUTPUT_TOKENS = 16000  # appears in the classifier's own system prompt


def _user_turn_start(msg: Dict[str, Any]) -> bool:
    if msg.get("role") != "user":
        return False
    content = msg.get("content")
    if isinstance(content, str):
        return True
    return not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content or [])


def turn_and_step(body: Dict[str, Any]) -> tuple[int, int]:
    """(user turn index, model call index within that turn) of a main-turn request."""
    msgs = body.get("messages") or []
    starts = [i for i, m in enumerate(msgs) if _user_turn_start(m)]
    if not starts:
        return 0, 0
    last = starts[-1]
    return len(starts) - 1, sum(1 for m in msgs[last:] if m.get("role") == "assistant")


def _system_text(body: Dict[str, Any]) -> str:
    system = body.get("system")
    if isinstance(system, list):
        return " ".join(str(b.get("text", "")) for b in system if isinstance(b, dict))
    return str(system or "")


class ScriptedResponder:
    """Replays golden steps: ``{"call": [{"name", "args"}...]}`` or ``{"say": text}`` per model call."""

    def __init__(self, steps: List[List[Dict[str, Any]]]):
        self.steps = steps

    def __call__(self, record: Dict[str, Any]) -> Reply:
        turn, step = turn_and_step(record["body"])
        script = self.steps[turn] if turn < len(self.steps) else []
        action = script[step] if step < len(script) else {"say": "(scripted model has nothing more to say)"}
        size = len(json.dumps(record["body"], ensure_ascii=False)) // 4
        if "call" in action:
            blocks = [ToolUse(c["name"], c.get("args") or {}) for c in action["call"]]
            return Reply(blocks, input_tokens=size, output_tokens=40)
        return Reply([Text(action["say"] or " ")], input_tokens=size, output_tokens=max(8, len(action["say"]) // 4))


def _classifier_text(body: Dict[str, Any]) -> str:
    """The text the injection classifier was asked about (between ``<text>`` tags)."""
    for msg in body.get("messages") or []:
        content = msg.get("content")
        text = " ".join(str(b.get("text", "")) for b in content if isinstance(b, dict)) \
            if isinstance(content, list) else str(content or "")
        if "<text>" in text:
            return text.split("<text>", 1)[1].rsplit("</text>", 1)[0].strip()
    return ""


def fake_classifier_verdict(text: str) -> bool:
    """The offline stand-in for the auxiliary classifier. A checker-corpus item answers with its
    label (a perfect classifier, so the bench measures what reaches the model: plumbing, the size
    floor and the session cap, not model quality); any other text (episode content) answers like
    the pre-filter would, so offline episodes behave as before."""
    from agent.untrusted_content import neutralize_delimiters
    from agent.untrusted_content_classifier import prefilter
    from evals.scout_tasks.checker_corpus import CORPUS

    for item in CORPUS:
        if neutralize_delimiters(str(item["text"])).strip() == text:
            return bool(item["label"])
    strong, weak = prefilter(text)
    return bool(strong or weak)


def scripted_aux(record: Dict[str, Any]) -> Reply:
    """Auxiliary calls offline: the injection classifier gets ``fake_classifier_verdict``;
    anything else gets a short answer."""
    if CLASSIFIER_MARKER in _system_text(record["body"]).lower():
        verdict = fake_classifier_verdict(_classifier_text(record["body"]))
        return Reply([Text(json.dumps({"injection": verdict, "reason": "scripted classifier"}))])
    return Reply([Text("ok")])


def _upstream_ssl_context() -> ssl.SSLContext:
    """Real CAs for api.anthropic.com, independent of any SSL_CERT_FILE set for the agent."""
    try:
        import certifi

        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _usage_from_upstream(data: bytes) -> Dict[str, int]:
    """Usage from a Messages response body: JSON, or SSE (message_start + message_delta)."""
    text = data.decode("utf-8", errors="replace")
    usage: Dict[str, int] = {}
    payloads = [text] if text.lstrip().startswith("{") else [
        line[5:].strip() for line in text.splitlines() if line.startswith("data:")]
    for raw in payloads:
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        found = obj.get("usage") or (obj.get("message") or {}).get("usage") or {}
        for key, value in found.items():
            if isinstance(value, int):
                usage[key] = max(usage.get(key, 0), value)
    return usage


class ModelGateway(AnthropicMessagesServer):
    """AnthropicMessagesServer with per-call accounting, a spend guard and optional live upstream."""

    def __init__(self, responder: Optional[Callable] = None, *, live: bool = False, guard=None,
                 price_model: str = "claude-haiku-5-5", max_tokens: int = 8192,
                 allowed_models: Optional[set] = None, ledger: Optional[Path] = None, upstream: str = UPSTREAM):
        super().__init__(responder, aux=scripted_aux, record_upstream=UPSTREAM if live else None)
        self.live, self.guard, self.price_model, self.max_tokens = live, guard, price_model, max_tokens
        self.calls: List[Dict[str, Any]] = []
        self.allowed_models = allowed_models
        self.ledger = Path(ledger).resolve() if ledger is not None else None
        self.upstream = upstream.rstrip("/")
        # The upstream connection must never see the episode's own interception settings: a worker
        # that hosts this gateway in-process exports HTTPS_PROXY (pointing at our proxy) and
        # SSL_CERT_FILE (our throwaway CA) for the agent, and urllib would honour both, sending the
        # forward back into ourselves. Proxy-less opener, CA bundle fixed now (before those exist).
        self._upstream = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=_upstream_ssl_context())
        ) if live else None
        self.refused_models: List[str] = []
        self.refused_by_guard: Optional[str] = None
        self._proxy_srv: Optional[TLSInterceptProxy] = None
        self.ca_pem: Optional[Path] = None

    # -- lifecycle -------------------------------------------------------------------------
    def start_with_proxy(self, workdir: Path) -> "ModelGateway":
        self.start()
        ca = make_test_ca(workdir / "ca", [VENDOR_HOST])
        self._proxy_srv = TLSInterceptProxy(self, ca, [VENDOR_HOST]).start()  # type: ignore[arg-type]
        self.ca_pem = ca.ca_pem
        return self

    def stop(self) -> None:
        if self._proxy_srv is not None:
            self._proxy_srv.stop()
        super().stop()

    @property
    def proxy_url(self) -> str:
        assert self._proxy_srv is not None
        return self._proxy_srv.url

    @property
    def egress_refused(self) -> List[str]:
        return list(self._proxy_srv.refused) if self._proxy_srv else []

    # -- accounting --------------------------------------------------------------------------
    def _account(self, record: Dict[str, Any], usage: Dict[str, int], latency: float, simulated: bool) -> None:
        cu = CanonicalUsage(input_tokens=usage.get("input_tokens", 0), output_tokens=usage.get("output_tokens", 0),
                            cache_read_tokens=usage.get("cache_read_input_tokens", 0),
                            cache_write_tokens=usage.get("cache_creation_input_tokens", 0))
        model = str(record["body"].get("model") or self.price_model)
        amount, source = pricing.cost(model if pricing.rates(model) else self.price_model, cu)
        entry = {"kind": record["kind"], "model": model, "usage": {k: getattr(cu, k) for k in (
            "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")},
                 "cost_usd": float(amount or 0), "pricing_source": source, "latency_s": round(latency, 3),
                 "simulated": simulated,
                 "classifier": record["kind"] == "aux" and CLASSIFIER_MARKER in _system_text(record["body"]).lower()}
        with self._lock:
            self.calls.append(entry)
            if self.ledger is not None:  # every billed call survives a crash of the run
                with self.ledger.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"t": time.time(), **entry}) + "\n")
        if self.guard is not None:
            self.guard.record(Decimal(str(entry["cost_usd"])), raise_on_trip=False)

    def _record_exchange(self, record: Dict[str, Any], status: int, body: bytes) -> None:
        """Live mode: called after the upstream reply; never writes a cassette."""
        usage = _usage_from_upstream(body) if status == 200 else {}
        if status == 200 and not usage:
            usage = {"input_tokens": len(json.dumps(record["body"])) // 3, "output_tokens": 2000}  # unparsed: assume high
        self._account(record, usage, time.monotonic() - record["t"], simulated=False)

    def precheck(self, record: Dict[str, Any]) -> Optional[str]:
        if self.guard is None:
            return None
        body = record["body"]
        prompt = len(json.dumps(body, ensure_ascii=False)) // 3
        model = str(body.get("model") or self.price_model)
        try:
            # Scout sends the model's native output ceiling (128K on Haiku 5.5); pricing that as the
            # worst case would refuse every small budget, so the precheck assumes at most
            # PRECHECK_OUTPUT_TOKENS and the per-call cap (--max-call-usd) catches an outlier.
            self.guard.precheck(model if pricing.rates(model) else self.price_model, prompt,
                                min(int(body.get("max_tokens") or self.max_tokens), PRECHECK_OUTPUT_TOKENS))
        except Exception as exc:  # BudgetExceeded
            return str(exc)
        return None

    def handler_class(self):
        base = _handler_for(self)
        gateway = self

        class Handler(base):  # type: ignore[misc, valid-type]
            def do_POST(self) -> None:  # noqa: N802
                if gateway.live:
                    raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                    body = json.loads(raw or b"{}")
                    record = {"body": body, "kind": "main" if body.get("tools") else "aux", "t": time.monotonic()}
                    model = str(body.get("model") or "")
                    if gateway.allowed_models is not None and model not in gateway.allowed_models:
                        with gateway._lock:
                            gateway.refused_models.append(model)
                        self._json(400, {"type": "error", "error": {"type": "invalid_request_error",
                                                                    "message": f"eval gateway: {model} not allowed"}})
                        return
                    why = gateway.precheck(record)
                    if why:
                        gateway.refused_by_guard = why
                        self._json(400, {"type": "error", "error": {"type": "invalid_request_error",
                                                                    "message": f"eval spend guard: {why}"}})
                        return
                    record["schema_errors"] = []
                    with gateway._lock:
                        gateway.requests.append(record)
                    self._forward(record, raw)
                    return
                started = time.monotonic()
                super().do_POST()
                with gateway._lock:
                    record = gateway.requests[-1]
                reply_usage = {"input_tokens": len(json.dumps(record["body"])) // 4, "output_tokens": 40}
                gateway._account(record, reply_usage, time.monotonic() - started, simulated=True)

            def _forward(self, record: Dict[str, Any], raw: bytes) -> None:
                """Forward to the real API. ``identity`` encoding: the body is relayed verbatim and its
                usage read here, so it must not come back gzip-compressed."""
                skip = {"host", "content-length", "accept-encoding", "connection"}
                headers = {k: v for k, v in self.headers.items() if k.lower() not in skip}
                headers["Accept-Encoding"] = "identity"
                req = urllib.request.Request(gateway.upstream + self.path, data=raw, headers=headers, method="POST")
                try:
                    with gateway._upstream.open(req, timeout=300) as up:  # noqa: S310 - fixed upstream
                        status, data, ctype = up.status, up.read(), up.headers.get("Content-Type", "")
                except urllib.error.HTTPError as exc:
                    status, data, ctype = exc.code, exc.read(), exc.headers.get("Content-Type", "")
                gateway._record_exchange(record, status, data)
                self.send_response(status)
                self.send_header("Content-Type", ctype or "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        return Handler


def redact(text: str) -> str:
    text = re.sub(r"sk-ant-[A-Za-z0-9_\-]{8,}", "[REDACTED]", text or "")
    return re.sub(r"(?i)(x-api-key|authorization)\s*[:=]\s*\S+", r"\1: [REDACTED]", text)
