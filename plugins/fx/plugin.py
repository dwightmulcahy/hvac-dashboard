"""Daily reference rates against the colón, from Frankfurter."""

import asyncio
import datetime
import math
import re

from plugins import PluginError

URL = "https://api.frankfurter.dev/v2/rates"
QUOTE = "CRC"
DEFAULT = "USD, EUR"
MAX_CURRENCIES = 4
DAYS = 365


def parse_currencies(text: str | None) -> list[str]:
    codes = list(dict.fromkeys(re.split(r"[\s,;]+", (text or DEFAULT).strip(" ,;").upper())))
    for code in codes:
        if not re.fullmatch(r"[A-Z]{3}", code) or code == QUOTE:
            raise PluginError(f"'{code[:12]}' can't be used. Enter codes such as USD or EUR.")
    if len(codes) > MAX_CURRENCIES:
        raise PluginError(f"Too many currencies: the limit is {MAX_CURRENCIES}.")
    return codes


async def _series(http, base: str, start: datetime.date) -> dict:
    # one request per currency: inverting CRC-based rates would lose digits
    r = await http.get(URL, params={"base": base, "quotes": QUOTE, "from": start.isoformat()})
    if r.status_code in (404, 422):
        raise PluginError(f"No exchange rates for '{base}'.")
    r.raise_for_status()
    points_by_day, conflicts = {}, set()
    body = r.json()
    for row in body if isinstance(body, list) else []:
        if not isinstance(row, dict) or row.get("base") != base or row.get("quote") != QUOTE:
            continue
        try:
            day = datetime.date.fromisoformat(row["date"])
            rate = float(row["rate"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if day.isoformat() != row["date"] or not math.isfinite(rate) or rate <= 0:
            continue
        if day in points_by_day and points_by_day[day] != rate:
            conflicts.add(day)
        points_by_day[day] = rate
    points = [[day.isoformat(), rate] for day, rate in sorted(points_by_day.items()) if day not in conflicts]
    if len(points) < 2:
        raise PluginError(f"No exchange rates for '{base}'.")
    return {"currency": base, "points": points}


async def fetch(cfg: dict, http) -> dict:
    start = datetime.datetime.now(datetime.UTC).date() - datetime.timedelta(days=DAYS)
    codes = parse_currencies(cfg.get("currencies"))
    return {"rates": await asyncio.gather(*(_series(http, c, start) for c in codes))}
