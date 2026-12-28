"""Surf info screen: location fallback, merging waves with wind, and gaps."""

import importlib
import sys

import httpx
import pytest

sys.path.insert(0, ".")
surf = importlib.import_module("plugins.surf.plugin")

BEACH = {"lat": 10.3, "lon": -85.84, "name": "Tamarindo"}
TIMES = ["2026-12-25T00:00", "2026-12-25T01:00", "2026-12-25T02:00"]


class _Http:
    def __init__(self, waves=(1.0, None, 1.2), wind_status=200, marine_status=200):
        self.waves, self.wind_status, self.marine_status = waves, wind_status, marine_status
        self.params = {}

    async def get(self, url, params=None):
        self.params[url] = params
        marine = url == surf.MARINE_URL
        names = params["hourly"].split(",")
        hourly = {"time": TIMES, **{n: [5, 6, 7] for n in names}}
        if marine:
            hourly["wave_height"] = list(self.waves)
            del hourly["swell_wave_height"]  # a model without this field
        return httpx.Response(self.marine_status if marine else self.wind_status,
                              json={"utc_offset_seconds": -21600, "hourly": hourly},
                              request=httpx.Request("GET", url))


async def test_merges_wind_and_skips_gaps():
    http = _Http()
    d = await surf.fetch({"location": BEACH}, http)
    assert http.params[surf.MARINE_URL]["cell_selection"] == "sea"
    assert [h["t"] for h in d["hours"]] == [1798178400, 1798185600]
    assert d["hours"][1]["wave"] == 1.2 and d["hours"][1]["wind_kmh"] == 7
    assert d["hours"][0]["swell"] is None


async def test_waves_survive_without_wind():
    d = await surf.fetch({"location": BEACH}, _Http(wind_status=500))
    assert len(d["hours"]) == 2 and d["hours"][0]["wind_kmh"] is None


async def test_errors():
    with pytest.raises(surf.PluginError, match="or for Tides"):
        await surf.fetch({"location": None, "fallback_location": None}, _Http())
    with pytest.raises(surf.PluginError, match="on the coast"):
        await surf.fetch({"location": BEACH}, _Http(waves=(None, None, None)))
    with pytest.raises(httpx.HTTPStatusError):
        await surf.fetch({"location": BEACH}, _Http(marine_status=500))


async def test_own_location_beats_the_tides_one():
    d = await surf.fetch({"location": BEACH, "fallback_location": {"lat": 1, "lon": 2}}, _Http())
    assert d["location"] == "Tamarindo"


def test_follows_tides_location(api_module):
    host = sys.modules["plugin_host"]
    p, tides = host.PLUGINS["surf"], host.PLUGINS["tides"]
    assert host.is_active(p) is False  # off until ticked
    p.data = {"n": 1}
    p.wake.clear()
    host.update(tides, None, {"location": BEACH})
    assert host._fetch_config(p)["fallback_location"]["name"] == "Tamarindo"
    assert p.data is None and p.wake.is_set()
    p.data = {"n": 1}
    host.update(tides, False, {})  # same location: nothing to refetch
    assert p.data == {"n": 1}
    assert "fallback_location" not in host._fetch_config(tides)


async def test_partial_wind_arrays_and_different_timezones():
    class Partial(_Http):
        async def get(self, url, params=None):
            response = await super().get(url, params=params)
            if url == surf.WIND_URL:
                body = {"utc_offset_seconds": 0, "hourly": {
                    "time": ["2026-12-25T06:00", "2026-12-25T07:00", "2026-12-25T08:00"],
                    "wind_speed_10m": [9], "wind_direction_10m": [20, None, 40]}}
                return httpx.Response(200, json=body, request=response.request)
            return response

    d = await surf.fetch({"location": BEACH}, Partial())
    assert d["hours"][0]["wind_kmh"] == 9
    assert d["hours"][1]["wind_kmh"] is None and d["hours"][1]["wind_from"] == 40


async def test_bad_wind_json_preserves_waves():
    class Bad(_Http):
        async def get(self, url, params=None):
            response = await super().get(url, params=params)
            if url == surf.WIND_URL:
                return httpx.Response(200, json={"hourly": {"time": ["bad timestamp"]}}, request=response.request)
            return response

    d = await surf.fetch({"location": BEACH}, Bad())
    assert len(d["hours"]) == 2 and d["hours"][0]["wind_kmh"] is None
