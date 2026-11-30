"""The phone listener: a second loopback port, the only one Tailscale Serve forwards to.

`tailscale serve --tls-terminated-tcp` hands the backend plain TCP from 127.0.0.1, so on a shared
port a tailnet request is indistinguishable from a local one; its Host header is whatever the
sender typed, ``Host: 127.0.0.1`` included. A separate listener makes the origin a fact of the
socket (``scope["server"]``): traffic on it came through the tailnet. There the master session
token is neither served nor accepted, and only a paired device's token (phone_devices.py)
authenticates. The desktop's listener never accepts the tailnet name in Host.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
from typing import Any, Optional

_log = logging.getLogger("scout_backend.web_server")

PHONE_LISTENER_HOST = "127.0.0.1"
# Tailscale sits between the phone and this socket, so a dead phone is a half-open connection
# only a ping notices (the main listener's loopback-only "no ping" reasoning does not apply).
_WS_PING_S = 20.0


def is_phone_listener(scope: Any) -> bool:
    """True when this request arrived on the phone listener."""
    if not isinstance(scope, dict):
        return False
    app = scope.get("app")
    port = getattr(getattr(app, "state", None), "phone_listener_port", None)
    server = scope.get("server")
    return bool(port) and bool(server) and len(server) > 1 and server[1] == port


def _bind(remembered: Optional[int]) -> Optional[socket.socket]:
    for port in ([remembered] if remembered else []) + [0]:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            # Not on Windows: there SO_REUSEADDR lets a second process take a port already bound.
            if os.name != "nt":
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((PHONE_LISTENER_HOST, port))
            return sock
        except OSError:
            sock.close()
    return None


async def start_phone_listener(app: Any, main_config: Any):
    """Serve ``app`` on the phone listener; return its uvicorn Server, or None when there is none.

    Only for an ungated loopback backend: a gated one authenticates every caller itself and does
    not use session or phone tokens. The port from the last run is reused when free, so an existing
    Tailscale Serve forward keeps working across restarts.
    """
    import uvicorn

    from scout_backend import phone_devices

    if getattr(app.state, "auth_required", False):
        return None
    if (getattr(app.state, "bound_host", "") or "") not in {"127.0.0.1", "localhost", "::1"}:
        return None
    try:
        remembered = phone_devices.remembered_listen_port()
    except OSError:
        remembered = None
    sock = _bind(remembered)
    if sock is None:
        _log.warning("phone listener not started: no loopback port could be bound")
        return None
    config = uvicorn.Config(
        main_config.app, host=PHONE_LISTENER_HOST, port=0, log_level="warning", lifespan="off",
        proxy_headers=False, ws_ping_interval=_WS_PING_S, ws_ping_timeout=_WS_PING_S,
        ws_max_size=main_config.ws_max_size, timeout_graceful_shutdown=5,
    )
    config.load()
    server = uvicorn.Server(config)
    server.lifespan = config.lifespan_class(config)
    await server.startup(sockets=[sock])
    port = sock.getsockname()[1]
    app.state.phone_listener_port = port
    if remembered is None:
        try:
            phone_devices.remember_listen_port(port)
        except OSError as exc:
            _log.debug("phone listener port not remembered: %s", exc)
    threading.Thread(
        target=_reconcile_tailscale, args=(int(getattr(app.state, "bound_port", 0) or 0), port),
        name="phone-listener-reconcile", daemon=True,
    ).start()
    return server


def _reconcile_tailscale(main_port: int, phone_port: int) -> None:
    """Learn the tailnet name off the event loop, and move a Serve forward that still targets the
    main listener (paired before the phone listener existed) onto the phone listener."""
    from scout_backend.web_routers import phone

    try:
        phone.tailnet_hostname()
        if main_port:
            phone.repoint_forward_to_phone_listener(main_port, phone_port)
    except Exception:  # noqa: BLE001 — a background tidy-up; the pairing page reports real state
        _log.debug("phone listener tailscale reconcile failed", exc_info=True)
