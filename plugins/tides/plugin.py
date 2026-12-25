"""Tide levels from Open-Meteo Marine's hourly sea_level_height_msl.

Heights are metres relative to mean sea level (not chart datum) from an ~8 km
model grid: good enough for a wall display, not for navigation.
"""

import datetime

from plugins import PluginError

URL = "https://marine-api.open-meteo.com/v1/marine"


def _to_epoch(local_iso: str, utc_offset: int) -> int:
    t = datetime.datetime.fromisoformat(local_iso).replace(tzinfo=datetime.UTC)
    return int(t.timestamp()) - utc_offset


def find_extremes(series: list[list[float]]) -> list[dict]:
    """High/low turning points. A parabola through each turning sample and its
    neighbours recovers the time between the hourly samples."""
    out = []
    for (t0, a), (t1, b), (t2, c) in zip(series, series[1:], series[2:], strict=False):
        # a gap in the data would put the vertex in the wrong place
        if t1 - t0 != t2 - t1:
            continue
        high = a < b >= c
        low = a > b <= c
        if not (high or low):
            continue
        offset = (a - c) / (2 * (a - 2 * b + c))
        out.append({
            "t": round(t1 + offset * (t1 - t0)),
            "h": round(b - (a - c) * offset / 4, 2),
            "type": "high" if high else "low",
        })
    return out


async def fetch(cfg: dict, http) -> dict:
    loc = cfg["location"]
    r = await http.get(URL, params={
        "latitude": loc["lat"],
        "longitude": loc["lon"],
        "hourly": "sea_level_height_msl",
        "timezone": "auto",
        "past_days": 1,
        "forecast_days": 4,
        "cell_selection": "sea",
    })
    r.raise_for_status()
    body = r.json()
    offset = int(body.get("utc_offset_seconds") or 0)
    hourly = body.get("hourly") or {}
    series = [
        [_to_epoch(t, offset), float(h)]
        for t, h in zip(hourly.get("time") or [], hourly.get("sea_level_height_msl") or [], strict=False)
        if h is not None
    ]
    if len(series) < 3:
        raise PluginError("No tide data here. Pick a point on the coast.")
    return {
        "location": loc.get("name") or f"{loc['lat']}, {loc['lon']}",
        "utc_offset_secs": offset,
        "series": series,
        "extremes": find_extremes(series),
    }
