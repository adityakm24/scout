"""When pondering runs: idle-gated, budget-capped, one profile at a time.

Hooked into the cron tick (``cron/scheduler_tick.py``) because that loop already visits EVERY
served profile under ``_profile_cron_scope`` whenever the gateway or the desktop backend is up.
The tick only calls :func:`maybe_start_ponder` — a few stats and one read-only state.db query,
rate-limited per home — and the pass itself runs on its own context-propagating thread, so a
slow model never holds the tick lock.

A pass starts only when ALL hold for the bound profile: ``memory.ponder.enabled`` (and the
built-in memory store) is on; fewer than ``max_passes_per_day`` passes today; no live turn (no
unexpired session turn lease in that profile's state.db, and no turn running in this process);
the last message is at least ``idle_minutes`` old; and memory or conversations changed since the
last pass. The worker re-binds the profile scope explicitly (home + secret scope) rather than
trusting ambient state, and a per-home file lock keeps two processes from pondering one profile.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)

DEFAULTS = {"enabled": True, "idle_minutes": 30, "max_passes_per_day": 4, "max_input_tokens": 20_000}
_CHECK_INTERVAL_S = 300.0
_STATE_FILE = ".ponder_state.json"
_LOCK_FILE = ".ponder.lock"

_lock = threading.Lock()
_inflight: set = set()
_last_check: Dict[str, float] = {}


def ponder_settings(config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if config is None:
        try:
            from scout_backend.config import load_config_readonly
            config = load_config_readonly() or {}
        except Exception:  # noqa: BLE001
            config = {}
    mem = config.get("memory") if isinstance(config, dict) else None
    raw = (mem or {}).get("ponder") if isinstance(mem, dict) else None
    raw = raw if isinstance(raw, dict) else {}
    out = dict(DEFAULTS)
    from utils import is_truthy_value
    out["enabled"] = is_truthy_value(raw.get("enabled"), default=True) and is_truthy_value(
        (mem or {}).get("memory_enabled"), default=True)
    for key in ("idle_minutes", "max_passes_per_day", "max_input_tokens"):
        try:
            out[key] = max(0, int(raw.get(key, DEFAULTS[key])))
        except (TypeError, ValueError):
            pass
    return out


def _mem_dir(home: Path) -> Path:
    return Path(home) / "memories"


def _today(now: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(now))


def load_state(home: Path) -> Dict[str, Any]:
    try:
        data = json.loads((_mem_dir(home) / _STATE_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(home: Path, state: Dict[str, Any]) -> None:
    from utils import atomic_json_write
    atomic_json_write(_mem_dir(home) / _STATE_FILE, state)


def passes_today(state: Dict[str, Any], now: float) -> int:
    return int(state.get("passes_today") or 0) if state.get("day") == _today(now) else 0


def _db_activity(home: Path, now: float) -> tuple:
    """``(live_turn, last_message_ts)`` from the profile's state.db, read-only. A DB that cannot be
    read reads as busy: skipping a pass is always the safe answer."""
    path = Path(home) / "state.db"
    if not path.exists():
        return False, None
    try:
        from scout_state import _connect_tracked_db
        from scout_state_holders import read_only_db_uri

        conn = _connect_tracked_db(read_only_db_uri(path), tracking_path=path, uri=True, timeout=2.0)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            live = bool("session_turn_leases" in tables and conn.execute(
                "SELECT COUNT(*) FROM session_turn_leases WHERE expires_at > ?", (now,)).fetchone()[0])
            last = conn.execute("SELECT MAX(timestamp) FROM messages").fetchone()[0] if "messages" in tables else None
        finally:
            conn.close()
        return live, (float(last) if last is not None else None)
    except Exception:  # noqa: BLE001
        logger.debug("ponder: state.db activity probe failed for %s", home, exc_info=True)
        return True, None


def _process_turn_live() -> bool:
    try:
        from agent.review_idle_queue import QUEUE
        return getattr(QUEUE, "_live_turns", 0) > 0
    except Exception:  # noqa: BLE001
        return False


def material_mark(home: Path, last_message_ts: Optional[float]) -> float:
    """Newest change to anything pondering reads: index, profile, notes, graph, conversations."""
    mem = _mem_dir(home)
    paths = [mem / "MEMORY.md", mem / "USER.md", mem / "graph.db"]
    if (mem / "notes").is_dir():
        paths += list((mem / "notes").glob("*.md"))
    mtimes = [p.stat().st_mtime for p in paths if p.exists()]
    return max(mtimes + [last_message_ts or 0.0])


@contextmanager
def ponder_profile_scope(home: Path):
    """Bind home + secret scope for the worker thread (the aux model call reads credentials)."""
    from agent.secret_scope import build_profile_secret_scope, reset_secret_scope, set_secret_scope
    from scout_constants import reset_scout_home_override, set_scout_home_override

    home_token = set_scout_home_override(str(home))
    secret_token = None
    try:
        secret_token = set_secret_scope(build_profile_secret_scope(Path(home)), profile_home=str(home))
        yield
    finally:
        if secret_token is not None:
            reset_secret_scope(secret_token)
        reset_scout_home_override(home_token)


@contextmanager
def _home_lock(home: Path):
    """Non-blocking per-home lock across processes; yields False when another process holds it."""
    from scout_constants import mkdir_under_scout_home

    path = mkdir_under_scout_home(_mem_dir(home)) / _LOCK_FILE
    fh = open(path, "a+")
    acquired = False
    try:
        try:
            import fcntl
        except ImportError:
            fcntl = None
        try:
            if fcntl is not None:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            acquired = True
        except OSError:
            acquired = False
        yield acquired
    finally:
        fh.close()


def gate(home: Path, settings: Dict[str, Any], now: float) -> tuple:
    """``(reason, last_message_ts)``; reason is ``"ready"`` when a pass may start."""
    if not settings["enabled"]:
        return "disabled", None
    state = load_state(home)
    if passes_today(state, now) >= settings["max_passes_per_day"]:
        return "daily cap reached", None
    live, last_msg = _db_activity(home, now)
    if live or _process_turn_live():
        return "live turn", last_msg
    if last_msg is not None and now - last_msg < settings["idle_minutes"] * 60:
        return "not idle", last_msg
    if material_mark(home, last_msg) <= float(state.get("material_mark") or 0.0):
        return "no new material", last_msg
    return "ready", last_msg


def run_pass_for_home(home: Path, *, settings: Optional[Dict[str, Any]] = None, llm=None,
                      now: Optional[float] = None) -> Dict[str, Any]:
    """Bind *home*, re-check the gate under the per-home lock, run one pass, record it."""
    from agent.ponder import run_ponder_pass

    home = Path(home)
    with ponder_profile_scope(home):
        settings = settings or ponder_settings()
        now = time.time() if now is None else now
        with _home_lock(home) as acquired:
            if not acquired:
                return {"ok": False, "skipped": "another process is pondering this profile"}
            reason, _last = gate(home, settings, now)
            if reason != "ready":
                return {"ok": False, "skipped": reason}
            state = load_state(home)
            count = passes_today(state, now) + 1
            # Count the pass BEFORE the model call: a crash mid-pass must still spend budget.
            _save_state(home, {**state, "day": _today(now), "passes_today": count})
            result = run_ponder_pass(
                llm=llm, max_input_tokens=settings["max_input_tokens"],
                since=float(state.get("last_pass_at") or 0.0), home=home,
                pass_label=f"pass {count}/{settings['max_passes_per_day']} today",
                still_idle=lambda: not (_db_activity(home, time.time())[0] or _process_turn_live()))
            _save_state(home, {**load_state(home), "day": _today(now), "passes_today": count,
                               "last_pass_at": time.time(), "last_summary": result.get("summary") or "",
                               "last_error": result.get("error") or "",
                               "material_mark": material_mark(home, _db_activity(home, time.time())[1])})
            return result


def maybe_start_ponder(*, now: Optional[float] = None, llm=None, sync: bool = False,
                       rate_limit: bool = True) -> str:
    """Cron-tick entry point for the currently bound profile. Returns why it did or didn't start."""
    from scout_constants import get_scout_home, scout_home_key

    home = Path(get_scout_home())
    key = scout_home_key(home)
    mono = time.monotonic()
    with _lock:
        if key in _inflight:
            return "already running"
        if rate_limit and mono - _last_check.get(key, -_CHECK_INTERVAL_S) < _CHECK_INTERVAL_S:
            return "checked recently"
        _last_check[key] = mono
    settings = ponder_settings()
    reason, _ = gate(home, settings, time.time() if now is None else now)
    if reason != "ready":
        return reason
    with _lock:
        if key in _inflight:
            return "already running"
        _inflight.add(key)

    def _worker():
        try:
            result = run_pass_for_home(home, settings=settings, llm=llm, now=now)
            logger.info("Memory ponder for %s: %s", home.name,
                        result.get("skipped") or result.get("summary") or result.get("error") or "done")
        except Exception:  # noqa: BLE001 — never raise into the ticker
            logger.warning("Memory ponder pass failed for %s", home, exc_info=True)
        finally:
            with _lock:
                _inflight.discard(key)

    if sync:
        _worker()
    else:
        from agent.memory_provider import spawn_context_thread
        spawn_context_thread(_worker, name=f"memory-ponder-{os.getpid()}").start()
    return "started"


def ponder_status(home: Optional[Path] = None) -> Dict[str, Any]:
    from scout_constants import get_scout_home

    home = Path(home or get_scout_home())
    settings, state, now = ponder_settings(), load_state(home), time.time()
    last = state.get("last_pass_at")
    return {"enabled": settings["enabled"], "max_per_day": settings["max_passes_per_day"],
            "runs_today": passes_today(state, now),
            "last_run_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(last)) if last else None,
            "last_summary": state.get("last_summary") or None}
