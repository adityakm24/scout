import json
import pytest
from tools.commute_eta_sync_tool import (
    start_commute_eta_sync,
    cancel_commute_eta_sync,
    get_commute_eta_sync_status,
    set_commute_arrival_reminder,
    update_commute_from_background_location,
    _storage_path,
    _tracking_fields,
    _normalize_legacy_tracking,
    _write_active_sync,
)

def test_commute_eta_sync_lifecycle(tmp_path, monkeypatch):
    test_storage = tmp_path / "active_sync.json"
    monkeypatch.setattr("tools.commute_eta_sync_tool._storage_path", lambda: test_storage)

    # 1. Idle status
    idle = json.loads(get_commute_eta_sync_status())
    assert idle["active"] is False

    # 2. Start sync
    payload = {
        "merchant_provider": "Zepto",
        "action": "execute_auto_checkout",
        "cart_id": "cart_123",
        "delivery_address_id": "addr_home",
    }
    res_str = start_commute_eta_sync(
        destination_lat=12.9716,
        destination_lng=77.5946,
        target_eta_minutes=20,
        transport_mode="driving",
        action_payload=payload,
    )
    res = json.loads(res_str)
    assert res["success"] is True
    assert res["status"] == "tracking"
    assert res["details"]["destination"]["lat"] == 12.9716
    assert res["details"]["target_eta_minutes"] == 20

    # 3. Active status
    status = json.loads(get_commute_eta_sync_status())
    assert status["active"] is True
    assert status["action_payload"]["cart_id"] == "cart_123"

    # 4. Cancel sync
    cancel_res = json.loads(cancel_commute_eta_sync())
    assert cancel_res["success"] is True
    assert cancel_res["status"] == "cancelled"

    # 5. Idle again
    idle2 = json.loads(get_commute_eta_sync_tool_status := get_commute_eta_sync_status())
    assert idle2["active"] is False


def test_resolve_saved_location_avoids_false_matches(monkeypatch):
    from tools.commute_eta_sync_tool import resolve_saved_location

    fake_locs = {
        "home": {
            "name": "Home",
            "latitude": 12.9948,
            "longitude": 77.6168,
            "address": "Fraser Town, Bengaluru",
        },
        "work": {
            "name": "Work",
            "latitude": 12.9738,
            "longitude": 77.6019,
            "address": "Saint Mark's Road, Bangalore",
        },
    }
    monkeypatch.setattr("tools.commute_eta_sync_tool.get_saved_locations", lambda: fake_locs)

    # Specific destinations should NOT match 'work' or 'home'
    assert resolve_saved_location("work at Acme Tower") is None
    assert resolve_saved_location("Acme Tower") is None
    assert resolve_saved_location("Starbucks Indiranagar") is None

    # Standalone intent should match
    res_work = resolve_saved_location("work")
    assert res_work is not None
    assert res_work["name"] == "Work"

    res_office = resolve_saved_location("office")
    assert res_office is not None
    assert res_office["name"] == "Work"

    res_home = resolve_saved_location("home")
    assert res_home is not None
    assert res_home["name"] == "Home"


def test_tracking_fields_keep_svg_out_of_summary():
    fields = _tracking_fields(
        "Harmony Little Nest",
        25,
        15,
        10,
        5.2,
        has_target_eta=True,
        origin_address="Sindhi Colony, Bengaluru",
    )
    assert fields["tracking_card_markdown"].startswith("```svg")
    assert "```svg" not in fields["tracking_summary"]
    assert "Sindhi Colony" in fields["tracking_summary"]
    assert fields["order_timing_advice"] == fields["tracking_summary"]


def test_normalize_legacy_tracking_splits_combined_field():
    legacy = {
        "order_timing_advice": "```svg\n<svg></svg>\n```\n\n🟢 **Commute Tracking Active**\n• **Destination:** Home",
    }
    _normalize_legacy_tracking(legacy)
    assert legacy["tracking_card_markdown"].startswith("```svg")
    assert "Destination" in legacy["tracking_summary"]
    assert "```svg" not in legacy["order_timing_advice"]


def test_start_sync_stores_split_tracking_fields(tmp_path, monkeypatch):
    test_storage = tmp_path / "active_sync.json"
    monkeypatch.setattr("tools.commute_eta_sync_tool._storage_path", lambda: test_storage)

    res = json.loads(
        start_commute_eta_sync(
            destination_lat=12.9716,
            destination_lng=77.5946,
            target_eta_minutes=20,
            action_payload={"merchant_provider": "Zepto"},
        )
    )
    assert res["tracking_card_markdown"].startswith("```svg")
    assert "```svg" not in res["tracking_summary"]
    assert res["details"]["tracking_summary"] == res["tracking_summary"]


