"""Per-room energy use from the dashboard's own usage history. No network."""

import datetime

DAYS = 30


def rates(settings: dict) -> tuple[float, float]:
    """(USD per kWh, CRC per USD), the same way kiosk.html's effectiveRateUsd()
    does it so this screen agrees with the footer. The dashboard saves tiers in
    camelCase; state.py's defaults are snake_case."""
    crc = settings.get("exchangeRate") or settings.get("exchange_rate") or 455
    if not settings.get("tiered", True):
        return settings.get("flatRate") or settings.get("flat_rate") or 0.14, crc
    kwh = settings.get("monthlyKwh") or settings.get("monthly_kwh") or 400
    price = 0
    for tier in settings.get("tiers") or [{"colonesPerKwh": 70}]:
        price = tier.get("colonesPerKwh", tier.get("colones_per_kwh", 0))
        if kwh <= tier.get("upTo", tier.get("up_to", 0)):
            break
    return price / crc, crc


def summarize(usage: dict, today: datetime.date) -> dict:
    dates = [(today - datetime.timedelta(days=i)).isoformat() for i in reversed(range(DAYS))]
    month = today.isoformat()[:7]
    rooms = {}
    for day, hosts in usage["daily"].items():
        in_month, in_range = day.startswith(month) and day <= dates[-1], day in dates
        if not (in_month or in_range):
            continue
        for host, bucket in hosts.items():
            room = rooms.setdefault(host, {
                "id": host,
                "name": usage["devices"].get(host, {}).get("name", host),
                "today": {"kwh": 0.0, "hours": 0.0},
                "month": {"kwh": 0.0, "hours": 0.0},
                "daily": [0.0] * DAYS,
            })
            kwh, hours = bucket["est_kwh"], bucket["runtime_minutes"] / 60
            if in_range:
                room["daily"][dates.index(day)] = round(kwh, 3)
            for key, wanted in (("today", day == dates[-1]), ("month", in_month)):
                if wanted:
                    room[key]["kwh"] += kwh
                    room[key]["hours"] += hours
    for room in rooms.values():
        for key in ("today", "month"):
            room[key] = {k: round(v, 3) for k, v in room[key].items()}
    return {"dates": dates, "rooms": sorted(rooms.values(), key=lambda r: -r["month"]["kwh"])}


async def fetch(cfg: dict, http) -> dict:
    usd_per_kwh, crc_per_usd = rates(cfg["settings"])
    return {
        **summarize(cfg["usage"], datetime.date.today()),
        "usd_per_kwh": usd_per_kwh,
        "crc_per_usd": crc_per_usd,
    }
