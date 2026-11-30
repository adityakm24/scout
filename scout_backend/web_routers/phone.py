"""Pair the phone app: the link it scans (Settings → Phone on the desktop) and the private address it
reaches this backend at.

The phone loads Scout's screens from this backend (`/app/`, web_server_dashboard.py) and needs HTTPS
(iOS refuses plain HTTP to anything but the phone itself), so the address is Tailscale's: `tailscale
serve --tls-terminated-tcp 443` puts the backend on the owner's tailnet at
https://<machine>.<tailnet>.ts.net with a real certificate, reachable from their phone anywhere and
from nobody else. HTTPS reverse-proxy Serve advertises HTTP/2 and drops WebSocket CONNECT (Tailscale
#20882), so the phone's live socket never opens; TLS-terminated TCP keeps HTTP/1.1.

Serve forwards to the phone listener (web_server_phone.py), never the desktop's port, and the link
carries a token minted for that one phone (phone_devices.py), which the desktop can revoke.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import subprocess
import threading
import time
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request

from scout_backend import phone_devices
from scout_backend.web_server_phone import is_phone_listener
from scout_platform.resolver import locate_command

router = APIRouter()

# The Mac app ships its CLI inside the bundle; Homebrew and Linux packages put it on PATH.
_TAILSCALE_DIRS = ("/Applications/Tailscale.app/Contents/MacOS", "/opt/homebrew/bin", "/usr/local/bin")
# `serve` prints this and then waits for the tailnet switch. The wait is not part of the request.
_ENABLE_URL = "https://login.tailscale.com/"
_SERVE_WAIT_S = 12


def _tailscale() -> str | None:
    found = locate_command("tailscale", known_dirs=_TAILSCALE_DIRS).command
    if found:
        return found[0]
    mac_cli = locate_command("Tailscale", known_dirs=_TAILSCALE_DIRS[:1]).command
    return mac_cli[0] if mac_cli else None


# This machine's MagicDNS name. `tailscale serve` forwards that name in Host while the
# backend stays bound to loopback; the host check needs the exact name, not every ts.net host.
_TAILNET_HOST: tuple[float, str] | None = None
_TAILNET_TTL_S = 30.0
_TAILNET_LOCK = threading.Lock()


def tailnet_hostname() -> str:
    """Blocking: runs `tailscale status` (up to 15s) when the cached name is stale. Never call it
    on the event loop; request paths use :func:`tailnet_hostname_nowait` / ``_async``."""
    global _TAILNET_HOST
    with _TAILNET_LOCK:
        now = time.monotonic()
        if _TAILNET_HOST is not None and now - _TAILNET_HOST[0] < _TAILNET_TTL_S:
            return _TAILNET_HOST[1]
        name = ""
        cli = _tailscale()
        if cli:
            status = _run(cli, "status", "--json")
            if status.returncode == 0:
                try:
                    info = json.loads(status.stdout or "{}")
                except json.JSONDecodeError:
                    info = None
                if isinstance(info, dict) and info.get("BackendState") == "Running":
                    name = str((info.get("Self") or {}).get("DNSName") or "").rstrip(".").lower()
        _TAILNET_HOST = (time.monotonic(), name)
        return name


def tailnet_hostname_nowait() -> str:
    """The last known name, without waiting: a stale or missing one is refreshed on a thread."""
    cached = _TAILNET_HOST
    if (cached is None or time.monotonic() - cached[0] >= _TAILNET_TTL_S) and not _TAILNET_LOCK.locked():
        threading.Thread(target=tailnet_hostname, name="tailnet-hostname", daemon=True).start()
    return cached[1] if cached else ""


async def tailnet_hostname_async() -> str:
    """The name for an async caller: waits (off the loop) only until the first lookup lands."""
    if _TAILNET_HOST is None:
        return await asyncio.to_thread(tailnet_hostname)
    return tailnet_hostname_nowait()


def _run(*args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
                              stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired as exc:
        # status/serve can sit on a prompt. A hung CLI is a failed check, not a 500.
        return subprocess.CompletedProcess(args, 1, _text(exc.stdout) + _text(exc.stderr), "")


def _text(value: str | bytes | None) -> str:
    if not value:
        return ""
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else value


def _serve_args(cli: str, port: int) -> tuple[str, ...]:
    """TLS-terminated TCP to this backend: HTTPS on the tailnet, HTTP/1.1 to loopback.

    `tailscale serve <port>` is an HTTP/2 reverse proxy. iOS WKWebView then uses RFC 8441
    WebSocket CONNECT, which Serve does not bridge, and the phone sits on
    "WebSocket error before open".
    """
    return (cli, "serve", "--bg", "--yes", "--tls-terminated-tcp", "443", f"tcp://127.0.0.1:{port}")


def _serve(cli: str, port: int) -> subprocess.CompletedProcess:
    """Publish this port. Return as soon as Tailscale says Serve is off, instead of
    waiting out the prompt it leaves open until someone enables it in the admin console.
    """
    args = _serve_args(cli, port)
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True,
                            encoding="utf-8", errors="replace")
    chunks: list[str] = []
    lock = threading.Lock()

    def _read() -> None:
        if proc.stdout is None:
            return
        for line in proc.stdout:
            with lock:
                chunks.append(line)

    def _joined() -> str:
        with lock:
            return "".join(chunks)

    reader = threading.Thread(target=_read, daemon=True)
    reader.start()
    deadline = time.monotonic() + _SERVE_WAIT_S

    def _finish(code: int) -> subprocess.CompletedProcess:
        reader.join(timeout=1)
        text = _joined().strip()
        return subprocess.CompletedProcess(args, code, text or "Tailscale did not publish an address.", "")

    while time.monotonic() < deadline:
        code = proc.poll()
        if code is not None:
            return _finish(code)
        text = _joined()
        if "not enabled" in text.lower() or _ENABLE_URL in text:
            _stop(proc)
            return _finish(1)
        time.sleep(0.1)
    _stop(proc)
    return _finish(1)


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    proc.wait(timeout=2)


def _serve_failure(text: str) -> dict:
    """The sentence and, when Tailscale printed one, the page that turns Serve on."""
    url = next((word.strip(".,)") for word in text.split() if word.strip(".,)").startswith(_ENABLE_URL)), None)
    if url:
        return {
            "enable_url": url,
            "error": f"Tailscale Serve is off for this network. Turn it on, then try again: {url}",
        }
    cleaned = " ".join(text.split())
    return {"error": (cleaned or "Tailscale did not publish an address.")[-400:]}


def _port(request: Request) -> int | None:
    """The phone listener's port (web_server_phone.py): the only port Serve may forward to."""
    port = getattr(request.app.state, "phone_listener_port", None)
    return int(port) if port else None


