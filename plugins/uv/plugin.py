"""Hourly UV index from Open-Meteo's forecast API."""

import datetime

from plugins import PluginError

URL = "https://api.open-meteo.com/v1/forecast"


def pick_location(cfg: dict, today: datetime.date) -> tuple[dict | None, bool]:
    """(location, is_override). The override lapses after its last day."""
    override, until = cfg.get("override"), cfg.get("override_until")
    if override and (not until or today <= datetime.date.fromisoformat(until)):
        return override, True
    return cfg.get("weather_location"), False


async def fetch(cfg: dict, http) -> dict:
    loc, overridden = pick_location(cfg, datetime.date.today())
    if not loc:
        raise PluginError("Set the weather location in the dashboard's General settings.")
    r = await http.get(URL, params={
        "latitude": loc["lat"],
        "longitude": loc["lon"],
        "hourly": "uv_index",
        "timezone": "auto",
        # tomorrow too, so the screen still works if fetches fail over midnight
        "forecast_days": 2,
    })
    r.raise_for_status()
    body = r.json()
    offset = int(body.get("utc_offset_seconds") or 0)
    hourly = body.get("hourly") or {}
    series = []
    for t, uv in zip(hourly.get("time") or [], hourly.get("uv_index") or [], strict=False):
        if uv is not None:
            local = datetime.datetime.fromisoformat(t).replace(tzinfo=datetime.UTC)
            series.append([int(local.timestamp()) - offset, float(uv)])
    if len(series) < 2:
        raise PluginError("No UV data for this location.")
    return {
        "location": loc.get("name") or f"{loc['lat']}, {loc['lon']}",
        "override": overridden,
        "utc_offset_secs": offset,
        "series": series,
    }
