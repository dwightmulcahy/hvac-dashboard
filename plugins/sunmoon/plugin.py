"""Sun and moon times for the weather location. Calculated; no network."""

import math
import time

from plugins import PluginError
from plugins.sunmoon import astro

HOUR = 3600
# upper limb on the horizon, with refraction
SUNRISE_ALT = -0.833
# golden hour: sun between 4° below and 6° above the horizon
GOLDEN_LOW, GOLDEN_HIGH = -4, 6


async def fetch(cfg: dict, http) -> dict:
    loc = cfg.get("weather_location")
    if not loc:
        raise PluginError("Set the weather location in the dashboard's General settings.")
    now = time.time()
    lat, lon = loc["lat"], loc["lon"]
    # wide enough to hold the kiosk's whole local day at any refresh in it
    start, end = now - 26 * HOUR, now + 50 * HOUR

    def sun(alt):
        return astro.crossings(lambda t: astro.sun_altitude(t, lat, lon) - alt, start, end)

    elongation = astro.elongation(now)
    return {
        "location": loc.get("name") or f"{lat}, {lon}",
        "south": lat < 0,
        "sun": sun(SUNRISE_ALT),
        "golden_low": sun(GOLDEN_LOW),
        "golden_high": sun(GOLDEN_HIGH),
        "moon": astro.crossings(lambda t: astro.moon_height(t, lat, lon), start, end),
        "sun_up": astro.sun_altitude(now, lat, lon) > SUNRISE_ALT,
        "elongation": round(elongation, 1),
        "illuminated": round((1 - math.cos(math.radians(elongation))) / 2, 3),
        "next_new": astro.next_phase(now, 0),
        "next_full": astro.next_phase(now, 180),
    }
