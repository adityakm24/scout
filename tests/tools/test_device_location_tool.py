"""device_location relays the app's answer and estimates the drive to a destination."""

import json

from tools.device_location_tool import device_location_tool, drive_estimate

OFFICE = (12.9530, 77.6421)  # Domlur, Bengaluru
HOME = (12.9988, 77.6141)    # Frazer Town, ~6 km away


def test_drive_estimate_grows_with_distance_and_is_never_zero():
    near = drive_estimate(*HOME, HOME[0] + 0.001, HOME[1])
    far = drive_estimate(*OFFICE, *HOME)
    assert near["drive_minutes_estimate"] >= 1
    assert far["road_km_estimate"] > far["straight_line_km"] > 0
    assert far["drive_minutes_estimate"] > near["drive_minutes_estimate"]


def test_location_with_a_destination_carries_the_drive():
    answer = json.dumps({"latitude": OFFICE[0], "longitude": OFFICE[1], "accuracy": 20, "device": "phone"})
    result = json.loads(device_location_tool(*HOME, callback=lambda: answer))
    assert (result["latitude"], result["device"]) == (OFFICE[0], "phone")
    assert result["drive"]["drive_minutes_estimate"] == drive_estimate(*OFFICE, *HOME)["drive_minutes_estimate"]


def test_a_refusal_or_no_app_is_an_error_the_agent_can_relay():
    refused = json.loads(device_location_tool(callback=lambda: json.dumps({"error": "Location access was not allowed."})))
    assert "not allowed" in refused["error"]
    assert "error" in json.loads(device_location_tool(callback=lambda: ""))
    assert "Scout app" in json.loads(device_location_tool(callback=None))["error"]


# --- where coordinates go ---------------------------------------------------------------------

import urllib.request

import pytest

import scout_backend.config as scout_config
from scout_constants import get_scout_home


@pytest.fixture
def location_config():
    def write(**location):
        lines = ["location:"] + [f"  {key}: {json.dumps(value)}" for key, value in location.items()]
        (get_scout_home() / "config.yaml").write_text("\n".join(lines) + "\n", encoding="utf-8")
        scout_config._LOAD_CONFIG_CACHE.clear()

    yield write
    scout_config._LOAD_CONFIG_CACHE.clear()


class _Response:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_drive_time_is_the_configured_routers_own_duration(location_config, monkeypatch):
    location_config(routing_url="http://osrm.internal:5000", geocoding_url="")
    urls = []

    def fake_urlopen(req, timeout):
        urls.append(req.full_url)
        return _Response({"code": "Ok", "routes": [{"distance": 6000.0, "duration": 1500.0}]})

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    drive = drive_estimate(*OFFICE, *HOME)

    assert urls and all(url.startswith("http://osrm.internal:5000/route/v1/driving/") for url in urls)
    assert drive["drive_minutes_estimate"] == round(1500.0 / 60)
    assert drive["road_km_estimate"] == 6.0


def test_turning_the_services_off_keeps_coordinates_on_the_machine(location_config, monkeypatch):
    location_config(routing_url="", geocoding_url="")
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda *_args, **_kwargs: pytest.fail("coordinates were sent to a remote service"))
    answer = json.dumps({"latitude": OFFICE[0], "longitude": OFFICE[1], "device": "phone"})

    result = json.loads(device_location_tool(*HOME, callback=lambda: answer))

    assert "address" not in result
    assert result["drive"]["drive_minutes_estimate"] >= 1
