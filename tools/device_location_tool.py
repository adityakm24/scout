#!/usr/bin/env python3
"""Where the user is now: the location of the device they are chatting from.

Round-trips through the gateway's blocking-prompt bridge like ``read_window_below``:
``location.read`` -> the Scout app (the phone shell's GPS, or the computer's location services)
-> its answer. With a destination it also estimates the drive there, so "order it to arrive when
I'm home" can be timed from the user's real position.

Coordinates leave the machine. The device's position goes to the geocoder at
``location.geocoding_url`` (OpenStreetMap Nominatim by default) for a street address, and the
origin and destination of a drive go to the OSRM router at ``location.routing_url`` (the public
OSRM demo server by default). Setting either to "" in config.yaml keeps the coordinates local:
no address, and the drive falls back to a straight-line estimate.
"""

import json
import logging
import math
import re
import threading
import time
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional, Tuple

from tools.registry import registry, tool_error

logger = logging.getLogger(__name__)

# Fallback only (no router configured, or it failed): door-to-door city driving at a peak-hour
# average (Bengaluru, Mumbai, Delhi sit around 18-22 km/h), and road over straight-line distance.
CITY_DRIVE_KMH = 20.0
ROAD_DETOUR = 1.35

DEFAULT_GEOCODING_URL = "https://nominatim.openstreetmap.org"
DEFAULT_ROUTING_URL = "https://router.project-osrm.org"
# Nominatim's usage policy: an identifying User-Agent and at most one request per second. The agent
# string names the software only, never the user.
USER_AGENT = "ScoutAgent/1.0 (personal assistant location lookups)"
_NOMINATIM_MIN_INTERVAL_S = 1.0
_NOMINATIM_LOCK = threading.Lock()
_nominatim_last_request = 0.0

# Latest fix the device reported, per profile home. In memory only: it is the reference point for
# short plus codes, not a location history.
_LAST_DEVICE_FIX: Dict[str, Tuple[float, float]] = {}


def _location_setting(key: str, default: str) -> str:
    from scout_backend.config import load_config_readonly

    section = load_config_readonly().get("location") or {}
    return str(section.get(key, default) or "").strip()


def remember_device_fix(lat: float, lon: float) -> None:
    from scout_constants import scout_home_key

    _LAST_DEVICE_FIX[scout_home_key()] = (float(lat), float(lon))


def last_device_fix() -> Optional[Tuple[float, float]]:
    from scout_constants import scout_home_key

    return _LAST_DEVICE_FIX.get(scout_home_key())


def nominatim_get(endpoint: str, params: Dict[str, Any], timeout: float = 5) -> Any:
    """GET ``<geocoding_url>/<endpoint>`` and parse the JSON; None when geocoding is turned off.

    Requests are spaced at least a second apart process-wide (the limit is per client, not per
    profile), so a progressive address fallback cannot burst the public server.
    """
    global _nominatim_last_request
    base = _location_setting("geocoding_url", DEFAULT_GEOCODING_URL)
    if not base:
        return None
    url = f"{base.rstrip('/')}/{endpoint}?{urllib.parse.urlencode(params)}"
    with _NOMINATIM_LOCK:
        wait = _nominatim_last_request + _NOMINATIM_MIN_INTERVAL_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        finally:
            _nominatim_last_request = time.monotonic()


