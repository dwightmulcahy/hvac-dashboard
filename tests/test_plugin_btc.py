"""Bitcoin info screen: candle handling and the local-currency rate."""

import importlib
import sys

import httpx
import pytest

sys.path.insert(0, ".")
btc = importlib.import_module("plugins.btc.plugin")

NOW = 1_798_200_100


class _Http:
    """Newest-first candles like Coinbase's, ending in one that is still open."""

    def __init__(self, rates_status=200, candles=True):
        self.rates_status, self.candles = rates_status, candles

    async def get(self, url, params=None):
        req = httpx.Request("GET", url)
        if "exchange-rates" in url:
            body = {"data": {"currency": "USD", "rates": {"CRC": "500.5", "EUR": "0.9"}}}
            return httpx.Response(self.rates_status, json=body, request=req)
        size = params["granularity"]
        start = NOW // size * size
        rows = [[start - i * size, 1, 9, 5, 1000 - i, 0.1] for i in range(300)] if self.candles else []
        return httpx.Response(200, json=rows, request=req)


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    monkeypatch.setattr(btc.time, "time", lambda: NOW)


async def test_ranges_cover_their_span_oldest_first():
    d = await btc.fetch({}, _Http())
    assert d["price"] == 1000 and list(d["ranges"]) == ["24h", "7d", "30d"]
    for name, (span, size) in btc.RANGES.items():
        pts = d["ranges"][name]
        assert pts == sorted(pts) and pts[-1] == [NOW, 1000.0]
        assert NOW - span <= pts[0][0] < NOW - span + size


async def test_local_currency_default_and_choice():
    assert (await btc.fetch({}, _Http()))["local"] == {"currency": "CRC", "rate": 500.5}
    assert (await btc.fetch({"local_currency": "eur"}, _Http()))["local"] == {"currency": "EUR", "rate": 0.9}
    with pytest.raises(btc.PluginError, match="'XYZ'"):
        await btc.fetch({"local_currency": "XYZ"}, _Http())


async def test_usd_survives_a_failed_rate():
    d = await btc.fetch({}, _Http(rates_status=503))
    assert d["price"] == 1000 and d["local"]["rate"] is None


async def test_no_candles():
    with pytest.raises(btc.PluginError, match="no price history"):
        await btc.fetch({}, _Http(candles=False))


def test_off_until_ticked(api_module):
    host = sys.modules["plugin_host"]
    p = host.PLUGINS["btc"]
    assert host.is_active(p) is False
    host.update(p, True, {})
    assert host.is_active(p) is True
    assert host._enabled(host.PLUGINS["tides"]) is True  # has a required setting
