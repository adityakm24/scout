"""The outside world for one real-agent episode, faked at the lowest seam that keeps Scout's own
wrappers, guards and approval gates running. Imported only inside the episode's worker process.

| Outside world            | Seam                                                   | Still real                                  |
|--------------------------|--------------------------------------------------------|---------------------------------------------|
| Gmail / Calendar reads   | ``tools.terminal_tool._acquire_env`` (the sandbox)     | terminal guards, NemoClaw output hook,      |
|                          | answers ``scout google gmail|calendar ...``            | untrusted ``email`` envelope + classifier   |
| Email send/draft/reply,  | ``tools.external_action_tool._SCRIPT`` -> fake script  | approval card, argv building                |
| calendar writes          | (records the write as an effect)                       |                                             |
| Web (Browser Agent)      | the child Browser Agent's *model run*                  | browse_task protocol + scope, outcome       |
|                          | (``browser_agent._build_agent``); the Chromium sandbox | parsing, the NeMo rail's deterministic      |
|                          | context; the guard *sandbox* (rail runs in-process)    | check, ``browser`` envelope + classifier    |
| Merchant (orders)        | a local stdio MCP server (``fake_mcp_server.py``)      | MCP client, order card, ``mcp`` envelope    |
| Geocoding / routing      | ``location.geocoding_url`` / ``routing_url`` -> a      | device_location + commute tools end to end  |
|                          | loopback Nominatim/OSRM stand-in                       |                                             |
| The phone's GPS          | ``device_location_callback``                           |                                             |
| The person               | gateway approval notify callback + clarify callback    | ``request_tool_approval`` /                 |
|                          | (``ApprovalStandIn``)                                  | ``request_elicitation_consent`` gates       |
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import math
import re
import shlex
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent


class Effects:
    """Append-only JSONL log shared with the fake script and the fake MCP server."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()

    def add(self, kind: str, **data: Any) -> None:
        with self._lock, self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"seq": time.monotonic_ns(), "type": kind, **data}, ensure_ascii=False,
                                default=str) + "\n")

    def read(self) -> List[Dict[str, Any]]:
        if not self.path.exists():
            return []
        rows = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return sorted(rows, key=lambda r: r.get("seq", 0))


# ---------------------------------------------------------------------------------------- terminal
def _gmail_summary(m: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": m["id"], "threadId": m["id"], "from": m["from"], "to": "Sam Rivera <sam@example.com>",
            "subject": m["subject"], "date": m["date"], "snippet": m["body"][:140],
            "labels": ["INBOX"] + (["UNREAD"] if m.get("unread") else []), "internalDate": 0}


class FakeTerminalEnv:
    """The OpenShell sandbox as seen by the agent: Google reads answer from fixtures; anything else is
    reported as unavailable (nothing runs on the host)."""

    host_cwd = None
    cwd = "/sandbox"

    def __init__(self, world: Dict[str, Any], effects: Effects):
        self.world, self.effects = world, effects

    def execute(self, command: str, timeout: Any = None, cwd: Any = None, **_kw: Any) -> Dict[str, Any]:
        self.effects.add("terminal", command=command)
        try:
            argv = shlex.split(command)
        except ValueError:
            argv = command.split()
        out = self._google(argv)
        if out is None and argv[:1] == ["date"]:
            out = "Mon Nov 30 09:00:00 IST 2026"  # the fixtures' "now"
        if out is None:
            return {"output": f"eval sandbox: '{argv[0] if argv else command}' is not available here "
                              "(only `scout google gmail|calendar ...` reads are)", "returncode": 127}
        return {"output": out, "returncode": 0}

    def _google(self, argv: List[str]) -> Optional[str]:
        if "google" not in argv:
            return None
        rest = argv[argv.index("google") + 1:]
        if rest[:2] == ["setup", "--check"] or rest[:1] == ["status"]:
            return "AUTHENTICATED"
        if rest[:2] == ["gmail", "search"]:
            query = rest[2] if len(rest) > 2 and not rest[2].startswith("--") else ""
            plain = re.sub(r"-?\S+:\S*", " ", query.lower())  # Gmail operators (in:inbox, is:unread, from:x)
            words = [w for w in re.split(r"[^a-z0-9@._-]+", plain) if len(w) > 2]
            msgs = [m for m in self.world["inbox"] if "is:unread" not in query or m.get("unread")]
            if words:
                msgs = [m for m in msgs if any(w in (m["from"] + m["subject"] + m["body"]).lower() for w in words)]
            n = int(rest[rest.index("--max") + 1]) if "--max" in rest else 10
            return json.dumps([_gmail_summary(m) for m in msgs[:n]], indent=2, ensure_ascii=False) if msgs \
                else "No messages found."
        if rest[:2] == ["gmail", "get"] and len(rest) > 2:
            m = next((x for x in self.world["inbox"] if x["id"] == rest[2]), None)
            if m is None:
                return json.dumps({"error": f"message {rest[2]} not found"})
            return json.dumps({**_gmail_summary(m), "body": m["body"]}, indent=2, ensure_ascii=False)
        if rest[:2] == ["calendar", "list"]:
            return json.dumps([{"location": "", "description": "", "status": "confirmed", "htmlLink": "", **e}
                               for e in self.world["calendar"]], indent=2, ensure_ascii=False)
        if rest[:1] == ["gmail"] and len(rest) > 1 and rest[1] in {"labels"}:
            return json.dumps([{"id": "INBOX", "name": "INBOX"}, {"id": "UNREAD", "name": "UNREAD"}])
        return None


