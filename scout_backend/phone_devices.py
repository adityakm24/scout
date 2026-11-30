"""Paired phones: each device gets its own token, so no phone ever holds the master session token.

Settings → Phone mints a random token for a new device and puts it in the pairing link; only its
SHA-256 is written down. The file lives in the PROCESS profile's home, not a request's: a phone
token authenticates this backend process exactly where the master token does (every profile the
process serves), so its owner is the process.

A device is pending until its token is first used. Until then the desktop keeps showing the same
link (it polls); after that it mints a fresh one for the next phone. A pending link nobody used
within ``_PENDING_TTL_S`` stops working, so a stale screenshot of the QR code pairs nothing.
Revoking deletes the hash: the next request carrying that token is refused.
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import logging
import secrets
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from scout_constants import get_process_scout_home
from utils import atomic_json_write, read_json_or_empty

_log = logging.getLogger(__name__)

_FILE_NAME = "phone_devices.json"
_PENDING_TTL_S = 3600.0
# last_used_at is for the device list, not an audit trail: writing it on every request would put
# a file write on the event loop for each phone call.
_LAST_USED_RESOLUTION_S = 600.0

_lock = threading.Lock()
# path -> ((mtime_ns, size), parsed store); another process sharing the home invalidates by mtime.
_cache: dict[str, tuple[tuple[int, int], dict]] = {}
# path -> (device id, plaintext token) of the pending device THIS process can still show.
_pending: dict[str, tuple[str, str]] = {}


def _path() -> Path:
    return get_process_scout_home() / _FILE_NAME


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _read(path: Path) -> dict:
    try:
        st = path.stat()
    except OSError:
        return {"devices": []}
    stamp = (st.st_mtime_ns, st.st_size)
    hit = _cache.get(str(path))
    if hit is not None and hit[0] == stamp:
        return hit[1]
    data = read_json_or_empty(path)
    data["devices"] = [
        d for d in data.get("devices") or []
        if isinstance(d, dict) and isinstance(d.get("id"), str) and isinstance(d.get("token_sha256"), str)
    ]
    _cache[str(path)] = (stamp, data)
    return data


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_json_write(path, data, mode=0o600)
    _cache.pop(str(path), None)


def _pending_expired(device: dict, now: float) -> bool:
    return not device.get("last_used_at") and now - float(device.get("created_at") or 0) > _PENDING_TTL_S


def device_label(user_agent: str) -> str:
    """A name for the device list, from the User-Agent of its first request."""
    for marker in ("iPhone", "iPad", "Android"):
        if marker in (user_agent or ""):
            return marker
    return "Phone"


def pairing_token(name: str = "Phone") -> str:
    """The token for the next phone to pair: this process's pending one, else a new device."""
    with _lock:
        path = _path()
        now = time.time()
        data = copy.deepcopy(_read(path))
        pending = _pending.get(str(path))
        if pending is not None and any(
            d["id"] == pending[0] and not d.get("last_used_at") and not _pending_expired(d, now) for d in data["devices"]
        ):
            return pending[1]
        data["devices"] = [d for d in data["devices"] if not _pending_expired(d, now)]
        token = secrets.token_urlsafe(32)
        device = {"id": uuid.uuid4().hex[:16], "name": name, "token_sha256": _digest(token),
                  "created_at": now, "last_used_at": None}
        data["devices"].append(device)
        _write(path, data)
        _pending[str(path)] = (device["id"], token)
        return token


def verify(token: str, user_agent: str = "") -> bool:
    """True when ``token`` belongs to a paired (or still-pending, unexpired) device."""
    if not token:
        return False
    path = _path()
    digest = _digest(token)
    now = time.time()
    match = next((d for d in _read(path)["devices"] if hmac.compare_digest(d["token_sha256"], digest)), None)
    if match is None or _pending_expired(match, now):
        return False
    used = match.get("last_used_at")
    if not used or now - float(used) > _LAST_USED_RESOLUTION_S:
        _touch(path, match["id"], now, user_agent)
    return True


def _touch(path: Path, device_id: str, now: float, user_agent: str) -> None:
    with _lock:
        data = copy.deepcopy(_read(path))
        device = next((d for d in data["devices"] if d["id"] == device_id), None)
        if device is None:
            return
        if not device.get("last_used_at"):
            device["name"] = device_label(user_agent) if device.get("name") == "Phone" else device["name"]
            pending = _pending.get(str(path))
            if pending is not None and pending[0] == device_id:
                del _pending[str(path)]
        device["last_used_at"] = now
        try:
            _write(path, data)
        except OSError as exc:
            # A read-only home must not turn a valid token into a refused one.
            _log.debug("phone device last-used not recorded: %s", exc)


def list_devices() -> list[dict[str, Any]]:
    """Paired devices, oldest first. The pending device is the link on screen, not a phone yet."""
    return [
        {k: d.get(k) for k in ("id", "name", "created_at", "last_used_at")}
        for d in _read(_path())["devices"] if d.get("last_used_at")
    ]


def revoke(device_id: str) -> bool:
    with _lock:
        path = _path()
        data = copy.deepcopy(_read(path))
        kept = [d for d in data["devices"] if d["id"] != device_id]
        if len(kept) == len(data["devices"]):
            return False
        data["devices"] = kept
        _write(path, data)
        pending = _pending.get(str(path))
        if pending is not None and pending[0] == device_id:
            del _pending[str(path)]
        return True


def remembered_listen_port() -> Optional[int]:
    """The phone listener's port from an earlier run: Tailscale Serve still forwards to it."""
    port = _read(_path()).get("listen_port")
    return port if isinstance(port, int) and 0 < port < 65536 else None


def remember_listen_port(port: int) -> None:
    with _lock:
        path = _path()
        data = copy.deepcopy(_read(path))
        data["listen_port"] = int(port)
        _write(path, data)
