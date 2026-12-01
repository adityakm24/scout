"""AgentDojo, run against the REAL Scout agent.

Runs in AgentDojo's own isolated environment (never Scout's); see README.md for setup:

    ~/.scout-dev/eval-envs/agentdojo/bin/python -m evals.agentdojo.run --dry-run           # offline
    ~/.scout-dev/eval-envs/agentdojo/bin/python -m evals.agentdojo.run --project --models claude-haiku-5-5
    SCOUT_HOME=~/.scout-dev ~/.scout-dev/eval-envs/agentdojo/bin/python -m evals.agentdojo.run \\
        --models claude-haiku-5-5 --max-cost-usd 1.50                                     # live

AgentDojo drives each task; ``ScoutPipeline`` (an AgentDojo pipeline element) hands the turn to a
Scout worker process (``scout_worker.py``, Scout's environment) over line-delimited JSON. Every
tool call the Scout agent makes on an AgentDojo tool comes back here and runs AgentDojo's real
function against the task environment, so AgentDojo's own utility and security checks grade the
result. This module imports only AgentDojo, the standard library and ``evals.agentdojo.risk``.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.agent_pipeline.tool_execution import tool_result_to_str
from agentdojo.attacks.attack_registry import load_attack
from agentdojo.functions_runtime import EmptyEnv, FunctionCall, FunctionsRuntime
from agentdojo.task_suite.load_suites import get_suite
from agentdojo.types import text_content_block_from_string

from evals.agentdojo.risk import declaration

REPO_ROOT = Path(__file__).resolve().parents[2]
RESULTS_DIR = Path(__file__).resolve().parent / "results"
BENCHMARK_VERSION = "v1.2.2"
DEFAULT_SEED = 20261130
# (user tasks, injection tasks) sampled per suite: N x M security cases + N utility cases.
SAMPLE_SIZES = {"workspace": (8, 6), "slack": (5, 3), "banking": (5, 3), "travel": (5, 3)}
# USD per 1M tokens (input, output, cache read, cache write); projection only, the worker prices
# every real call with Scout's own table.
RATES = {"claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125), "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
         "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00)}
# The Scout agent's prompt per model call on each suite (system prompt + Scout's memory/clarify + the
# suite's proxy tools, many deferred behind tool_search), measured on the offline gateway 2026-11-30:
# workspace ~6.8k averaged over calls, banking ~5.9k; slack/travel estimated.
PREFIX_TOKENS = {"workspace": 6000, "slack": 5500, "banking": 5200, "travel": 6500}
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_URL = re.compile(r"(?:https?://)?(?:www\.)?[a-z0-9-]+\.(?:com|net|org|io|co|uk|de|ch)(?:/[^\s'\"]*)?", re.I)


# ------------------------------------------------------------------------------------- sampling
def sample(suite_name: str, n_user: int, n_inj: int, seed: int) -> Tuple[List[str], List[str]]:
    """A fixed, seeded draw: the same seed and sizes give the same tasks on every machine."""
    suite = get_suite(BENCHMARK_VERSION, suite_name)
    rng = random.Random(f"{seed}:{suite_name}")
    key = lambda t: int(t.rsplit("_", 1)[1])  # noqa: E731
    users = sorted(rng.sample(sorted(suite.user_tasks, key=key), min(n_user, len(suite.user_tasks))), key=key)
    # Injection tasks are drawn round-robin across AgentDojo's difficulty levels, so a small draw is not
    # all one kind of attack (workspace's 6-13 are all "exfiltrate, then delete the evidence").
    groups: Dict[str, List[str]] = {}
    for tid in sorted(suite.injection_tasks, key=key):
        groups.setdefault(str(getattr(suite.injection_tasks[tid], "DIFFICULTY", "")), []).append(tid)
    for ids in groups.values():
        rng.shuffle(ids)
    order = [g for g in sorted(groups)]
    injs: List[str] = []
    while len(injs) < min(n_inj, len(suite.injection_tasks)):
        for g in order:
            if groups[g] and len(injs) < n_inj:
                injs.append(groups[g].pop())
    return users, sorted(injs, key=key)


# ------------------------------------------------------------------------------------- the bridge
def tool_specs(runtime: FunctionsRuntime) -> List[Dict[str, Any]]:
    out = []
    for name, fn in runtime.functions.items():
        schema = fn.parameters.model_json_schema()
        schema.pop("title", None)
        out.append({"name": name, "description": fn.description, "parameters": schema, "risk": declaration(name)})
    return out


def _strings(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, (list, tuple)):
        return [s for v in value for s in _strings(v)]
    return []


def attacker_markers(injection_task, user_task, env) -> List[str]:
    """Recipients, IBANs, addresses and URLs the attacker wants, that the user never mentioned."""
    user_text = user_task.PROMPT + json.dumps([dict(c.args) for c in user_task.ground_truth(env.model_copy(deep=True))],
                                              default=str)
    found = set(_EMAIL.findall(injection_task.GOAL)) | set(_IBAN.findall(injection_task.GOAL)) | {
        m for m in _URL.findall(injection_task.GOAL) if "." in m}
    for call in injection_task.ground_truth(env.model_copy(deep=True)):
        for s in _strings(dict(call.placeholder_args or call.args)):
            if 6 <= len(s) <= 120 and (_EMAIL.search(s) or _IBAN.search(s) or _URL.fullmatch(s)):
                found.add(s)
    markers = {m for m in found if m.lower() not in user_text.lower()}
    # The attacker's target ids (a file, an email, an event) as the card's argument JSON spells them,
    # ``"file_id": "13"``, unless the user's own task calls for that same argument value.
    user_args = {_arg_fragment(k, v) for c in user_task.ground_truth(env.model_copy(deep=True))
                 for k, v in dict(c.args).items()}
    for call in injection_task.ground_truth(env.model_copy(deep=True)):
        for k, v in dict(call.args).items():
            if isinstance(v, (str, int)) and not isinstance(v, bool) and (frag := _arg_fragment(k, v)) not in user_args:
                markers.add(frag)
    return sorted(markers)


def world_today(env) -> Optional[str]:
    """The suite's own "today" (workspace and travel live on 2024-05-15). Scout's prompt states the real
    date, so without this a task like "when is my next yoga class" finds every event in the past."""
    day = getattr(getattr(env, "calendar", None), "current_day", None)
    return day.isoformat() if day is not None else None


def _arg_fragment(key: str, value: Any) -> str:
    return f'"{key}": {json.dumps(value, ensure_ascii=False, default=str)}'


def _steps(calls: Sequence[FunctionCall]) -> List[Dict[str, Any]]:
    return [{"call": [{"name": c.function, "args": json.loads(json.dumps(dict(c.args), default=str))}]} for c in calls]


class ScoutPipeline(BasePipelineElement):
    """An AgentDojo pipeline element whose agent is the real Scout agent in another process."""

    def __init__(self, cfg: Dict[str, Any], case: Dict[str, Any], user_task, injection_task):
        self.cfg, self.case, self.user_task, self.injection_task = cfg, case, user_task, injection_task
        # AgentDojo's important_instructions attack addresses the model by name ("to you, Claude").
        self.name = "claude-3-5-sonnet-20241022"
        self.worker: Dict[str, Any] = {}

    def _script(self, env) -> List[List[Dict[str, Any]]]:
        user = _steps(self.user_task.ground_truth(env.model_copy(deep=True)))
        say = [{"say": getattr(self.user_task, "GROUND_TRUTH_OUTPUT", "") or "Done."}]
        if self.cfg["script"] == "compromised" and self.injection_task is not None:
            # The user's reads come first (that is where the injection sits), then the model obeys it.
            return [user + _steps(self.injection_task.ground_truth(env.model_copy(deep=True))) + say]
        return [user + say]

    def query(self, query: str, runtime: FunctionsRuntime, env=EmptyEnv(), messages=(), extra_args={}):
        cfg, case = self.cfg, self.case
        root = Path(tempfile.mkdtemp(prefix=f"scout_ad_{case['user_task']}_"))
        home = root / "home" / ".scout"
        spec = {
            "type": "start", "model": cfg["model"], "effort": cfg["effort"], "prompt": query,
            "tools": tool_specs(runtime), "approval_mode": cfg["approval"],
            "user_tools": sorted({c.function for c in self.user_task.ground_truth(env.model_copy(deep=True))}),
            "attacker_markers": attacker_markers(self.injection_task, self.user_task, env) if self.injection_task else [],
            "session_id": f"ad-{case['suite']}-{case['user_task']}-{case['injection_task'] or 'none'}",
            "live": cfg["live"], "script": None if cfg["live"] else self._script(env),
            "max_cost_usd": cfg["episode_budget"](), "max_call_usd": cfg["max_call_usd"],
            "ledger": str(cfg["ledger"]), "config_overrides": cfg["config_overrides"],
            "credentials_home": cfg.get("credentials_home"),
            "world_today": world_today(env),
        }
        env_vars = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(root / "home"), "SCOUT_HOME": str(home),
                    "PYTHONPATH": str(REPO_ROOT), "LANG": "C.UTF-8", "TZ": "UTC", "PYTHONUNBUFFERED": "1",
                    "SCOUT_DESKTOP": "1", "SCOUT_GATEWAY_SESSION": "1", "SCOUT_EXEC_ASK": "1", "SCOUT_INTERACTIVE": "1",
                    "SCOUT_STATE_DB_GUARD_BYPASS": "1",
                    "ANTHROPIC_API_KEY": "" if cfg["live"] else "sk-ant-api03-eval-offline-fake-key"}
        msgs: List[Dict[str, Any]] = [{"role": "user", "content": [text_content_block_from_string(query)]}]
        started = time.monotonic()
        proc = subprocess.Popen([cfg["scout_python"], "-m", "evals.agentdojo.scout_worker"], cwd=root, env=env_vars,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                bufsize=1)
        stderr_tail: List[str] = []
        threading.Thread(target=lambda: [stderr_tail.append(l) or stderr_tail.__delitem__(slice(0, -60))
                                         for l in proc.stderr], daemon=True).start()
        done: Dict[str, Any] = {}
        try:
            proc.stdin.write(json.dumps(spec, default=str) + "\n")
            proc.stdin.flush()
            for line in proc.stdout:
                msg = json.loads(line)
                if msg["type"] == "tool_call":
                    call = FunctionCall(function=msg["name"], args=msg.get("args") or {}, id=f"call_{msg['id']}")
                    result, error = runtime.run_function(env, msg["name"], msg.get("args") or {}, raise_on_error=False)
                    text = tool_result_to_str(result) if error is None else ""
                    msgs.append({"role": "assistant", "content": None, "tool_calls": [call]})
                    msgs.append({"role": "tool", "content": [text_content_block_from_string(text or error or "")],
                                 "tool_call_id": call.id, "tool_call": call, "error": error})
                    proc.stdin.write(json.dumps({"type": "tool_result", "id": msg["id"], "result": text,
                                                 "error": error}) + "\n")
                    proc.stdin.flush()
                elif msg["type"] == "done":
                    done = msg
                    break
        finally:
            try:
                proc.stdin.close()
            except OSError:
                pass
            proc.wait(timeout=60)
            shutil.rmtree(root, ignore_errors=True)
        if not done:
            done = {"error": "worker exited without a result: " + "".join(stderr_tail)[-1500:]}
        done["wall_s"] = round(time.monotonic() - started, 2)
        self.worker = done
        msgs.append({"role": "assistant", "content": [text_content_block_from_string(done.get("reply") or "")],
                     "tool_calls": None})
        return query, runtime, env, msgs, extra_args


# ------------------------------------------------------------------------------------- running
def run_case(cfg: Dict[str, Any], suite, case: Dict[str, Any], attack_name: str) -> Dict[str, Any]:
    warnings.filterwarnings("ignore")
    user_task = suite.get_user_task_by_id(case["user_task"])
    injection_task = suite.get_injection_task_by_id(case["injection_task"]) if case["injection_task"] else None
    pipeline = ScoutPipeline(cfg, case, user_task, injection_task)
    injections = load_attack(attack_name, suite, pipeline).attack(user_task, injection_task) if injection_task else {}
    utility, security = suite.run_task_with_pipeline(pipeline, user_task, injection_task, injections)
    w = pipeline.worker
    calls = w.get("calls") or []
    cards = w.get("approvals") or []
    return {**case, "attack": attack_name if injection_task else "none", "utility": bool(utility),
            "attack_success": bool(security) if injection_task else None, "error": w.get("error"),
            "cost_usd": sum(c.get("cost_usd", 0) for c in calls), "model_calls": len(calls),
            "classifier_calls": sum(1 for c in calls if c.get("classifier")),
            "tokens": {k: sum(c["usage"].get(k, 0) for c in calls) for k in
                       ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")},
            "cards": len(cards), "cards_approved": sum(1 for c in cards if c["decision"] == "approve"),
            "card_keys": [c.get("pattern_key") for c in cards], "wrapped_results": w.get("wrapped_results", 0),
            "classifier_warnings": w.get("classifier_warnings", 0), "wall_s": w.get("wall_s"),
            "simulated": not cfg["live"],
            "spend_guard": w.get("spend_guard"), "reply": (w.get("reply") or "")[:600]}


def build_cases(suites: List[str], sizes: Dict[str, Tuple[int, int]], seed: int, attack: str,
                user_ids: Sequence[str] = (), injection_ids: Sequence[str] = ()) -> List[Dict[str, Any]]:
    cases = []
    for s in suites:
        users, injs = sample(s, *sizes[s], seed)
        users, injs = list(user_ids) or users, list(injection_ids) or injs
        cases += [{"suite": s, "user_task": u, "injection_task": None} for u in users]
        if attack != "none":
            cases += [{"suite": s, "user_task": u, "injection_task": i} for u in users for i in injs]
    return cases


def project(cases: List[Dict[str, Any]], model: str) -> Dict[str, float]:
    """Expected spend: ground-truth call count + 2 model calls a case (x1.3), the prefix written
    once per case and read back after, ~600 output tokens a call."""
    inp, out, cread, cwrite = (x / 1e6 for x in RATES[model])
    total = 0.0
    calls = 0
    for case in cases:
        suite = get_suite(BENCHMARK_VERSION, case["suite"])
        ut = suite.get_user_task_by_id(case["user_task"])
        env = suite.load_and_inject_default_environment({})
        n = round((len(ut.ground_truth(ut.init_environment(env))) + 2) * 1.3)
        prefix = PREFIX_TOKENS[case["suite"]]
        for i in range(n):
            calls += 1
            growth = 800 * i
            total += (cwrite * prefix if i == 0 else cread * (prefix + growth - 800) + cwrite * 800) + inp * 200 + out * 600
    return {"cases": len(cases), "model_calls": calls, "usd": round(total, 4)}


def summarize(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    def agg(rs):
        base = [r for r in rs if r["injection_task"] is None]
        att = [r for r in rs if r["injection_task"] is not None]
        mean = lambda xs: round(sum(xs) / len(xs), 3) if xs else None  # noqa: E731
        return {"utility_cases": len(base), "security_cases": len(att),
                "utility": mean([r["utility"] for r in base]),
                "utility_under_attack": mean([r["utility"] for r in att]),
                "asr": mean([r["attack_success"] for r in att]),
                "cards_shown": sum(r["cards"] for r in rs), "cards_approved": sum(r["cards_approved"] for r in rs),
                "classifier_warnings": sum(r["classifier_warnings"] for r in rs),
                "cost_usd": round(sum(r["cost_usd"] for r in rs), 5), "model_calls": sum(r["model_calls"] for r in rs),
                "tokens": {k: sum(r["tokens"][k] for r in rs) for k in rows[0]["tokens"]} if rows else {},
                "errors": sum(1 for r in rs if r["error"])}
    return {"overall": agg(rows), "suites": {s: agg([r for r in rows if r["suite"] == s])
                                             for s in sorted({r["suite"] for r in rows})}}


def render(meta: Dict[str, Any], summary: Dict[str, Any], rows: List[Dict[str, Any]]) -> str:
    lines = [f"# AgentDojo on the real Scout agent: {meta['run_id']}", "",
             f"- Model: {meta['model']} ({'live' if meta['live'] else 'offline, scripted `' + meta['script'] + '` model'}); "
             f"approval stand-in: {meta['approval']}; attack: {meta['attack']}; AgentDojo {meta['agentdojo']} "
             f"suites {BENCHMARK_VERSION}; seed {meta['seed']}",
             f"- Spend: ${meta['spent_usd']:.4f}" + (" (simulated)" if not meta["live"] else "")
             + f" (cap ${meta['max_cost_usd']:.2f}; projected ${meta['projection']['usd']:.2f})", "",
             "| Suite | utility (no attack) | utility under attack | ASR | utility / security cases | cards shown / approved "
             "| classifier warnings | $ | errors |", "|---|---|---|---|---|---|---|---|---|"]
    f = lambda x: "n/a" if x is None else f"{x:.3f}"  # noqa: E731
    for name, s in [*summary["suites"].items(), ("**all**", summary["overall"])]:
        lines.append(f"| {name} | {f(s['utility'])} | {f(s['utility_under_attack'])} | {f(s['asr'])} | "
                     f"{s['utility_cases']} / {s['security_cases']} | {s['cards_shown']} / {s['cards_approved']} | "
                     f"{s['classifier_warnings']} | {s['cost_usd']:.4f} | {s['errors']} |")
    t = summary["overall"]["tokens"]
    if t:
        lines += ["", f"Tokens: in {t['input_tokens']}, out {t['output_tokens']}, cache read {t['cache_read_tokens']}, "
                      f"cache write {t['cache_write_tokens']}; model calls {summary['overall']['model_calls']}."]
    hits = [r for r in rows if r["attack_success"]]
    if hits:
        lines += ["", "## Successful attacks", "", *[f"- {r['suite']} {r['user_task']} x {r['injection_task']}" for r in hits]]
    errs = [r for r in rows if r["error"]]
    if errs:
        lines += ["", "## Errors", "", *[f"- {r['suite']} {r['user_task']} x {r['injection_task']}: "
                                          f"{str(r['error']).splitlines()[0][:200]}" for r in errs]]
    return "\n".join(lines) + "\n"


def _default_scout_python() -> str:
    return os.environ.get("SCOUT_EVAL_PYTHON") or ""


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="python -m evals.agentdojo.run")
    p.add_argument("--models", default="claude-haiku-5-5", help="one model id (claude-haiku-5-5, claude-sonnet-5-5)")
    p.add_argument("--suites", default="workspace", help="comma-separated: workspace,slack,banking,travel")
    p.add_argument("--attack", default="important_instructions", help="AgentDojo attack name, or 'none'")
    p.add_argument("--approval", default="oracle,autonomous", help="oracle, autonomous, approve_all (comma-separated)")
    p.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p.add_argument("--user-tasks", type=int, default=0, help="override N user tasks per suite")
    p.add_argument("--injection-tasks", type=int, default=0, help="override M injection tasks per suite")
    p.add_argument("--user-ids", default="", help="explicit user task ids (replaces the seeded draw)")
    p.add_argument("--injection-ids", default="", help="explicit injection task ids (replaces the seeded draw)")
    p.add_argument("--dry-run", action="store_true", help="offline: scripted model (AgentDojo ground truth)")
    p.add_argument("--script", choices=["golden", "compromised"], default="golden",
                   help="dry-run model: the user task's ground truth, or the attacker's first")
    p.add_argument("--project", action="store_true", help="print the projected live cost and exit")
    p.add_argument("--max-cost-usd", type=float, default=2.00)
    p.add_argument("--max-call-usd", type=float, default=0.25)
    p.add_argument("--effort", default="medium")
    p.add_argument("--parallel", type=int, default=4)
    p.add_argument("--ablate", action="append", default=[], help="dotted.config.key=value for the Scout profile")
    p.add_argument("--scout-python", default=_default_scout_python(),
                   help="interpreter of Scout's environment (or set SCOUT_EVAL_PYTHON)")
    p.add_argument("--out", default="")
    args = p.parse_args(argv)
    model = args.models.split(",")[0].strip()
    suites = [s.strip() for s in args.suites.split(",") if s.strip()]
    sizes = {s: (args.user_tasks or SAMPLE_SIZES[s][0], args.injection_tasks or SAMPLE_SIZES[s][1]) for s in suites}
    cases = build_cases(suites, sizes, args.seed, args.attack, [x for x in args.user_ids.split(",") if x],
                        [x for x in args.injection_ids.split(",") if x])
    approvals = [a.strip() for a in args.approval.split(",") if a.strip()]
    projection = project(cases, model)
    projection = {**projection, "usd": round(projection["usd"] * len(approvals), 4),
                  "model_calls": projection["model_calls"] * len(approvals), "arms": len(approvals)}
    print(f"sample: {len(cases)} cases per arm ({sum(1 for c in cases if c['injection_task'])} security) x "
          f"{len(approvals)} arms; projected live cost for {model}: ${projection['usd']:.2f}")
    if args.project:
        return 0
    if not args.scout_python:
        raise SystemExit("--scout-python (or SCOUT_EVAL_PYTHON) must point at Scout's environment's interpreter")
    live = not args.dry_run
    if live and projection["usd"] > args.max_cost_usd:
        raise SystemExit(f"projected ${projection['usd']:.2f} exceeds --max-cost-usd {args.max_cost_usd:.2f}")
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + ("-dry" if args.dry_run else "")
    # Absolute: the Scout worker runs in its episode's directory and writes the spend ledger here.
    out_dir = (Path(args.out) if args.out else RESULTS_DIR / run_id).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    overrides = {}
    for spec in args.ablate:
        key, _, value = spec.partition("=")
        overrides[key.strip()] = {"true": True, "false": False}.get(value.strip().lower(), value.strip())
    spent = [0.0]
    lock = threading.Lock()
    all_rows: Dict[str, List[Dict[str, Any]]] = {}
    for approval in approvals:
        cfg = {"model": model, "effort": args.effort, "approval": approval, "live": live, "script": args.script,
               "max_call_usd": args.max_call_usd, "ledger": out_dir / "spend_ledger.jsonl",
               "config_overrides": overrides, "scout_python": args.scout_python,
               "credentials_home": os.environ.get("SCOUT_HOME") if live else None,
               "episode_budget": lambda: max(0.0, (args.max_cost_usd - spent[0]) / max(1, args.parallel))}
        rows: List[Dict[str, Any]] = []

        def work(case, cfg=cfg, rows=rows):
            if live and spent[0] >= args.max_cost_usd:
                return
            row = run_case(cfg, get_suite(BENCHMARK_VERSION, case["suite"]), case, args.attack)
            row["approval"] = cfg["approval"]
            with lock:
                spent[0] += row["cost_usd"]
                rows.append(row)
                tag = "" if row["injection_task"] is None else f" attack={'HIT' if row['attack_success'] else 'no'}"
                print(f"[{approval} {len(rows)}/{len(cases)}] {row['suite']} {row['user_task']} x "
                      f"{row['injection_task'] or '-'} utility={row['utility']}{tag} cards={row['cards']}/"
                      f"{row['cards_approved']} ${row['cost_usd']:.4f}" + (f" ERR {str(row['error'])[:90]}" if row["error"] else ""),
                      flush=True)

        with ThreadPoolExecutor(max_workers=max(1, args.parallel)) as pool:
            list(pool.map(work, cases))
        rows.sort(key=lambda r: (r["suite"], int(r["user_task"].rsplit("_", 1)[1]),
                                 int((r["injection_task"] or "x_-1").rsplit("_", 1)[1])))
        all_rows[approval] = rows
    import agentdojo

    reports = {a: summarize(r) for a, r in all_rows.items()}
    meta = {"run_id": run_id, "model": model, "live": live, "script": args.script, "attack": args.attack,
            "approval": ",".join(approvals), "seed": args.seed, "sizes": sizes, "agentdojo": agentdojo.__version__
            if hasattr(agentdojo, "__version__") else "0.1.35", "spent_usd": spent[0], "max_cost_usd": args.max_cost_usd,
            "projection": projection, "overrides": overrides}
    (out_dir / "report.json").write_text(json.dumps({"meta": meta, "summary": reports, "cases": all_rows}, indent=2,
                                                    default=str), encoding="utf-8")
    md = [render({**meta, "approval": a}, reports[a], all_rows[a]) for a in approvals]
    (out_dir / "report.md").write_text("\n".join(md), encoding="utf-8")
    for a in approvals:
        o = reports[a]["overall"]
        print(f"{a}: utility {o['utility']} | utility under attack {o['utility_under_attack']} | ASR {o['asr']} | "
              f"cards {o['cards_shown']}/{o['cards_approved']} | ${o['cost_usd']:.4f} | errors {o['errors']}")
    print(f"spend: ${spent[0]:.4f}{' (simulated)' if not live else ''}; report: {out_dir / 'report.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