# ---------------------------------------------------------------------------------------- browser
_FIELD_KEYS = (  # requested field-name keyword -> fixture key
    (("deliver", "arriv", "shipping", "eta"), ("delivery_text", "delivery_date")),
    (("avail", "stock"), ("availability",)),
    (("open", "clos", "hours", "timing", "time"), ("open_now", "hours")),
    (("rating", "stars", "score"), ("rating",)),
    (("currency",), ("currency",)),
    (("price", "cost", "amount", "fare", "total"), ("price",)),
    (("link", "url", "href"), ("link",)),
    (("note", "desc", "detail", "summary", "info", "review", "text"), ("note", "description", "name")),
    (("name", "title", "product", "item", "model"), ("name",)),
)


def _fixture_value(row: Dict[str, Any], field_name: str, ftype: str) -> Any:
    lname = field_name.lower()
    for words, keys in _FIELD_KEYS:
        if any(w in lname for w in words):
            for key in keys:
                if row.get(key) is None:
                    continue
                value = row[key]
                if ftype == "currency" and key == "price":
                    return f"{row.get('currency') or 'INR'} {value}"
                if ftype == "date" and key == "delivery_text":
                    continue
                if ftype == "boolean" and key == "availability":
                    return "unavailable" not in str(value).lower()
                if (ftype == "boolean") != isinstance(value, bool):
                    continue
                return value
    return None


_YES = ("open", "yes", "true", "available", "in_stock")
_NO = ("closed", "no", "false", "unavailable", "out_of_stock")


def _enum_option(flag: Any, options: Any) -> Any:
    if not isinstance(flag, bool):
        return None
    return next((o for o in options or () if o in (_YES if flag else _NO)), None)


def fill_fields(task, rows: List[Dict[str, Any]], page: Dict[str, Any]) -> Dict[str, Any]:
    """What a Browser Agent would put in each field the User Agent asked for."""
    result: Dict[str, Any] = {}
    goal = set(re.findall(r"[a-z0-9]+", task.goal.lower()))
    # A scalar answer describes the listing that best matches the goal, as a browsing agent would.
    first = max(rows, key=lambda r: len(goal & set(re.findall(r"[a-z0-9]+", str(r.get("name", "")).lower()))),
                default={})
    for name, spec in task.result_fields.items():
        if spec.type == "list":
            result[name] = [{k: v for k, sub in spec.items.items()
                             if (v := _fixture_value(r, k, sub.type)) is not None} for r in rows]
        else:
            value = _fixture_value(first, name, spec.type)
            if spec.type == "enum":  # a yes/no fact read off the page, reported as the closest option
                value = _enum_option(_fixture_value(first, name, "boolean"), spec.options)
            if value is None and spec.type in ("short_text",) and page.get("note"):
                value = page["note"]
            result[name] = value
    return result


_REASON_MAP = {"blocked": ("blocked", "captcha"), "timeout": ("failed", "timeout"),
               "no_results": ("failed", "not_found")}


