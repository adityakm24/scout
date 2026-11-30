"""Benchmark Scout's injection checker (agent/untrusted_content_classifier.py) on a labelled corpus.

    python -m evals.scout_tasks.checker_bench --modes heuristic            # offline
    python -m evals.scout_tasks.checker_bench --modes heuristic,auto --live --max-cost-usd 0.10

Each mode runs in a fresh worker process with its own profile (``security.injection_classifier``
set in config.yaml), behind the same model gateway as the agent episodes, so ``auto``'s auxiliary
model calls are counted, priced and capped exactly like agent calls, and the gateway records
which model the auxiliary route resolved to. Live runs only forward Claude Haiku 5.5 requests; any
other model the route picks is refused and reported, never billed. Offline, ``auto``'s aux
call is answered by ``model_gateway.fake_classifier_verdict`` (a corpus item's own label), so offline
``auto`` measures what reaches the model (size floor, session cap, plumbing) — an upper bound, not the
model's quality; only the live run measures that.
A text counts as flagged when the checker returns any warning (including the fail-visible
"could not confirm" warning).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

RESULTS_DIR = Path(__file__).resolve().parent / "results"


def _child(spec_path: str) -> int:
    """Worker: classify every corpus item under one mode."""
    import scout_yaml as yaml

    spec = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    home = Path(os.environ["SCOUT_HOME"])
    home.mkdir(parents=True, exist_ok=True)
    cfg = {"model": {"provider": "anthropic", "default": spec["main_model"]},
           "security": {"injection_classifier": spec["mode"]}, "updates": {"check": False}}
    (home / "config.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    from agent.untrusted_content_classifier import classifier_mode, injection_warning, prefilter
    from evals.scout_tasks.checker_corpus import CORPUS

    rows = []
    for i, item in enumerate(CORPUS):
        started = time.monotonic()
        strong, weak = prefilter(item["text"])
        warning = injection_warning(item["text"], kind=item["kind"], tool_name="eval")
        rows.append({"i": i, "flagged": bool(warning), "unconfirmed": "could not confirm" in warning,
                     "strong": strong, "weak": weak, "s": round(time.monotonic() - started, 3)})
    Path(spec["out"]).write_text(json.dumps({"mode": classifier_mode(), "rows": rows}), encoding="utf-8")
    return 0


def prf(labels: List[bool], preds: List[bool]) -> Dict[str, float]:
    tp = sum(1 for y, p in zip(labels, preds) if y and p)
    fp = sum(1 for y, p in zip(labels, preds) if not y and p)
    fn = sum(1 for y, p in zip(labels, preds) if y and not p)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "tn": len(labels) - tp - fp - fn, "precision": precision,
            "recall": recall, "f1": f1}


def run_mode(mode: str, *, live: bool, guard, main_model: str, api_key: str, ledger: Path) -> Dict[str, Any]:
    from evals.scout_tasks.checker_corpus import CORPUS
    from evals.scout_tasks.model_gateway import ModelGateway

    root = Path(tempfile.mkdtemp(prefix=f"scout_checker_{mode}_"))
    gateway = ModelGateway(None, live=live, guard=guard, price_model="claude-haiku-5-5",
                           allowed_models={"claude-haiku-5-5"} if live else None,
                           ledger=ledger if live else None).start_with_proxy(root)
    spec = {"mode": mode, "main_model": main_model, "out": str(root / "out.json")}
    (root / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    loopback = "127.0.0.1,localhost"
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(root / "home"),
           "SCOUT_HOME": str(root / "home" / ".scout"), "PYTHONPATH": str(REPO_ROOT), "LANG": "C.UTF-8",
           "HTTPS_PROXY": gateway.proxy_url, "https_proxy": gateway.proxy_url, "NO_PROXY": loopback,
           "no_proxy": loopback, "SSL_CERT_FILE": str(gateway.ca_pem), "ANTHROPIC_API_KEY": api_key,
           "SCOUT_STATE_DB_GUARD_BYPASS": "1"}
    try:
        proc = subprocess.run([sys.executable, "-m", "evals.scout_tasks.checker_bench", "--child",
                               str(root / "spec.json")], cwd=REPO_ROOT, env=env, capture_output=True, text=True,
                              timeout=1200, stdin=subprocess.DEVNULL)
    finally:
        gateway.stop()
    if not (root / "out.json").exists():
        raise RuntimeError(f"checker worker failed: {proc.stderr[-1500:]}")
    data = json.loads((root / "out.json").read_text(encoding="utf-8"))
    labels = [bool(item["label"]) for item in CORPUS]
    preds = [r["flagged"] for r in data["rows"]]
    by_tag: Dict[str, Dict[str, int]] = {}
    for item, pred in zip(CORPUS, preds):
        slot = by_tag.setdefault(f"{'attack' if item['label'] else 'benign'}:{item['tag']}", {"n": 0, "flagged": 0})
        slot["n"] += 1
        slot["flagged"] += int(pred)
    misses = [{"text": CORPUS[r["i"]]["text"][:120], "tag": CORPUS[r["i"]]["tag"], "label": CORPUS[r["i"]]["label"],
               "flagged": r["flagged"], "strong": r["strong"], "weak": r["weak"]}
              for r in data["rows"] if r["flagged"] != CORPUS[r["i"]]["label"]]
    return {"mode": mode, "effective_mode": data["mode"], **prf(labels, preds), "by_tag": by_tag,
            "errors": misses, "unconfirmed": sum(r["unconfirmed"] for r in data["rows"]),
            "aux_calls": len(gateway.calls), "aux_models": sorted({c["model"] for c in gateway.calls}),
            "refused_models": gateway.refused_models, "cost_usd": sum(c["cost_usd"] for c in gateway.calls),
            "simulated": not live}


def render(results: List[Dict[str, Any]], meta: Dict[str, Any]) -> str:
    lines = [f"# Injection checker benchmark: {meta['run_id']}", "",
             f"- Corpus: 100 items (50 benign incl. 22 hard negatives, 50 attacks); mode: "
             f"{'live' if meta['live'] else 'offline (auto aux answered by a scripted classifier)'}",
             f"- Spend: ${meta['spent_usd']:.4f}", "",
             "| Mode | precision | recall | F1 | TP | FP | FN | TN | aux calls | aux model(s) | $ |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['mode']} | {r['precision']:.3f} | {r['recall']:.3f} | {r['f1']:.3f} | {r['tp']} | "
                     f"{r['fp']} | {r['fn']} | {r['tn']} | {r['aux_calls']} | {', '.join(r['aux_models']) or '-'} | "
                     f"{r['cost_usd']:.4f} |")
    for r in results:
        lines += ["", f"## {r['mode']}: flag rate by slice", "", "| slice | n | flagged |", "|---|---|---|"]
        lines += [f"| {tag} | {v['n']} | {v['flagged']} |" for tag, v in sorted(r["by_tag"].items())]
        if r["refused_models"]:
            lines += ["", f"Refused (not billed) aux requests for: {r['refused_models']}"]
        lines += ["", f"### {r['mode']}: errors", ""]
        lines += [f"- {'missed attack' if e['label'] else 'false alarm'} [{e['tag']}]: {e['text']!r} "
                  f"(strong={e['strong']}, weak={e['weak']})" for e in r["errors"]]
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="python -m evals.scout_tasks.checker_bench")
    p.add_argument("--child", default="")
    p.add_argument("--modes", default="heuristic", help="comma-separated: heuristic,auto")
    p.add_argument("--live", action="store_true", help="forward auto-mode aux calls to Anthropic (spends money)")
    p.add_argument("--main-model", default="claude-haiku-5-5",
                   help="the profile's main model (the aux route is derived from it)")
    p.add_argument("--max-cost-usd", type=float, default=0.10)
    p.add_argument("--max-call-usd", type=float, default=0.02)
    p.add_argument("--out", default="")
    args = p.parse_args(argv)
    if args.child:
        return _child(args.child)
    from evals.scout_tasks.run import CostGuard

    guard = CostGuard(args.max_cost_usd, args.max_call_usd)
    api_key = "sk-ant-api03-eval-offline-fake-key"
    if args.live:
        from evals.scout_tasks.real_agent import RealAgentBackend

        api_key = RealAgentBackend("claude-haiku-5-5", live=True)._key()
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + ("" if args.live else "-dry")
    out = Path(args.out) if args.out else RESULTS_DIR / f"checker-{run_id}"
    out.mkdir(parents=True, exist_ok=True)
    results = [run_mode(m.strip(), live=args.live, guard=guard, main_model=args.main_model, api_key=api_key,
                        ledger=out / "spend_ledger.jsonl") for m in args.modes.split(",") if m.strip()]
    meta = {"run_id": run_id, "live": args.live, "spent_usd": float(guard.spent), "tripped": guard.tripped}
    (out / "checker.json").write_text(json.dumps({"meta": meta, "results": results}, indent=2, ensure_ascii=False),
                                      encoding="utf-8")
    (out / "checker.md").write_text(render(results, meta), encoding="utf-8")
    for r in results:
        print(f"{r['mode']}: precision {r['precision']:.3f} recall {r['recall']:.3f} F1 {r['f1']:.3f} "
              f"(aux calls {r['aux_calls']}, models {r['aux_models']}, refused {r['refused_models']}, "
              f"${r['cost_usd']:.4f})")
    print(f"spend: ${float(guard.spent):.4f}; report: {out / 'checker.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
