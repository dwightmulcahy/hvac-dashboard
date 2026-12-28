"""Waves, swell and sea temperature from Open-Meteo Marine, wind from its
forecast API. A coarse model: conditions offshore, not at a given break."""

import asyncio
import datetime
import math

import httpx

from plugins import PluginError

MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
WIND_URL = "https://api.open-meteo.com/v1/forecast"
MARINE = {
    "wave": "wave_height",
    "period": "wave_period",
    "swell": "swell_wave_height",
    "swell_period": "swell_wave_period",
    "swell_from": "swell_wave_direction",
    "water_c": "sea_surface_temperature",
}
WIND = {"wind_kmh": "wind_speed_10m", "wind_from": "wind_direction_10m"}


async def _hourly(http, url: str, loc: dict, fields: dict, **extra) -> tuple[int, dict[int, dict]]:
    """(UTC offset, {UTC epoch: {our key: value}})."""
    r = await http.get(url, params={
        "latitude": loc["lat"],
        "longitude": loc["lon"],
        "hourly": ",".join(fields.values()),
        "timezone": "auto",
        # one more than shown, so the chart stays full if fetches fail for a while
        "forecast_days": 4,
        **extra,
    })
    r.raise_for_status()
    body = r.json()
    hourly = body.get("hourly") or {}
    offset = int(body.get("utc_offset_seconds") or 0)
    def value(name, i):
        values = hourly.get(name)
        v = values[i] if isinstance(values, list) and i < len(values) else None
        return v if isinstance(v, (int, float)) and math.isfinite(v) else None

    return offset, {
        int(datetime.datetime.fromisoformat(t).replace(tzinfo=datetime.UTC).timestamp()) - offset:
            {key: value(name, i) for key, name in fields.items()}
        for i, t in enumerate(hourly.get("time") or [])}


async def _wind(http, loc: dict) -> dict[int, dict]:
    """Empty when it can't be fetched: the waves are still worth showing."""
    try:
        return (await _hourly(http, WIND_URL, loc, WIND))[1]
    except (httpx.HTTPError, ValueError, TypeError, AttributeError, OverflowError):
        return {}


async def fetch(cfg: dict, http) -> dict:
    loc = cfg.get("location") or cfg.get("fallback_location")
    if not loc:
        raise PluginError("Set a coastal location for this screen or for Tides.")
    (offset, sea), wind = await asyncio.gather(
        _hourly(http, MARINE_URL, loc, MARINE, cell_selection="sea"), _wind(http, loc))
    hours = []
    for t, row in sea.items():
        if row["wave"] is None:
            continue
        hours.append({"t": t, **row,
                      **wind.get(t, dict.fromkeys(WIND))})
    if len(hours) < 2:
        raise PluginError("No wave data here. Pick a point on the coast.")
    return {"location": loc.get("name") or f"{loc['lat']}, {loc['lon']}",
            "utc_offset_secs": offset, "hours": hours}
