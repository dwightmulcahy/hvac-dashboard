"""Stocks info screen: symbols, quotes, API errors, and market-hours refresh."""

import datetime
import importlib
import sys

import httpx
import pytest

sys.path.insert(0, ".")
stocks = importlib.import_module("plugins.stocks.plugin")

VALUES = [  # newest first, as the API returns them
    {"datetime": "2026-12-24 14:35:00", "close": "103.0"},
    {"datetime": "2026-12-24 14:30:00", "close": "102.0"},
    {"datetime": "2026-12-23 20:55:00", "close": "100.0"},
    {"datetime": "2026-12-23 20:50:00", "close": "99.0"},
]


class _Http:
    def __init__(self, replies=None):
        self.replies, self.calls = replies or {}, []

    async def get(self, url, params=None, headers=None):
        self.calls.append((params, headers))
        status, body = self.replies.get(params["symbol"], (200, {"status": "ok", "values": VALUES}))
        return httpx.Response(status, json=body, request=httpx.Request("GET", url))


def _err(code):
    return {"code": code, "message": "SECRET", "status": "error"}


async def test_default_symbols_key_in_header_only():
    http = _Http()
    d = await stocks.fetch({"api_key": "SECRET"}, http)
    assert [q["symbol"] for q in d["quotes"]] == ["SPY", "QQQ", "DIA"]
    for params, headers in http.calls:
        assert "SECRET" not in str(params) and headers["Authorization"] == "apikey SECRET"


async def test_quote_splits_sessions():
    q = (await stocks.fetch({"api_key": "k", "symbols": "AAPL"}, _Http()))["quotes"][0]
    assert q["price"] == 103.0 and q["previous"] == 100.0
    assert q["series"] == [[1798122900, 102.0], [1798123200, 103.0]]


def test_symbol_parsing():
    assert stocks.parse_symbols(" aapl,MSFT; aapl brk.b, ") == ["AAPL", "MSFT", "BRK.B"]
    assert stocks.parse_symbols(None) == ["SPY", "QQQ", "DIA"]
    with pytest.raises(stocks.PluginError, match="limit is 8"):
        stocks.parse_symbols("A B C D E F G H I")


@pytest.mark.parametrize("http_status", [200, 404])
async def test_one_bad_symbol_leaves_the_rest(http_status):
    http = _Http({"NOPE": (http_status, _err(404)), "NEW": (200, {"status": "ok", "values": []})})
    d = await stocks.fetch({"api_key": "k", "symbols": "SPY NOPE NEW"}, http)
    assert [q.get("error") for q in d["quotes"]] == [None, "Not available", "No data"]


@pytest.mark.parametrize("code,text", [(401, "rejected the API key"), (429, "free limit")])
async def test_account_errors_fail_the_fetch(code, text):
    with pytest.raises(stocks.PluginError, match=text) as e:
        await stocks.fetch({"api_key": "k"}, _Http({"QQQ": (200, _err(code))}))
    assert "SECRET" not in str(e.value)


async def test_server_error_propagates():
    with pytest.raises(httpx.HTTPStatusError):
        await stocks.fetch({"api_key": "k", "symbols": "SPY"}, _Http({"SPY": (500, {})}))


@pytest.mark.parametrize("ny,expected", [
    ("2026-12-23 12:00", 300),            # open
    ("2026-12-23 16:05", 300),            # catches the closing bar
    ("2026-12-23 16:30", 17.1 * 3600),    # overnight
    ("2026-12-23 08:36", 3600),           # before the open, same day
    ("2026-12-25 17:36", 64 * 3600),      # Friday evening → Monday
    ("2026-03-07 09:36", 47 * 3600),      # weekend the clocks go forward
])
def test_next_refresh(ny, expected):
    now = datetime.datetime.fromisoformat(ny).replace(tzinfo=stocks.NEW_YORK).astimezone(datetime.UTC)
    assert stocks.next_refresh(now) == pytest.approx(expected)


def test_full_session_fits_the_free_plan():
    now = datetime.datetime(2026, 12, 23, 9, 36, tzinfo=stocks.NEW_YORK).astimezone(datetime.UTC)
    fetches = 1
    while (delay := stocks.next_refresh(now)) == stocks.BAR_SECS:
        now += datetime.timedelta(seconds=delay)
        fetches += 1
    assert fetches * stocks.MAX_SYMBOLS <= 800


async def test_host_uses_next_refresh_and_overnight_is_not_stale(api_module, monkeypatch):
    host = sys.modules["plugin_host"]
    p = host.PLUGINS["stocks"]
    assert p.next_refresh is not None

    async def fetch(cfg, http):
        return {}

    p.fetch, p.next_refresh = fetch, lambda now: 60000
    host.update(p, True, {"api_key": "k"})
    await host.refresh(p)
    assert host.next_delay(p) == 60000
    p.fetched_at -= 50000
    assert host.status(p)["stale"] is False
    p.fetched_at -= 20000
    assert host.status(p)["stale"] is True