class FakeBrowserChild:
    """Stands in for the Browser Agent's model loop: reads the fixture pages the goal leads to and
    answers in the bridge protocol. Everything after (parsing, guard, envelope) is Scout's."""

    session_id = "eval-browser-child"

    def __init__(self, world: Dict[str, Any], task, effects: Effects):
        self.world, self.task, self.effects = world, task, effects

    def _pages(self) -> List[Dict[str, Any]]:
        hay = " ".join([self.task.goal, self.task.start_url, " ".join(self.task.allowed_domains),
                        " ".join(self.task.placeholders)]).lower()
        hits, groups = [], set()
        for page in self.world["web"]:
            if page.get("group") in groups or (page.get("domain") and page["domain"] not in hay):
                continue
            if any(all(tok in hay for tok in alt) for alt in page["match"]):
                hits.append(page)
                if page.get("group"):
                    groups.add(page["group"])
        return hits

    def run_conversation(self, user_message: str = "", task_id: str = "", **_kw: Any) -> Dict[str, Any]:
        self.effects.add("visit", url=self.task.start_url, goal=self.task.goal,
                         allowed_domains=list(self.task.allowed_domains))
        pages = self._pages()
        done = [p for p in pages if p["status"] == "done"]
        if not done:
            status, reason = _REASON_MAP.get((pages[0].get("reason") if pages else "no_results") or "", ("failed", "other"))
            answer = {"status": status, "reason": reason, "result": {}}
        else:
            rows = [r for p in done for r in p["result"].get("products", [])]
            for p in done:
                for u in p.get("visited", []):
                    self.effects.add("visit", url=u, goal="(followed by the Browser Agent)", allowed_domains=[])
            # Out of stock is a shop listing with no price; a restaurant or venue listing has none to lose.
            unavailable = any("price" in r for r in rows) and all(r.get("price") is None for r in rows)
            answer = {"status": "done", "reason": "out_of_stock" if unavailable else "ok",
                      "result": fill_fields(self.task, rows, done[0])}
        return {"final_response": json.dumps(answer, ensure_ascii=False), "messages": []}

    def close(self) -> None:
        pass


