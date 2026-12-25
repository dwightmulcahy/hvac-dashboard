"""US stock prices from Twelve Data's 5-minute bars.

The free plan allows 8 credits a minute and 800 a day, one per symbol per
request. MAX_SYMBOLS every 5 minutes through a session is about 640, so each
symbol gets a single request that also covers the previous session, and
next_refresh() pauses while the market is closed.
"""

import asyncio
import datetime
import re
from zoneinfo import ZoneInfo

from plugins import PluginError

URL = "https://api.twelvedata.com/time_series"
DEFAULT_SYMBOLS = "SPY, QQQ, DIA"
MAX_SYMBOLS = 8
BAR_SECS = 300
# two full sessions of 78 bars, plus slack
BARS = 160
NEW_YORK = ZoneInfo("America/New_York")
# first bar is complete at 9:35; run past 16:00 to catch the closing bar
FIRST, LAST = datetime.time(9, 36), datetime.time(16, 6)


def next_refresh(now: datetime.datetime) -> float:
    """Seconds to the next fetch. Holidays just cost a few unneeded requests."""
    ny = now.astimezone(NEW_YORK)
    if ny.weekday() < 5 and FIRST <= ny.time() < LAST:
        return BAR_SECS
    day = ny.date() if ny.time() < FIRST else ny.date() + datetime.timedelta(days=1)
    while day.weekday() >= 5:
        day += datetime.timedelta(days=1)
    return (datetime.datetime.combine(day, FIRST, NEW_YORK).astimezone(datetime.UTC) - now).total_seconds()


def parse_symbols(text: str | None) -> list[str]:
    symbols = list(dict.fromkeys(re.split(r"[\s,;]+", (text or DEFAULT_SYMBOLS).strip(" ,;").upper())))
    if len(symbols) > MAX_SYMBOLS:
        raise PluginError(f"Too many symbols: the limit is {MAX_SYMBOLS}.")
    return symbols


def to_quote(symbol: str, values: list[dict]) -> dict:
    """Latest session's closes, and the change from the previous session's last bar."""
    bars = sorted(
        (datetime.datetime.fromisoformat(v["datetime"]).replace(tzinfo=datetime.UTC), float(v["close"]))
        for v in values)
    # a US session never crosses midnight UTC
    today = bars[-1][0].date()
    before = [close for t, close in bars if t.date() < today]
    return {
        "symbol": symbol,
        "price": bars[-1][1],
        "previous": before[-1] if before else None,
        "series": [[int(t.timestamp()) + BAR_SECS, close] for t, close in bars if t.date() == today],
    }


async def _quote(http, key: str, symbol: str) -> dict:
    r = await http.get(
        URL,
        params={"symbol": symbol, "interval": "5min", "outputsize": BARS, "timezone": "UTC"},
        headers={"Authorization": f"apikey {key}"},
    )
    try:
        body = r.json()
    except ValueError:
        body = {}
    # errors can arrive as a JSON body with their own code
    code = body.get("code") or r.status_code
    if code == 401:
        raise PluginError("Twelve Data rejected the API key.")
    if code == 429:
        raise PluginError("Twelve Data's free limit is used up for now.")
    if code in (400, 403, 404):
        return {"symbol": symbol, "error": "Not available"}
    r.raise_for_status()
    if not body.get("values"):
        return {"symbol": symbol, "error": "No data"}
    return to_quote(symbol, body["values"])


async def fetch(cfg: dict, http) -> dict:
    symbols = parse_symbols(cfg.get("symbols"))
    return {"quotes": await asyncio.gather(*(_quote(http, cfg["api_key"], s) for s in symbols))}
