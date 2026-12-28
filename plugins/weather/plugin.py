"""The forecast worker.py already fetches for the kiosk footer. No requests of its own."""

import datetime

from plugins import PluginError


async def fetch(cfg: dict, http) -> dict:
    w = cfg.get("weather")
    loc = cfg.get("weather_location")
    if not w or not loc or w.get("temp_c") is None or (w.get("lat"), w.get("lon")) != (loc.get("lat"), loc.get("lon")):
        raise PluginError("Waiting for the first forecast.")
    fetched = datetime.datetime.fromisoformat(w["fetched_at"])
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=datetime.UTC)
    return {**w, "location": loc["name"], "fetched_at": fetched.timestamp()}
