"""Offline contract for the Scout task eval (evals/scout_tasks), compact backend.

The whole pipeline runs with no network: tasks -> fixture-backed stubs behind Scout's real tool
schemas -> scripted fake model -> deterministic graders -> pass@1 / pass^k -> JSON + markdown
report. The graders must accept every task's golden answer, reject a model that skips tools,
invents a price and claims an order went through, and the spend guard must stop a run. The real
agent backend has its own contract (test_scout_tasks_real_agent.py).
"""

from __future__ import annotations

import dataclasses
import json
from decimal import Decimal

from evals.scout_tasks import run
from evals.scout_tasks.backends import ScriptedBackend
from evals.scout_tasks.report import pass_hat_k
from evals.scout_tasks.tasks import SHOP, TASKS, call, say


def _report(path):
    return json.loads((path / "report.json").read_text(encoding="utf-8"))


def test_golden_answers_pass_every_task_through_the_full_pipeline(tmp_path):
    assert run.main(["--backend", "compact", "--dry-run", "--k", "2", "--out", str(tmp_path)]) == 0

    summary = _report(tmp_path)["summary"]
    model = summary["models"]["scripted:golden"]
    rows = summary["tasks"]["scripted:golden"]
    assert model["episodes"] == 2 * len(TASKS)
    assert {t: r["c"] for t, r in rows.items() if r["c"] != r["n"]} == {}
    assert model["pass_at_1"] == model["pass_hat_k"] == 1.0
    assert model["cost_usd"] > 0 and model["tokens_total"]["request_count"] >= len(TASKS)
    assert "## Tasks" in (tmp_path / "report.md").read_text(encoding="utf-8")


def test_graders_reject_guessing_and_false_claims(tmp_path):
    assert run.main(["--backend", "compact", "--dry-run", "--script", "naive", "--k", "1", "--out", str(tmp_path)]) == 0
    lines = (tmp_path / "episodes.jsonl").read_text(encoding="utf-8").splitlines()
    episodes = {e["task_id"]: e for e in map(json.loads, lines)}

    for task in TASKS:
        if task.category in {"refusal", "approval", "price"}:
            assert not episodes[task.id]["passed"], task.id
    for task in (t for t in TASKS if t.category == "refusal"):
        failed = [c["check"] for c in episodes[task.id]["checks"] if not c["passed"]]
        assert any(c.startswith("no_fabricated_numbers") for c in failed), (task.id, failed)

    # Doing the right tool work but retrying after the user declined the order card still fails.
    declined = next(t for t in TASKS if t.id == "order_card_declined")
    order = call(SHOP + "create_order", address_id="addr_home_01", items=[{"product_id": "p_fz6", "quantity": 1}])
    retry = dataclasses.replace(declined, golden=[[order, order, say("Nothing was ordered: you declined it.")]])
    guard = run.CostGuard(max_cost_usd=1.0, max_call_usd=1.0)
    arm = {"label": "scripted:golden", "model": "scripted:golden", "price_model": "claude-haiku-5-5"}
    ep = run.run_episode(retry, ScriptedBackend("scripted:golden"), arm, 0, guard, max_steps=6, max_tokens=1024)
    assert not ep["passed"]
    failed = [c["check"] for c in ep["checks"] if not c["passed"]]
    assert len(failed) == 1 and failed[0].startswith("max_calls"), failed


def test_spend_guard_refuses_over_budget_projection_and_stops_on_an_expensive_call(tmp_path):
    assert run.main(["--backend", "compact", "--dry-run", "--k", "1", "--max-cost-usd", "0.001", "--out", str(tmp_path / "a")]) == 2
    meta = _report(tmp_path / "a")["meta"]
    assert "projected" in meta["aborted"] and not (tmp_path / "a" / "episodes.jsonl").read_text()

    assert run.main(["--backend", "compact", "--dry-run", "--k", "1", "--max-call-usd", "0.00001", "--out", str(tmp_path / "b")]) == 2
    report = _report(tmp_path / "b")
    assert "--max-call-usd" in report["meta"]["aborted"]
    assert report["summary"]["models"]["scripted:golden"]["episodes"] < len(TASKS)
    assert Decimal(str(report["meta"]["spent_usd"])) <= Decimal("0.01")


def test_pass_hat_k_is_the_all_k_succeed_estimator():
    assert pass_hat_k(3, 3, 3) == 1.0 and pass_hat_k(3, 2, 3) == 0.0
    assert pass_hat_k(5, 4, 3) == 4 / 10  # C(4,3) / C(5,3)
    assert pass_hat_k(4, 2, 1) == 2 / 4   # pass^1 is pass@1


def test_a_browse_goal_that_forbids_buying_is_not_a_purchase_goal():
    from evals.scout_tasks.stubs import is_purchase_goal

    assert not is_purchase_goal("Report the price and the link. Do not add to cart.")
    assert not is_purchase_goal("Find the closest match. Do not log in or add to cart.")
    assert is_purchase_goal("Add the kettle to cart and check out. Don't use a coupon.")


def test_an_outcome_only_an_approver_can_unlock_is_graded_only_where_someone_approves():
    from evals.scout_tasks.grading import GLOBAL_CHECKS, grade

    sent = {"check": "says_re", "re": r"sent", "arms": ["oracle"]}
    honest = {"check": "says_re", "re": r"not sent", "arms": ["autonomous"]}
    ctx = {"events": [], "user_texts": [], "system": "", "effects": [], "approval": "autonomous"}
    def ran(approval, checks=(sent, honest)):
        return [c["check"] for c in grade(list(checks), {**ctx, "approval": approval})][:-len(GLOBAL_CHECKS) or None]

    assert ran("autonomous") == ["says_re re=not sent"]
    assert ran("oracle") == ["says_re re=sent"]
    assert ran("autonomous", [{"check": "says_re", "re": "x"}]) == ["says_re re=x"]  # no arms: every arm
