"""UV index info screen: location choice, parsing, and the weather-location hook."""

import datetime
import importlib
import sys

import httpx
import pytest

sys.path.insert(0, ".")
uv = importlib.import_module("plugins.uv.plugin")

HOME = {"lat": 9.93, "lon": -84.08, "name": "San José"}
BEACH = {"lat": 10.3, "lon": -85.84, "name": "Tamarindo"}
DAY = datetime.date(2026, 12, 25)


@pytest.fixture
def host(api_module):
    return sys.modules["plugin_host"]


class _Http:
    def __init__(self, body, status=200):
        self.body, self.status = body, status

    async def get(self, url, params=None):
        self.params = params
        return httpx.Response(self.status, json=self.body, request=httpx.Request("GET", url))


BODY = {"utc_offset_seconds": -21600, "hourly": {
    "time": ["2026-12-25T00:00", "2026-12-25T01:00", "2026-12-25T02:00"], "uv_index": [0, None, 1.5]}}


@pytest.mark.parametrize("until,expected", [
    (None, (BEACH, True)),
    ("2026-12-25", (BEACH, True)),
    ("2026-12-24", (HOME, False)),
])
def test_override_lapses_after_its_last_day(until, expected):
    cfg = {"override": BEACH, "override_until": until, "weather_location": HOME}
    assert uv.pick_location(cfg, DAY) == expected


async def test_fetch_uses_weather_location():
    http = _Http(BODY)
    d = await uv.fetch({"weather_location": HOME}, http)
    assert http.params["latitude"] == 9.93
    assert d["location"] == "San José" and d["override"] is False
    assert d["series"] == [[1798178400, 0.0], [1798185600, 1.5]]


async def test_fetch_errors():
    with pytest.raises(uv.PluginError, match="weather location"):
        await uv.fetch({"weather_location": None}, _Http(BODY))
    with pytest.raises(uv.PluginError, match="No UV data"):
        await uv.fetch({"weather_location": HOME}, _Http({}))


def test_off_until_ticked(host):
    p = host.PLUGINS["uv"]
    assert host.is_active(p) is False
    host.update(p, True, {})
    assert host.is_active(p) is True
    assert host._enabled(host.PLUGINS["tides"]) is True  # has a required setting


def test_weather_location_reaches_fetch_and_change_refetches(host, api_module, client, auth_headers, monkeypatch):
    async def no_weather():
        pass

    monkeypatch.setattr(sys.modules["routers.settings"], "_fetch_weather", no_weather)
    p, tides = host.PLUGINS["uv"], host.PLUGINS["tides"]
    assert host._fetch_config(p)["weather_location"] is None
    p.data = tides.data = {"n": 1}
    body = {"weather_lat": 9.93, "weather_lon": -84.08, "weather_location_name": "San José"}
    assert client.put("/settings", json=body, headers=auth_headers).status_code == 200
    assert host._fetch_config(p)["weather_location"] == HOME
    assert p.data is None
    assert tides.data == {"n": 1} and "weather_location" not in host._fetch_config(tides)


def test_location_change_wakes_only_plugins_that_use_it(host):
    host.weather_location_changed()
    assert host.PLUGINS["uv"].wake.is_set() and not host.PLUGINS["tides"].wake.is_set()


def test_date_setting(host, client, auth_headers):
    def put(v):
        return client.put("/plugins/uv", json={"config": {"override_until": v}}, headers=auth_headers)

    assert put("2026-12-31").json()["config"]["override_until"] == "2026-12-31"
    assert put("").json()["config"]["override_until"] is None
    assert put("31/12/2026").status_code == 422
