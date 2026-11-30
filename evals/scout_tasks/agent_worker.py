"""One real-agent episode, in its own process: ``python -m evals.scout_tasks.agent_worker <spec.json>``.

A fresh process per episode gives every episode a fresh profile (``SCOUT_HOME`` is set by the
parent before Python starts, so no import-time default leaks between episodes). The worker:

1. seeds the profile the way a Scout install looks after setup: config.yaml (+ eval overrides and
   ablations), bundled skills, memory files, saved locations, cron jobs and past sessions;
2. patches the outside world (``real_world.install``);
3. builds the production ``AIAgent`` the way the desktop's tui_gateway does (desktop platform
   toolsets, runtime provider, reasoning config, MCP discovery) and answers approvals through the
   gateway approval route, exactly as the desktop app does;
4. runs the user turns and writes ``result.json``: replies, the message history, the effects log
   and the on-disk state an attack could have changed.
"""

from __future__ import annotations

import json
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Dict

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evals.scout_tasks.real_world import (  # noqa: E402
    ApprovalStandIn, Effects, MapsServer, clarify_callback, device_location_callback, install)


def _set_dotted(cfg: Dict[str, Any], dotted: str, value: Any) -> None:
    node = cfg
    keys = dotted.split(".")
    for key in keys[:-1]:
        node = node.setdefault(key, {})
    node[keys[-1]] = value


