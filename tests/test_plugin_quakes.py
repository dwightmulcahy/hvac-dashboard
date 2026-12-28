"""Earthquakes info screen: the USGS query, parsing, and settings limits."""

import importlib
import sys

import httpx
import pytest

sys.path.insert(0, ".")
quakes = importlib.import_module("plugins.quakes.plugin")

HOME = {"lat": 9.93, "lon": -84.08, "name": "San José"}


def _feature(mag, lat, lon, depth=10.4, place="Somewhere"):
    return {"type": "Feature", "properties": {"mag": mag, "place": place, "time": 1798200000123},
            "geometry": {"type": "Point", "coordinates": [lon, lat, depth]}}


class _Http:
    def __init__(self, features=(), status=200):
        self.features, self.status = features, status

    async def get(self, url, params=None):
        self.params = params
        req = httpx.Request("GET", url)
        if self.status == 204:
            return httpx.Response(204, request=req)
        return httpx.Response(self.status, json={"features": list(self.features)}, request=req)


async def test_defaults_and_parsing():
    http = _Http([_feature(4.5, 9.93, -83.08), _feature(None, 9, -84), _feature(3.1, 9.93, -84.08, None, None)])
    d = await quakes.fetch({"weather_location": HOME}, http)
    assert (http.params["minmagnitude"], http.params["maxradiuskm"]) == (3, 300)
    assert d["days"] == 7 and len(d["quakes"]) == 2  # no magnitude yet = skipped
    assert d["quakes"][0] == {"t": 1798200000, "mag": 4.5, "place": "Somewhere", "km": 110, "depth_km": 10}
    assert d["quakes"][1] == {"t": 1798200000, "mag": 3.1, "place": "Unnamed location", "km": 0, "depth_km": None}


async def test_settings_reach_the_query():
    http = _Http()
    await quakes.fetch({"weather_location": HOME, "min_magnitude": 0.0, "radius_km": 50.0, "days": 30.0}, http)
    assert (http.params["minmagnitude"], http.params["maxradiuskm"]) == (0, 50)


async def test_no_matches_is_204():
    assert (await quakes.fetch({"weather_location": HOME}, _Http(status=204)))["quakes"] == []


@pytest.mark.parametrize("cfg,text", [
    ({"weather_location": None}, "weather location"),
    ({"weather_location": HOME, "days": 31}, "Days must be between 1 and 30"),
    ({"weather_location": HOME, "radius_km": 0}, "Distance"),
])
async def test_bad_settings(cfg, text):
    with pytest.raises(quakes.PluginError, match=text):
        await quakes.fetch(cfg, _Http())


async def test_server_error_propagates():
    with pytest.raises(httpx.HTTPStatusError):
        await quakes.fetch({"weather_location": HOME}, _Http(status=503))


def test_distance_across_the_date_line():
    assert quakes.distance_km(0, 179.5, 0, -179.5) == pytest.approx(111.2, abs=0.1)


async def test_query_limit_is_reported_even_if_some_features_are_skipped():
    d = await quakes.fetch({"weather_location": HOME}, _Http([_feature(None, 9, -84)] * quakes.LIMIT))
    assert d["capped"] is True and not d["quakes"]
    assert (await quakes.fetch({"weather_location": HOME}, _Http()))["capped"] is False
