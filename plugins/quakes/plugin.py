"""Recent earthquakes near the weather location, from the USGS event service.

This lists quakes after they've been located. It is not an early warning.
"""

import datetime
import math

from plugins import PluginError

URL = "https://earthquake.usgs.gov/fdsnws/event/1/query"
LIMIT = 200


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    a, b = math.radians(lat1), math.radians(lat2)
    h = (math.sin((b - a) / 2) ** 2
         + math.cos(a) * math.cos(b) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * 6371 * math.asin(min(1, math.sqrt(h)))


def _setting(cfg: dict, key: str, default: float, low: float, high: float, label: str) -> float:
    value = cfg.get(key)
    if value is None:
        return default
    if not low <= value <= high:
        raise PluginError(f"{label} must be between {low} and {high}.")
    return value


async def fetch(cfg: dict, http) -> dict:
    loc = cfg.get("weather_location")
    if not loc:
        raise PluginError("Set the weather location in the dashboard's General settings.")
    magnitude = _setting(cfg, "min_magnitude", 3, 0, 9, "Smallest magnitude")
    radius = _setting(cfg, "radius_km", 300, 1, 20000, "Distance")
    days = _setting(cfg, "days", 7, 1, 30, "Days")
    start = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=days)
    r = await http.get(URL, params={
        "format": "geojson",
        "eventtype": "earthquake",
        "latitude": loc["lat"],
        "longitude": loc["lon"],
        "maxradiuskm": radius,
        "minmagnitude": magnitude,
        "starttime": start.strftime("%Y-%m-%dT%H:%M:%S"),
        "orderby": "time",
        "limit": LIMIT,
    })
    r.raise_for_status()
    # 204 = nothing matched
    features = [] if r.status_code == 204 else r.json()["features"]
    quakes = []
    for f in features:
        lon, lat, depth = f["geometry"]["coordinates"]
        p = f["properties"]
        if p.get("mag") is None:
            continue
        quakes.append({
            "t": p["time"] // 1000,
            "mag": p["mag"],
            "place": p.get("place") or "Unnamed location",
            "km": round(distance_km(loc["lat"], loc["lon"], lat, lon)),
            "depth_km": None if depth is None else round(depth),
        })
    return {"quakes": quakes, "capped": len(features) >= LIMIT,
            "min_magnitude": magnitude, "radius_km": radius, "days": days,
            "location": loc.get("name") or f"{loc['lat']}, {loc['lon']}"}