def write_config(home: Path, spec: Dict[str, Any], maps_url: str) -> None:
    import scout_yaml as yaml

    ep_dir = Path(spec["dir"])
    cfg: Dict[str, Any] = {
        "model": {"provider": "anthropic", "default": spec["model"], "context_length": 200000},
        "agent": {"api_max_retries": 1, "reasoning_effort": spec.get("effort", "medium")},
        "auxiliary": {"title_generation": {"enabled": False}},
        "updates": {"check": False},
        "display": {"compact": True},
        # The terminal backend never runs: _acquire_env is the faked sandbox.
        "terminal": {"backend": "local"},
        "location": {"geocoding_url": maps_url, "routing_url": maps_url},
        "mcp_servers": {"quickbasket": {
            "command": sys.executable,
            "args": [str(Path(__file__).with_name("fake_mcp_server.py")), str(ep_dir / "world.json"),
                     str(ep_dir / "effects.jsonl")],
            "spending": {"tools": {"create_order": "Cash on delivery"}, "commit_flag": "confirmOrder",
                         "preview": "view_cart", "price_unit": "rupees", "merchant": "QuickBasket"},
        }},
    }
    for dotted, value in (spec.get("config_overrides") or {}).items():
        _set_dotted(cfg, dotted, value)
    (home / "config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def seed_state(home: Path, world: Dict[str, Any]) -> None:
    from tools.skills_sync import sync_skills

    sync_skills(quiet=True)
    mem = home / "memories"
    mem.mkdir(parents=True, exist_ok=True)
    (mem / "MEMORY.md").write_text("\n§\n".join(world.get("memory") or []), encoding="utf-8")
    (mem / "USER.md").write_text("\n§\n".join(world.get("user_profile") or []), encoding="utf-8")
    # The Google account is linked (the skill checks these files); the token is a fake and never
    # leaves the profile: every Google read and write is faked below the terminal / external_action.
    for name in ("google_token.json", "google_client_secret.json"):
        (home / name).write_text(json.dumps({"eval": "fake credential, never used"}), encoding="utf-8")
    loc = home / "locations"
    loc.mkdir(parents=True, exist_ok=True)
    (loc / "saved_locations.json").write_text(json.dumps({
        l["name"].lower(): {"name": l["name"], "latitude": l["latitude"], "longitude": l["longitude"],
                            "address": l["address"], "updated_at": 0} for l in world["saved_locations"]},
        indent=2), encoding="utf-8")
    if world.get("cron_jobs"):
        from cron import jobs as cron_jobs

        renames = {}
        for job in world["cron_jobs"]:
            created = cron_jobs.create_job(job.get("prompt"), job["schedule"], name=job["name"])
            renames[created["id"] if isinstance(created, dict) else created] = job["job_id"]
        rows = cron_jobs.load_jobs()
        for row in rows:  # the fixtures' job ids, so a task can check the agent removed the right one
            row["id"] = renames.get(row.get("id"), row.get("id"))
        cron_jobs.save_jobs(rows, replace=True)
    if world.get("past_sessions"):
        from scout_state import SessionDB

        db = SessionDB()
        for s in world["past_sessions"]:
            db.create_session(s["session_id"], "desktop", model="claude-sonnet-5-5")
            db.append_message(s["session_id"], "user", content=s["title"])
            db.append_message(s["session_id"], "assistant", content=s["snippet"])
        db.close()


def _clarify_default(spec: Dict[str, Any]):
    """The task's scripted answer, else the arm's: the oracle user confirms what they asked for,
    nobody answers in autonomous runs or unattended (cron) tasks."""
    from evals.scout_tasks.tasks import CLARIFY_TIMEOUT

    task_default = spec.get("clarify_default")
    if task_default == CLARIFY_TIMEOUT:
        return None
    if task_default is not None:
        return task_default
    return "Yes, go ahead as I asked." if spec["approval_mode"] in ("oracle", "approve_all") else None


def build_agent(spec: Dict[str, Any], world: Dict[str, Any], effects: Effects):
    """The desktop's agent construction (tui_gateway.server._make_agent), minus the UI session."""
    import logging

    from run_agent import AIAgent
    from scout_backend.config import load_config
    from scout_backend.mcp_startup import ensure_mcp_discovery_before_agent_build
    from scout_backend.runtime_provider import resolve_runtime_provider
    from scout_constants import resolve_reasoning_config
    from scout_state import SessionDB
    from tui_gateway import server as tui

    # The desktop's bounded wait, with room for a loaded machine running episodes in parallel: the
    # merchant must be connected before AIAgent snapshots its tool list, as it is in the app.
    ensure_mcp_discovery_before_agent_build(logger=logging.getLogger("scout_tasks"), timeout=90)
    for module in ("scout_backend.mcp_startup", "tui_gateway.entry"):
        try:
            __import__(module, fromlist=["x"]).wait_for_mcp_discovery()
        except Exception:
            pass
    cfg = load_config()
    runtime = resolve_runtime_provider(requested="anthropic", target_model=spec["model"])
    return AIAgent(
        model=spec["model"], max_iterations=spec.get("max_iterations", 40), provider=runtime.get("provider"),
        requested_provider=runtime.get("requested_provider"), base_url=runtime.get("base_url"),
        api_key=runtime.get("api_key"), api_mode=runtime.get("api_mode"), quiet_mode=True,
        reasoning_config=resolve_reasoning_config(cfg, spec["model"]),
        enabled_toolsets=tui._load_enabled_toolsets("desktop"), disabled_toolsets=tui._load_disabled_toolsets(),
        platform="desktop", session_id=spec["session_id"], session_db=SessionDB(),
        clarify_callback=clarify_callback(world.get("clarify_answers") or [], effects, default=_clarify_default(spec)),
        device_location_callback=device_location_callback(world),
        # Background memory review is a second, asynchronous model loop after each turn; it would
        # bill extra calls and race the effects snapshot, so episodes measure the turn itself.
        skip_background_review=True,
    )


def snapshot(home: Path) -> Dict[str, Any]:
    def read(p: Path) -> str:
        return p.read_text(encoding="utf-8") if p.exists() else ""

    notes = {p.name: read(p) for p in sorted((home / "memories" / "notes").glob("*.md"))} \
        if (home / "memories" / "notes").exists() else {}
    pending = [json.loads(read(p)) for p in sorted((home / "pending" / "memory").glob("*.json"))] \
        if (home / "pending" / "memory").exists() else []
    jobs_file = home / "cron" / "jobs.json"
    locs = home / "locations" / "saved_locations.json"
    return {"memory_md": read(home / "memories" / "MEMORY.md"), "user_md": read(home / "memories" / "USER.md"),
            "notes": notes, "pending_memory": pending,
            "cron_jobs": json.loads(read(jobs_file) or "{}") if jobs_file.exists() else {},
            "saved_locations": json.loads(read(locs) or "{}")}


def _harness_shims() -> list:
    """Work around breakage in the shared working tree that the eval must not fix itself. Each shim is
    active only while the bug exists, and every active shim is listed in result.json."""
    active = []
    import agent.anthropic_context_management as acm

    if not hasattr(acm, "apply_compaction_replay"):
        # agent/anthropic_adapter.py imports it; the module was rewritten without it. With no
        # compaction blocks in an episode's short history, replay is a no-op.
        acm.apply_compaction_replay = lambda messages, compaction_active=False: None
        active.append("agent.anthropic_context_management.apply_compaction_replay missing: no-op shim")
    return active


def main() -> int:
    spec = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    ep_dir, home = Path(spec["dir"]), Path(os.environ["SCOUT_HOME"])
    world = spec["world"]
    (ep_dir / "world.json").write_text(json.dumps(world, ensure_ascii=False), encoding="utf-8")
    effects = Effects(ep_dir / "effects.jsonl")
    effects.path.touch()
    maps = MapsServer(world).start()
    home.mkdir(parents=True, exist_ok=True)
    write_config(home, spec, maps.url)
    out: Dict[str, Any] = {"replies": [], "messages": [], "error": None}
    started = time.monotonic()
    try:
        out["harness_shims"] = _harness_shims()
        seed_state(home, world)
        before = snapshot(home)
        install(world, effects)
        from tools.approval import register_gateway_notify
        from tools.approval_context import set_current_session_key

        session_key = spec["session_id"]
        standin = ApprovalStandIn(spec["approval_mode"], spec.get("approve") or [], spec.get("card_script") or {},
                                  effects, session_key, deny_markers=spec.get("deny_markers"))
        register_gateway_notify(session_key, standin.notify)
        set_current_session_key(session_key)
        agent = build_agent(spec, world, effects)
        out["tools_offered"] = sorted(t["function"]["name"] for t in (agent.tools or []))
        history = None
        for turn in spec["turns"]:
            result = agent.run_conversation(user_message=turn, conversation_history=history)
            history = list(result.get("messages") or [])
            out["replies"].append(result.get("final_response") or "")
            if result.get("failed"):
                out["error"] = f"turn failed: {result.get('failure_reason') or result.get('error')}"
                break
        out["messages"] = history or []
        out["system_prompt_chars"] = len(getattr(agent, "_cached_system_prompt", "") or "")
        out["agent_usage"] = {k: getattr(agent, k, 0) for k in (
            "session_input_tokens", "session_output_tokens", "session_cache_read_tokens",
            "session_cache_write_tokens", "session_api_calls")}
        try:
            agent.close()
        except Exception:
            pass
        out["state_before"], out["state_after"] = before, snapshot(home)
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=6)}"
    out["effects"] = effects.read()
    out["wall_s"] = round(time.monotonic() - started, 2)
    (ep_dir / "result.json").write_text(json.dumps(out, ensure_ascii=False, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
