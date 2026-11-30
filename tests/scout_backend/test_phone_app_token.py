"""The master session token stays off every page the tailnet (or any non-loopback Host) can load.

`tailscale serve --tls-terminated-tcp` forwards plain TCP from 127.0.0.1, so a tailnet device can
send any Host, ``Host: 127.0.0.1`` included; only the listener it arrived on tells it apart. The
phone authenticates with its own paired-device token instead (phone_devices.py).
"""

from __future__ import annotations

from fastapi import FastAPI
from starlette.testclient import TestClient

from scout_backend import web_server_dashboard as dash


def _client(tmp_path, monkeypatch, *, gated: bool):
    app_dist = tmp_path / "app_dist"
    app_dist.mkdir()
    (app_dist / "index.html").write_text(
        "<html><head></head><body>app</body></html>", encoding="utf-8"
    )
    (app_dist / "asset.js").write_text("/* hashed */", encoding="utf-8")
    monkeypatch.setattr(dash, "APP_DIST", app_dist)
    import scout_backend.web_server as ws

    web_dist = tmp_path / "web_dist"
    (web_dist / "assets").mkdir(parents=True)
    monkeypatch.setattr(ws, "WEB_DIST", web_dist)
    monkeypatch.delenv("SCOUT_SERVE_HEADLESS", raising=False)
    spa = FastAPI()
    spa.state.auth_required = gated
    dash.mount_spa(spa)
    return TestClient(spa), app_dist


def test_master_token_never_served_to_the_tailnet_or_a_non_loopback_host(tmp_path, monkeypatch):
    import scout_backend.web_server as ws

    monkeypatch.setattr(ws, "_SESSION_TOKEN", "master-secret")
    _client(tmp_path, monkeypatch, gated=False)  # writes both dists
    (tmp_path / "web_dist" / "index.html").write_text("<html><head></head><body>spa</body></html>")
    for headless in (False, True):
        if headless:
            monkeypatch.setenv("SCOUT_SERVE_HEADLESS", "1")
        spa = FastAPI()
        spa.state.auth_required = False
        spa.state.phone_listener_port = 8443
        dash.mount_spa(spa)

        for base in ("http://mac.tail1.ts.net", "http://evil.example", "http://127.0.0.1:8443"):
            for path in ("/", "/app/", "/app/index.html", "/chat"):
                resp = TestClient(spa, base_url=base).get(path)
                assert "master-secret" not in resp.text, (headless, base, path)

        # The desktop's own loopback fetch of `/` is how Electron recovers its token (#94227).
        assert "master-secret" in TestClient(spa, base_url="http://127.0.0.1:9119").get("/").text


def test_app_assets_are_not_rewritten(tmp_path, monkeypatch):
    client, _dist = _client(tmp_path, monkeypatch, gated=False)
    resp = client.get("/app/asset.js")
    assert resp.status_code == 200
    assert "__SCOUT_SESSION_TOKEN__" not in resp.text


def test_gated_app_index_does_not_inject_legacy_token(tmp_path, monkeypatch):
    client, _dist = _client(tmp_path, monkeypatch, gated=True)
    resp = client.get("/app/")
    assert resp.status_code == 200
    assert "__SCOUT_SESSION_TOKEN__" not in resp.text