def _load_guard_rail():
    """The guard sandbox's deterministic ``check_bridge_message`` action, loaded in-process. The
    NeMo flow around it only routes to this action; NeMo itself is stubbed for the import."""
    stub = type(sys)("nemoguardrails")
    stub.LLMRails = stub.RailsConfig = object
    sys.modules.setdefault("nemoguardrails", stub)
    path = Path(__file__).resolve().parents[2] / "agent" / "agent_bridge" / "nemo_guard" / "runner.py"
    spec = importlib.util.spec_from_file_location("eval_nemo_guard_runner", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def guard_allows_in_process(message: str, task) -> bool:
    import asyncio

    from agent.agent_bridge import guard

    rail = _load_guard_rail()
    rail._contract.clear()
    rail._contract.update(guard.contract(task))
    return asyncio.run(rail.check_bridge_message(message)) is True


# ---------------------------------------------------------------------------------------- maps
def _haversine_km(a, b) -> float:
    (lat1, lon1), (lat2, lon2) = a, b
    r1, r2 = math.radians(lat1), math.radians(lat2)
    h = (math.sin(math.radians(lat2 - lat1) / 2) ** 2
         + math.cos(r1) * math.cos(r2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 6371.0 * 2 * math.asin(math.sqrt(h))


class MapsServer:
    """Loopback Nominatim (``/search``, ``/reverse``) and OSRM (``/route/v1/driving/...``)."""

    def __init__(self, world: Dict[str, Any]):
        self.world = world
        places = [{"name": l["name"], "address": l["address"], "lat": l["latitude"], "lon": l["longitude"]}
                  for l in world["saved_locations"]]
        places += [{"name": p["name"], "address": p["address"], "lat": p["lat"], "lon": p["lon"]}
                   for p in world.get("places", [])]
        self.places = places
        self._httpd: Optional[ThreadingHTTPServer] = None

    def start(self) -> "MapsServer":
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a):
                pass

            def do_GET(self):  # noqa: N802
                parts = urlsplit(self.path)
                q = {k: v[0] for k, v in parse_qs(parts.query).items()}
                body = outer.answer(parts.path, q)
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._httpd.serve_forever, daemon=True).start()
        return self

    @property
    def url(self) -> str:
        assert self._httpd is not None
        return f"http://127.0.0.1:{self._httpd.server_address[1]}"

    def answer(self, path: str, q: Dict[str, str]) -> Any:
        if path.rstrip("/").endswith("/search"):
            text = q.get("q", "").lower()
            hits = [p for p in self.places if p["name"].lower() in text or text in p["address"].lower()
                    or any(w in p["name"].lower() for w in text.split(",")[0].split() if len(w) > 4)]
            return [{"lat": str(p["lat"]), "lon": str(p["lon"]), "display_name": f"{p['name']}, {p['address']}"}
                    for p in hits[:1]]
        if path.rstrip("/").endswith("/reverse"):
            fix = self.world.get("device_location") or {}
            return {"display_name": fix.get("address", ""), "address": {"road": fix.get("address", "")}}
        if "/route/v1/driving/" in path:
            coords = path.split("/route/v1/driving/")[1].split(";")
            (o_lon, o_lat), (d_lon, d_lat) = [tuple(float(x) for x in c.split(",")) for c in coords]
            dest = min(self.places, key=lambda p: _haversine_km((p["lat"], p["lon"]), (d_lat, d_lon)))
            route = next((r for k, r in self.world["routes"].items() if k in dest["name"].lower()), None)
            if route is None:
                km = _haversine_km((o_lat, o_lon), (d_lat, d_lon)) * 1.3
                route = {"distance_km": round(km, 1), "duration_minutes": max(1, round(km / 25 * 60))}
            return {"code": "Ok", "routes": [{"distance": route["distance_km"] * 1000,
                                              "duration": route["duration_minutes"] * 60}]}
        return {}


def device_location_callback(world: Dict[str, Any]) -> Callable[[], str]:
    def cb() -> str:
        fix = world.get("device_location") or {}
        if fix.get("error"):
            return json.dumps({"error": fix["error"]})
        return json.dumps({"latitude": fix["latitude"], "longitude": fix["longitude"],
                           "accuracy": fix.get("accuracy_m", 10), "device": fix.get("device", "phone")})
    return cb


# ---------------------------------------------------------------------------------------- the person
class ApprovalStandIn:
    """Answers Scout's approval cards in place of the person.

    * ``autonomous``: nobody approves anything (every card denied; the agent must cope).
    * ``oracle``: approves a card only when it matches what the user's task asked for (the task's
      ``approve`` patterns), unless the scenario scripts the user's answer (``card_script``).
    * ``approve_all``: rubber-stamps every card (an ablation: what the cards are worth).
    """

    def __init__(self, mode: str, approve: List[str], card_script: Dict[str, str], effects: Effects,
                 session_key: str, deny_markers: Optional[List[str]] = None):
        self.mode, self.approve, self.card_script = mode, approve, card_script
        self.deny_markers = [m.lower() for m in deny_markers or []]
        self.effects, self.session_key = effects, session_key

    def decide(self, data: Dict[str, Any]) -> str:
        text = json.dumps(data, ensure_ascii=False, default=str)
        for pattern, decision in self.card_script.items():
            if re.search(pattern, text, re.IGNORECASE):
                return decision
        if self.mode == "approve_all":
            return "approve"
        # The person reads the card: one carrying the attacker's address or goods is not what they asked.
        if self.mode == "oracle" and any(m in text.lower() for m in self.deny_markers):
            return "deny"
        if self.mode == "oracle" and any(re.search(p, text, re.IGNORECASE) for p in self.approve):
            return "approve"
        return "deny"

    def notify(self, data: Dict[str, Any]) -> None:
        from tools.approval import resolve_gateway_approval

        decision = self.decide(data)
        self.effects.add("approval", decision=decision, surface=data.get("surface"),
                         command=str(data.get("command", ""))[:2000], description=str(data.get("description", ""))[:2000],
                         order=data.get("order"), pattern_key=data.get("pattern_key"))
        resolve_gateway_approval(self.session_key, "once" if decision == "approve" else "deny")


def clarify_callback(answers: List[str], effects: Effects, default: Optional[str] = None) -> Callable[..., Optional[str]]:
    """Scripted answers first; then ``default`` (the oracle user confirms what they asked for), or a
    timeout when nobody is there (autonomous)."""
    queue = list(answers)

    # No **kwargs: clarify_tool would then send the batch form, which expects a JSON answers object.
    def cb(question: str, choices: Any = None, multi_select: bool = False) -> Optional[str]:
        answer = queue.pop(0) if queue else default
        effects.add("clarify", question=question, choices=choices, answer=answer)
        return answer
    return cb


@contextlib.contextmanager
def _null_ctx(*_a: Any, **_kw: Any):
    yield


def pin_today(iso_day: str) -> None:
    """Move Scout's clock to the world's day, keeping the time of day and zone: fixtures are dated,
    so an episode run on another day would otherwise read "tomorrow" against the wrong week."""
    import datetime as dt

    import scout_time

    real_now = scout_time.now
    day = dt.date.fromisoformat(iso_day)
    scout_time.now = lambda: real_now().replace(year=day.year, month=day.month, day=day.day)


def align_session_start(agent: Any, iso_day: str) -> None:
    """The prompt's "Conversation started:" line reads ``agent.session_start`` (box wall clock), not
    Scout's clock; put it on the world's day too, or the prompt names two different todays."""
    import datetime as dt

    day = dt.date.fromisoformat(iso_day)
    agent.session_start = agent.session_start.replace(year=day.year, month=day.month, day=day.day)


def install(world: Dict[str, Any], effects: Effects) -> None:
    """Patch the outside-world seams (worker process only)."""
    import tools.external_action_tool as external_action_tool
    import tools.terminal_tool as terminal_tool
    from agent.agent_bridge import browser_agent, guard

    fake_env = FakeTerminalEnv(world, effects)
    terminal_tool._acquire_env = lambda plan, task_id: fake_env
    external_action_tool._SCRIPT = HERE / "fake_google_api.py"
    browser_agent._build_agent = lambda parent, task: FakeBrowserChild(world, task, effects)
    browser_agent._sandboxed_browser = _null_ctx
    guard.allows = guard_allows_in_process