_NO_LISTENER = ("This backend has no phone listener (it is behind its own sign-in, or no loopback "
                "port was free). Restart Scout, then try again.")


def _desktop_only(request: Request) -> None:
    """Pairing and the device list are the desktop's: a phone token must not mint more tokens
    (which would outlive revoking it) or revoke the other phones."""
    if is_phone_listener(getattr(request, "scope", None)):
        raise HTTPException(status_code=403, detail="Manage phones from the Scout desktop app.")


def _served_ports(serve_status: str) -> set[int]:
    """Loopback ports this machine's Serve config forwards to."""
    ports = set()
    for host in ("127.0.0.1", "localhost"):
        for chunk in serve_status.split(f"{host}:")[1:]:
            digits = "".join(itertools.takewhile(str.isdigit, chunk))
            if digits:
                ports.add(int(digits))
    return ports


def repoint_forward_to_phone_listener(main_port: int, phone_port: int) -> bool:
    """A Serve forward to the main listener predates the phone listener and would hand the tailnet
    the desktop's port; move it to the phone listener. True when it was moved."""
    cli = _tailscale()
    if cli is None:
        return False
    serve = _run(cli, "serve", "status", "--json")
    if serve.returncode != 0 or main_port not in _served_ports(serve.stdout):
        return False
    return _serve(cli, phone_port).returncode == 0


def _tailnet_state(cli: str, port: int) -> dict:
    """Signed in? This machine's tailnet name? Is this backend already served over HTTPS?"""
    status = _run(cli, "status", "--json")
    if status.returncode != 0:
        return {"signed_in": False}
    try:
        info = json.loads(status.stdout or "{}")
    except json.JSONDecodeError:
        return {"signed_in": False}
    if not isinstance(info, dict):
        return {"signed_in": False}
    host = ((info.get("Self") or {}).get("DNSName") or "").rstrip(".")
    if info.get("BackendState") != "Running" or not host:
        return {"signed_in": False}
    serve = _run(cli, "serve", "status", "--json")
    served = serve.returncode == 0 and port in _served_ports(serve.stdout)
    return {"signed_in": True, "host": host, "served": served}


def _pairing(request: Request) -> dict:
    cli = _tailscale()
    port = _port(request)
    if cli is None:
        return {"tailscale": "missing", "link": None}
    if port is None:
        return {"tailscale": "not_served", "link": None, "error": _NO_LISTENER}
    state = _tailnet_state(cli, port)
    if not state["signed_in"]:
        return {"tailscale": "signed_out", "link": None}
    if not state["served"]:
        return {"tailscale": "not_served", "host": state["host"], "link": None}
    # A token for this one phone, never the master session token (phone_devices.py).
    token = phone_devices.pairing_token()
    return {"tailscale": "ready", "host": state["host"],
            "link": f"https://{state['host']}/app/?token={quote(token, safe='')}"}


@router.get("/api/phone/pairing")
async def phone_pairing(request: Request):
    _desktop_only(request)
    return await asyncio.to_thread(_pairing, request)


@router.get("/api/phone/devices")
async def phone_devices_list(request: Request):
    _desktop_only(request)
    return {"devices": await asyncio.to_thread(phone_devices.list_devices)}


@router.delete("/api/phone/devices/{device_id}")
async def phone_device_revoke(device_id: str, request: Request):
    _desktop_only(request)
    if not await asyncio.to_thread(phone_devices.revoke, device_id):
        raise HTTPException(status_code=404, detail="No such phone.")
    return {"ok": True}


@router.post("/api/phone/serve")
async def phone_serve(request: Request):
    """Put this backend on the tailnet over HTTPS (`tailscale serve --tls-terminated-tcp 443`), then pair."""
    _desktop_only(request)

    def _publish():
        cli = _tailscale()
        if cli is None:
            return {"tailscale": "missing", "link": None}
        port = _port(request)
        if port is None:
            return {"tailscale": "not_served", "link": None, "error": _NO_LISTENER}
        result = _serve(cli, port)
        pairing = _pairing(request)
        if result.returncode != 0 and pairing["link"] is None:
            pairing.update(_serve_failure(result.stdout or result.stderr or ""))
        return pairing

    return await asyncio.to_thread(_publish)
