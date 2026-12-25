"""BTC-USD candles from Coinbase Exchange, plus a USD→local rate from Coinbase.

Everything is stored in USD; the view multiplies by today's rate, so the shape
of a local-currency chart is the USD chart's.
"""

import asyncio
import time

import httpx

from plugins import PluginError

CANDLES_URL = "https://api.exchange.coinbase.com/products/BTC-USD/candles"
RATES_URL = "https://api.coinbase.com/v2/exchange-rates"
DEFAULT_LOCAL = "CRC"
DAY = 86400
# range → (span, candle size); each fits in one 300-candle response
RANGES = {"24h": (DAY, 900), "7d": (7 * DAY, 3600), "30d": (30 * DAY, 21600)}


def to_points(candles: list, span: int, size: int, now: float) -> list[list[float]]:
    """[time, close] oldest first. A close belongs to the end of its candle; the
    newest candle is still open, so its close is the current price."""
    points = [[min(int(c[0]) + size, int(now)), float(c[4])] for c in candles]
    return sorted(p for p in points if p[0] >= now - span)


async def _candles(http, name: str, now: float) -> list[list[float]]:
    span, size = RANGES[name]
    r = await http.get(CANDLES_URL, params={"granularity": size})
    r.raise_for_status()
    points = to_points(r.json(), span, size, now)
    if len(points) < 2:
        raise PluginError("Coinbase returned no price history.")
    return points


async def _local_rate(http, currency: str) -> float | None:
    """None when the rate can't be fetched: USD still works without it."""
    try:
        r = await http.get(RATES_URL, params={"currency": "USD"})
        r.raise_for_status()
    except httpx.HTTPError:
        return None
    rate = r.json()["data"]["rates"].get(currency)
    if rate is None:
        raise PluginError(f"Coinbase has no exchange rate for '{currency}'.")
    return float(rate)


async def fetch(cfg: dict, http) -> dict:
    now = time.time()
    local = (cfg.get("local_currency") or DEFAULT_LOCAL).upper()
    rate, *series = await asyncio.gather(
        _local_rate(http, local), *(_candles(http, name, now) for name in RANGES))
    ranges = dict(zip(RANGES, series, strict=True))
    return {"price": ranges["24h"][-1][1], "ranges": ranges, "local": {"currency": local, "rate": rate}}
