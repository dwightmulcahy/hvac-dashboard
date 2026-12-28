"""Exchange rates info screen: currency list, parsing, and errors."""

import importlib
import sys

import httpx
import pytest

sys.path.insert(0, ".")
fx = importlib.import_module("plugins.fx.plugin")


class _Http:
    def __init__(self, status=200, rows=None):
        self.status, self.rows, self.bases = status, rows, []

    async def get(self, url, params=None):
        base = params["base"]
        self.bases.append(base)
        rows = self.rows if self.rows is not None else [
            {"date": "2026-12-24", "base": base, "quote": "CRC", "rate": 501.5},
            {"date": "2026-12-23", "base": base, "quote": "CRC", "rate": 500},
            {"date": "2026-12-24", "base": base, "quote": base, "rate": 1},
        ]
        return httpx.Response(self.status, json=rows, request=httpx.Request("GET", url))


async def test_defaults_sorted_and_only_crc():
    http = _Http()
    d = await fx.fetch({}, http)
    assert sorted(http.bases) == ["EUR", "USD"]
    assert [r["currency"] for r in d["rates"]] == ["USD", "EUR"]
    assert d["rates"][0]["points"] == [["2026-12-23", 500.0], ["2026-12-24", 501.5]]


def test_currency_list():
    assert fx.parse_currencies(" gbp; usd,GBP ") == ["GBP", "USD"]
    for bad, text in (("US", "'US'"), ("CRC", "'CRC'"), ("USD EUR GBP CAD MXN", "limit is 4")):
        with pytest.raises(fx.PluginError, match=text):
            fx.parse_currencies(bad)


async def test_errors():
    for http in (_Http(status=422, rows={"message": "invalid"}), _Http(rows=[])):
        with pytest.raises(fx.PluginError, match="No exchange rates for 'XYZ'"):
            await fx.fetch({"currencies": "XYZ"}, http)
    with pytest.raises(httpx.HTTPStatusError):
        await fx.fetch({}, _Http(status=500))


def test_off_until_ticked(api_module):
    host = sys.modules["plugin_host"]
    assert host.is_active(host.PLUGINS["fx"]) is False


async def test_only_distinct_valid_dates_and_matching_positive_rates():
    def row(day, rate, base="USD"):
        return {"date": day, "rate": rate, "base": base, "quote": "CRC"}

    rows = [row("2026-12-24", 501), row("2026-12-24", 501), row("2026-12-23", 500),
            row("2026-12-20", 10), row("2026-12-20", 20), row("2026-12-21", 0),
            row("2026-12-22", "NaN"), row("bad", 100), row("2026-12-25", 100, "EUR")]
    d = await fx.fetch({"currencies": "USD"}, _Http(rows=rows))
    assert d["rates"][0]["points"] == [["2026-12-23", 500], ["2026-12-24", 501]]
    with pytest.raises(fx.PluginError, match="No exchange rates"):
        await fx.fetch({"currencies": "USD"}, _Http(rows=rows[:2]))