def test_background_location_triggers_each_arrival_threshold_once(tmp_path, monkeypatch):
    test_storage = tmp_path / "active_sync.json"
    monkeypatch.setattr("tools.commute_eta_sync_tool._storage_path", lambda: test_storage)
    monkeypatch.setattr("tools.cronjob_job_args._origin_from_env", lambda *_args, **_kwargs: None)
    active = {
        "sync_id": "sync-test",
        "status": "tracking",
        "created_at": time.time(),
        "last_checked_at": time.time(),
        "last_user_eta_minutes": 40,
        "destination": {"name": "Home", "lat": 12.9, "lng": 77.6},
        "target_eta_minutes": None,
        "arrival_reminders": [],
    }
    _write_active_sync(active)
    assert json.loads(set_commute_arrival_reminder(15, "Call before arriving"))["success"]
    assert json.loads(set_commute_arrival_reminder(5, "Get ready to park"))["success"]

    route_etas = iter([12, 4, 2])

    def fake_location_tool(*, to_latitude, to_longitude, callback):
        assert json.loads(callback()) == {"latitude": 12.8, "longitude": 77.5}
        assert (to_latitude, to_longitude) == (12.9, 77.6)
        eta = next(route_etas)
        return json.dumps({
            "address": "Current location",
            "device": "iPhone",
            "drive": {"drive_minutes_estimate": eta, "road_km_estimate": 3.2},
        })

    monkeypatch.setattr("tools.device_location_tool.device_location_tool", fake_location_tool)
    delivered = []
    monkeypatch.setattr(
        "planner.reminders.add_reminder",
        lambda text, when, **kwargs: delivered.append((text, when, kwargs))
        or {"reminder": {"id": f"job-{len(delivered)}"}},
    )

    first = update_commute_from_background_location("sync-test", 12.8, 77.5)
    second = update_commute_from_background_location("sync-test", 12.8, 77.5)
    third = update_commute_from_background_location("sync-test", 12.8, 77.5)

    assert [item[0] for item in delivered] == ["Call before arriving", "Get ready to park"]
    assert all(item[1] == "in 1m" and item[2]["deliver"] == "bot-chat" for item in delivered)
    assert len(first["triggered_reminders"]) == 1
    assert len(second["triggered_reminders"]) == 1
    assert third["triggered_reminders"] == []


# --- plus codes, geocoder etiquette, session-file integrity ---------------------------------------

import threading
import time
import urllib.error
import urllib.request
from collections import OrderedDict

import tools.commute_eta_sync_tool as commute
import tools.device_location_tool as device_location
from tools.commute_eta_sync_tool import geocode_address
from tools.registry import registry

# Gateway of India, Mumbai, and its plus code worked out by hand from the OLC spec.
GATEWAY = (18.9221, 72.8347)
GATEWAY_FULL_CODE = "7JCJWRCM+RV"
GATEWAY_SHORT_CODE = "WRCM+RV"


class _Response:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _offline(*_args, **_kwargs):
    raise urllib.error.URLError("offline")


@pytest.fixture
def fast_geocoder(monkeypatch):
    monkeypatch.setattr(device_location, "_NOMINATIM_MIN_INTERVAL_S", 0.0)
    monkeypatch.setattr(commute, "_GEOCODE_CACHE", OrderedDict())


# Inside the device's own 1-degree cell, and across both cell edges (Thane-side, Navi Mumbai-side).
@pytest.mark.parametrize("device_at", [(18.94, 72.835), (19.2, 73.3)])
def test_short_plus_code_resolves_to_the_cell_nearest_the_device(device_at, monkeypatch, fast_geocoder):
    monkeypatch.setattr(urllib.request, "urlopen", _offline)
    device_location.device_location_tool(
        callback=lambda: json.dumps({"latitude": device_at[0], "longitude": device_at[1]}))

    lat, lng, _ = geocode_address(GATEWAY_SHORT_CODE)
    full_lat, full_lng, _ = geocode_address(GATEWAY_FULL_CODE)

    assert (lat, lng) == pytest.approx((full_lat, full_lng), abs=1e-6)
    assert (lat, lng) == pytest.approx(GATEWAY, abs=1e-3)