def reverse_geocode(lat: float, lon: float) -> Optional[str]:
    """Street/area address for a position; sends the coordinates to the configured geocoder."""
    try:
        data = nominatim_get("reverse", {"lat": lat, "lon": lon, "format": "json"}, timeout=4)
        if data and isinstance(data, dict):
            # Format friendly street + neighborhood/suburb + city
            addr = data.get("address") or {}
            parts = [
                addr.get("road") or addr.get("pedestrian") or addr.get("suburb"),
                addr.get("neighbourhood") or addr.get("residential"),
                addr.get("city") or addr.get("town") or addr.get("county"),
            ]
            clean = [p for p in parts if p]
            if clean:
                return ", ".join(clean)
            return data.get("display_name")
    except Exception as exc:
        logger.debug("Reverse geocoding failed for (%s, %s): %s", lat, lon, exc)
    return None


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    rlat1, rlat2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin(math.radians(lat2 - lat1) / 2) ** 2
         + math.cos(rlat1) * math.cos(rlat2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 6371.0 * 2 * math.asin(math.sqrt(a))


def osrm_drive_route(o_lat: float, o_lon: float, d_lat: float, d_lon: float) -> Optional[dict]:
    """Road distance and drive time from the OSRM router at ``location.routing_url``.

    Both endpoints' coordinates are sent to that server. The drive time is OSRM's own duration,
    which assumes free-flowing roads: peak-hour city traffic makes the real drive longer, and no
    padding is added because no fixed factor is right across cities and hours.
    """
    base = _location_setting("routing_url", DEFAULT_ROUTING_URL)
    if not base:
        return None
    try:
        url = (f"{base.rstrip('/')}/route/v1/driving/{o_lon},{o_lat};{d_lon},{d_lat}"
               "?overview=false&steps=false")
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if data.get("code") == "Ok" and data.get("routes"):
            r = data["routes"][0]
            return {
                "road_km_estimate": round(float(r["distance"]) / 1000.0, 1),
                "drive_minutes_estimate": max(1, round(float(r["duration"]) / 60.0)),
                "method": "OpenStreetMap road route (OSRM; free-flow speeds, no live traffic)",
            }
    except Exception as exc:
        logger.debug("OSRM route query failed: %s", exc)
    return None


def drive_estimate(lat: float, lon: float, to_lat: float, to_lon: float) -> dict:
    """Road distance and drive time: the configured OSRM router, else a local straight-line estimate."""
    straight = _haversine_km(lat, lon, to_lat, to_lon)
    osrm = osrm_drive_route(lat, lon, to_lat, to_lon)
    if osrm:
        return {
            "straight_line_km": round(straight, 1),
            **osrm,
        }

    road = straight * ROAD_DETOUR
    return {
        "straight_line_km": round(straight, 1),
        "road_km_estimate": round(road, 1),
        "drive_minutes_estimate": max(1, round(road / CITY_DRIVE_KMH * 60)),
        "method": (f"estimate: straight line x{ROAD_DETOUR} for roads at {CITY_DRIVE_KMH:g} km/h city "
                   "driving; no live traffic"),
    }


def device_location_tool(to_latitude: Optional[float] = None, to_longitude: Optional[float] = None,
                         to_place_name: Optional[str] = None,
                         callback: Optional[Callable] = None) -> str:
    if callback is None:
        return tool_error("device_location only works while the user chats from the Scout app (phone or desktop).")
    try:
        raw = callback()
    except Exception as exc:
        return tool_error(f"Could not read the device's location: {exc}")
    try:
        found = json.loads(raw) if isinstance(raw, str) and raw else raw
    except ValueError:
        found = None
    if not isinstance(found, dict) or found.get("error") or found.get("latitude") is None:
        reason = found.get("error") if isinstance(found, dict) else None
        return tool_error(
            f"The device did not share its location ({reason or 'no answer from the Scout app'}). "
            "Ask the user where they are, or to allow location access for Scout.")
    result = {
        "latitude": float(found["latitude"]),
        "longitude": float(found["longitude"]),
        "accuracy_m": found.get("accuracy"),
        "device": found.get("device") or "unknown",
    }
    remember_device_fix(result["latitude"], result["longitude"])
    address = reverse_geocode(result["latitude"], result["longitude"])
    if address:
        result["address"] = address
        result["street_name"] = address

    # Resolve destination from to_place_name if coordinates are not explicitly passed
    if (to_latitude is None or to_longitude is None) and to_place_name:
        from tools.commute_eta_sync_tool import PlusCodeNeedsReference, geocode_address, resolve_saved_location
        try:
            saved = resolve_saved_location(to_place_name)
            if saved:
                to_latitude = saved["latitude"]
                to_longitude = saved["longitude"]
                result["destination_name"] = saved.get("name") or to_place_name
            else:
                m = re.match(r"^(?:my\s+)?(?:work|office|workplace)\s+(?:at|in|near)\s+(.+)$", to_place_name.strip(), re.IGNORECASE)
                geocode_target = m.group(1).strip() if m else to_place_name.strip()
                if geocode_target.lower() in ("work", "office", "home", "house"):
                    result["error"] = f"No saved '{geocode_target.capitalize()}' location found. Please provide an address or landmark (or save it first by saying 'Save my {geocode_target} as <address>')."
                else:
                    g_lat, g_lon, g_addr = geocode_address(geocode_target)
                    if g_lat is not None and g_lon is not None:
                        to_latitude = g_lat
                        to_longitude = g_lon
                        result["destination_name"] = g_addr or geocode_target
                    else:
                        result["error"] = f"Could not find '{geocode_target}' on Maps. Please provide a nearby street or landmark."
        except PlusCodeNeedsReference as exc:
            result["error"] = str(exc)
        except Exception:
            pass

    if to_latitude is not None and to_longitude is not None:
        try:
            result["to"] = {"latitude": float(to_latitude), "longitude": float(to_longitude)}
            result["drive"] = drive_estimate(result["latitude"], result["longitude"],
                                             float(to_latitude), float(to_longitude))
        except (TypeError, ValueError):
            return tool_error("to_latitude and to_longitude must be numbers.")
    return json.dumps(result)


DEVICE_LOCATION_SCHEMA = {
    "name": "device_location",
    "description": (
        "Get the user's current location from the device they are chatting on, and optionally the drive to a destination. "
        "Returns {latitude, longitude, address, street_name, accuracy_m, device}. "
        "Use this (not web browsing or search) for route distance or driving time from where the user is. "
        "Pass to_place_name (the destination name or address requested by the user, e.g. 'Acme Tower', 'Home', or any street address/place) "
        "or to_latitude/to_longitude to also get "
        "{destination_name, drive: {straight_line_km, road_km_estimate, drive_minutes_estimate, method}}. "
        "The drive time is an OpenStreetMap road-route estimate without live traffic (method says which); peak-hour drives run longer. "
        "Privacy: the device's coordinates are sent to the configured geocoding and routing services "
        "(OpenStreetMap Nominatim and OSRM by default) to look up the address and the route. "
        "IMPORTANT: Always pass the EXACT destination requested by the user into to_place_name (e.g. if the user says 'work at Acme Tower', pass 'Acme Tower'). "
        "Do NOT substitute or assume a different location if the user gave a specific place name! "
        "In your final response, always refer to locations by their name/street, NEVER recite raw decimal coordinates to the user. "
        "State the road distance in kilometers and estimated drive time in minutes."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "to_place_name": {
                "type": "string",
                "description": "Name or address of destination place (e.g. 'Acme Tower', 'Home', or any street address/POI). Coordinates and the road-route drive time are resolved automatically."
            },
            "to_latitude": {"type": "number", "description": "Optional destination latitude coordinate."},
            "to_longitude": {"type": "number", "description": "Optional destination longitude coordinate."},
        },
    },
}


registry.register(
    name="device_location",
    toolset="desktop_ui",
    schema=DEVICE_LOCATION_SCHEMA,
    handler=lambda args, **kw: device_location_tool(
        to_latitude=args.get("to_latitude"),
        to_longitude=args.get("to_longitude"),
        to_place_name=args.get("to_place_name"),
        callback=kw.get("callback"),
    ),
    emoji="📍",
)
