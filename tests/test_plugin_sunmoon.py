"""Sun and moon info screen. Reference times are from PyEphem 4.2.1 (upper limb,
34' refraction), San José, from 2026-12-27 06:00 UTC."""

import importlib
import json
import sys

import pytest

sys.path.insert(0, ".")
sunmoon = importlib.import_module("plugins.sunmoon.plugin")
astro = sunmoon.astro

LAT, LON = 9.93, -84.08
T0 = 1798351200
SUN = (1798372257, 1798413840)   # rise, set
MOON = (1798428137, 1798384309)
NEW, FULL = 1799353459, 1800620238


def _first(events, rising):
    return next(t for t, up in events if up is rising)


def test_sun_times():
    c = astro.crossings(lambda t: astro.sun_altitude(t, LAT, LON) - sunmoon.SUNRISE_ALT, T0, T0 + 86400)
    assert _first(c, True) == pytest.approx(SUN[0], abs=30)
    assert _first(c, False) == pytest.approx(SUN[1], abs=30)


def test_moon_times():
    c = astro.crossings(lambda t: astro.moon_height(t, LAT, LON), T0, T0 + 90000)
    assert _first(c, True) == pytest.approx(MOON[0], abs=30)
    assert _first(c, False) == pytest.approx(MOON[1], abs=30)


def test_phases():
    assert astro.next_phase(T0, 0) == pytest.approx(NEW, abs=300)
    assert astro.next_phase(T0, 180) == pytest.approx(FULL, abs=300)
    # just after one full moon, the next is a month away
    assert astro.next_phase(FULL + 3600, 180) - FULL == pytest.approx(29.5 * 86400, abs=86400)


def test_polar_night_has_no_sunrise():
    assert astro.crossings(lambda t: astro.sun_altitude(t, 78, 15) + 0.833, T0, T0 + 86400) == []


async def test_fetch(monkeypatch):
    monkeypatch.setattr(sunmoon.time, "time", lambda: T0)
    d = await sunmoon.fetch({"weather_location": {"lat": LAT, "lon": LON, "name": "San José"}}, None)
    assert d["illuminated"] == pytest.approx(0.8556, abs=0.005) and 180 < d["elongation"] < 270
    assert d["sun_up"] is False and d["south"] is False
    assert len(d["sun"]) >= 5  # covers the days either side
    json.dumps(d)
    with pytest.raises(sunmoon.PluginError, match="weather location"):
        await sunmoon.fetch({"weather_location": None}, None)


def test_crossings_does_not_include_events_beyond_requested_end():
    assert astro.crossings(lambda t: t - 11, 0, 10, 6) == []
    assert astro.crossings(lambda t: t - 9, 0, 10, 6) == [[9, True]]