def test_short_plus_code_without_a_reference_asks_for_a_full_code_or_locality(monkeypatch, fast_geocoder):
    monkeypatch.setattr(urllib.request, "urlopen", _offline)
    refused = json.loads(registry.dispatch("set_saved_location", {"name": "Gym", "address": GATEWAY_SHORT_CODE}))
    assert "full plus code" in refused["error"] and "locality" in refused["error"]
    assert commute.get_saved_locations() == {}

    # A locality written beside the code is the reference: Colaba is in the same cell as the Gateway.
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout: _Response(
        [{"lat": "18.9067", "lon": "72.8147", "display_name": "Colaba, Mumbai"}]))
    saved = json.loads(registry.dispatch(
        "set_saved_location", {"name": "Gym", "address": f"{GATEWAY_SHORT_CODE}, Colaba, Mumbai"}))
    location = saved["location"]
    assert (location["latitude"], location["longitude"]) == pytest.approx(GATEWAY, abs=1e-3)


def test_geocoder_requests_are_spaced_at_least_the_minimum_interval(monkeypatch):
    stamps = []

    def fake_urlopen(req, timeout):
        stamps.append(time.monotonic())
        assert req.get_header("User-agent") == device_location.USER_AGENT
        return _Response([])  # no match, so every progressive candidate is tried

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    geocode_address("Flat 4, 12th Main, Indiranagar")

    gaps = [later - earlier for earlier, later in zip(stamps, stamps[1:])]
    assert len(stamps) >= 3
    assert min(gaps) >= device_location._NOMINATIM_MIN_INTERVAL_S * 0.95


def test_geocode_cache_is_bounded_and_serves_recent_answers(monkeypatch, fast_geocoder):
    calls = []

    def fake_urlopen(req, timeout):
        calls.append(req.full_url)
        return _Response([{"lat": "12.97", "lon": "77.64", "display_name": "Indiranagar"}])

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    queries = [f"Shop {i}, Indiranagar" for i in range(commute._GEOCODE_CACHE_MAX + 40)]
    for query in queries:
        geocode_address(query)
    assert len(commute._GEOCODE_CACHE) <= commute._GEOCODE_CACHE_MAX

    before = len(calls)
    geocode_address(queries[-1])
    assert len(calls) == before


def test_concurrent_arrival_reminders_are_all_kept(tmp_path, monkeypatch):
    test_storage = tmp_path / "active_sync.json"
    monkeypatch.setattr("tools.commute_eta_sync_tool._storage_path", lambda: test_storage)
    monkeypatch.setattr("tools.cronjob_job_args._origin_from_env", lambda *_args, **_kwargs: None)
    _write_active_sync({"sync_id": "sync-race", "status": "tracking", "created_at": time.time(),
                        "destination": {"name": "Home", "lat": 12.9, "lng": 77.6}})

    real_read = commute._read_active_sync

    def slow_read():
        data = real_read()
        time.sleep(0.05)  # widen the window between reading the session and writing it back
        return data

    monkeypatch.setattr(commute, "_read_active_sync", slow_read)
    texts = [f"reminder {i}" for i in range(6)]
    threads = [threading.Thread(target=set_commute_arrival_reminder, args=(i + 1, text))
               for i, text in enumerate(texts)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    kept = [item["reminder_text"] for item in real_read()["arrival_reminders"]]
    assert sorted(kept) == sorted(texts)


def test_an_unreadable_session_file_is_not_reported_as_idle(tmp_path, monkeypatch, caplog):
    test_storage = tmp_path / "active_sync.json"
    monkeypatch.setattr("tools.commute_eta_sync_tool._storage_path", lambda: test_storage)
    started = json.loads(start_commute_eta_sync(destination_lat=12.9716, destination_lng=77.5946,
                                                target_eta_minutes=12))

    test_storage.write_text('{"sync_id": "' + started["sync_id"][:6], encoding="utf-8")  # torn write
    status = json.loads(get_commute_eta_sync_status())

    assert status["active"] is True and status["sync_id"] == started["sync_id"]
    assert any("unreadable" in record.getMessage() for record in caplog.records)


def test_a_trip_left_tracking_for_hours_ends_instead_of_blocking_new_questions(tmp_path, monkeypatch):
    """A trip nobody stopped stays 'tracking' forever otherwise; the agent then refuses to start a
    new ETA because it would 'break' the old one. Past the staleness window it reads as no trip."""
    import json
    import time as _time

    from tools import commute_eta_sync_tool as mod

    store = tmp_path / "active_sync.json"
    monkeypatch.setattr("tools.commute_eta_sync_tool._storage_path", lambda: store)
    now = _time.time()

    store.write_text(json.dumps({"sync_id": "fresh", "status": "tracking", "created_at": now - 600,
                                 "last_checked_at": now - 60}))
    assert mod._read_active_sync()["sync_id"] == "fresh"

    old = now - mod.STALE_SESSION_SECONDS - 60
    store.write_text(json.dumps({"sync_id": "old", "status": "tracking", "created_at": old,
                                 "last_checked_at": old}))
    assert mod._read_active_sync() is None
    assert not store.exists()
