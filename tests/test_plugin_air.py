"""Air quality info screen: parsing and errors."""

import importlib
import sys

import httpx
import pytest

sys.path.insert(0, ".")
air = importlib.import_module("plugins.air.plugin")

HOME = {"lat": 9.93, "lon": -84.08, "name": "San José"}


class _Http:
    def __init__(self, hourly, status=200):
        self.hourly, self.status = hourly, status

    async def get(self, url, params=None):
        self.params = params
        return httpx.Response(self.status, json={"utc_offset_seconds": -21600, "hourly": self.hourly},
                              request=httpx.Request("GET", url))


HOURLY = {"time": ["2026-12-25T00:00", "2026-12-25T01:00", "2026-12-25T02:00"],
          "us_aqi": [40, None, 60], "european_aqi": [20, 21, 30], "pm2_5": [8, 9, None], "pm10": [15, 16, 17]}


async def test_skips_hours_without_an_index_and_keeps_partial_ones():
    http = _Http(HOURLY)
    d = await air.fetch({"weather_location": HOME}, http)
    assert "european_aqi" in http.params["hourly"] and d["location"] == "San José"
    assert d["hours"] == [
        {"t": 1798178400, "us": 40, "eu": 20, "pm25": 8, "pm10": 15, "dust": None},
        {"t": 1798185600, "us": 60, "eu": 30, "pm25": None, "pm10": 17, "dust": None},
    ]


async def test_errors():
    with pytest.raises(air.PluginError, match="weather location"):
        await air.fetch({"weather_location": None}, _Http(HOURLY))
    with pytest.raises(air.PluginError, match="No air quality data"):
        await air.fetch({"weather_location": HOME}, _Http({}))
    with pytest.raises(httpx.HTTPStatusError):
        await air.fetch({"weather_location": HOME}, _Http({}, 500))


def test_off_until_ticked(api_module):
    host = sys.modules["plugin_host"]
    assert host.is_active(host.PLUGINS["air"]) is False


async def test_short_optional_series_do_not_break_valid_indices():
    d = await air.fetch({"weather_location": HOME}, _Http({**HOURLY, "pm10": [1], "dust": ["invalid"]}))
    assert d["hours"][0]["pm10"] == 1
    assert d["hours"][1]["pm10"] is None and d["hours"][0]["dust"] is None
