"""Weather info screen: passes on the worker's forecast, on by default, always available."""

import datetime
import importlib
import sys
import time

import pytest

sys.path.insert(0, ".")
weather = importlib.import_module("plugins.weather.plugin")

HOME = {"weather_lat": 9.93, "weather_lon": -84.08, "weather_location_name": "San José"}


@pytest.fixture
def host(api_module):
    return sys.modules["plugin_host"]


def _reading(age_secs, temp=27.0):
    at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(seconds=age_secs)
    return {"temp_c": temp, "lat": 9.93, "lon": -84.08, "fetched_at": at.isoformat(), "hourly": [], "daily": []}


def test_on_once_a_location_is_set_and_runs_when_unticked(host, api_module):
    p = host.PLUGINS["weather"]
    assert host.is_active(p) is False and host.describe(p)["enabled"] is True
    api_module._state["settings"].update(HOME)
    assert host.is_active(p) is True
    host.update(p, False, {})
    d = host.describe(p)
    assert host.is_active(p) is True and d["enabled"] is False and d["always_on"] is True


async def test_reports_the_forecast_age_not_its_own(host, api_module):
    p = host.PLUGINS["weather"]
    api_module._state["settings"].update(HOME)
    api_module._state["weather"] = _reading(3600)
    await host.refresh(p)
    assert p.data["location"] == "San José" and "fetched_at" not in p.data
    assert time.time() - p.fetched_at == pytest.approx(3600, abs=5)
    assert host.status(p)["stale"] is False
    assert "fetched_at" in api_module._state["weather"]  # the worker's copy is untouched
    api_module._state["weather"] = _reading(7300)
    await host.refresh(p)
    assert host.status(p)["stale"] is True


async def test_no_forecast_yet():
    for w in (None, {"temp_c": None}):
        with pytest.raises(weather.PluginError, match="first forecast"):
            await weather.fetch({"weather": w, "weather_location": {"name": ""}}, None)


async def test_naive_timestamp_is_utc():
    d = await weather.fetch({"weather": {"temp_c": 1, "lat": 9.93, "lon": -84.08, "fetched_at": "2026-12-25T06:00:00"},
                             "weather_location": {"name": "x", "lat": 9.93, "lon": -84.08}}, None)
    assert d["fetched_at"] == 1798178400


def test_new_location_shows_its_own_forecast(host, api_module, client, auth_headers, monkeypatch):
    seen = []

    async def fetch_weather():
        api_module._state["weather"] = _reading(0, 11.0)

    monkeypatch.setattr(sys.modules["routers.settings"], "_fetch_weather", fetch_weather)
    monkeypatch.setattr(host, "weather_location_changed",
                        lambda: seen.append((api_module._state["weather"] or {}).get("temp_c")))
    api_module._state["weather"] = _reading(0, 30.0)
    client.put("/settings", json=HOME, headers=auth_headers)
    assert seen == [None, 11.0]


async def test_previous_location_forecast_is_rejected():
    with pytest.raises(weather.PluginError, match="first forecast"):
        await weather.fetch({"weather": _reading(0), "weather_location": {"lat": 10, "lon": -85, "name": "Other"}}, None)
