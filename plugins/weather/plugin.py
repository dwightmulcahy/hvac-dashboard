"""The forecast worker.py already fetches for the kiosk footer. No requests of its own."""

import datetime

from plugins import PluginError


async def fetch(cfg: dict, http) -> dict:
    w = cfg.get("weather")
    if not w or w.get("temp_c") is None:
        raise PluginError("Waiting for the first forecast.")
    fetched = datetime.datetime.fromisoformat(w["fetched_at"])
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=datetime.UTC)
    return {**w, "location": cfg["weather_location"]["name"], "fetched_at": fetched.timestamp()}
