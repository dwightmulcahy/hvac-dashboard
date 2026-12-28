"""Air quality from Open-Meteo (CAMS model). About 45 km per cell outside
Europe: regional haze and dust, not smoke from down the road."""

import datetime
import math

from plugins import PluginError

URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
FIELDS = {"us": "us_aqi", "eu": "european_aqi", "pm25": "pm2_5", "pm10": "pm10", "dust": "dust"}


async def fetch(cfg: dict, http) -> dict:
    loc = cfg.get("weather_location")
    if not loc:
        raise PluginError("Set the weather location in the dashboard's General settings.")
    r = await http.get(URL, params={
        "latitude": loc["lat"],
        "longitude": loc["lon"],
        "hourly": ",".join(FIELDS.values()),
        "timezone": "auto",
        "forecast_days": 3,
    })
    r.raise_for_status()
    body = r.json()
    offset = int(body.get("utc_offset_seconds") or 0)
    hourly = body.get("hourly") or {}
    def value(name, i):
        values = hourly.get(name)
        v = values[i] if isinstance(values, list) and i < len(values) else None
        return v if isinstance(v, (int, float)) and math.isfinite(v) else None

    hours = []
    for i, t in enumerate(hourly.get("time") or []):
        row = {key: value(name, i) for key, name in FIELDS.items()}
        if row["us"] is None or row["eu"] is None:
            continue
        local = datetime.datetime.fromisoformat(t).replace(tzinfo=datetime.UTC)
        hours.append({"t": int(local.timestamp()) - offset, **row})
    if len(hours) < 2:
        raise PluginError("No air quality data for this location.")
    return {"location": loc.get("name") or f"{loc['lat']}, {loc['lon']}",
            "utc_offset_secs": offset, "hours": hours}
