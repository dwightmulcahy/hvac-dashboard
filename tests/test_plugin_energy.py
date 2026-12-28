"""AC energy info screen: totals from usage history, and the electricity rate."""

import datetime
import importlib
import json
import sys

import pytest

sys.path.insert(0, ".")
energy = importlib.import_module("plugins.energy.plugin")

TODAY = datetime.date(2026, 12, 27)


def _bucket(kwh, minutes):
    return {"est_kwh": kwh, "runtime_minutes": minutes, "peak_watts": 0, "snapshots": 1}


USAGE = {
    "devices": {"a": {"name": "Master BR"}, "b": {"name": "Kitchen"}},
    "daily": {
        "2026-10-01": {"a": _bucket(99, 99)},
        "2026-11-27": {"a": _bucket(9, 60)},   # 30 days ago: just outside
        "2026-11-28": {"a": _bucket(5, 60)},   # first day of the range, last month
        "2026-12-01": {"b": _bucket(4, 120)},
        "2026-12-27": {"a": _bucket(1.5, 90), "b": _bucket(0.5, 30)},
    },
}


def test_today_month_and_daily():
    d = energy.summarize(USAGE, TODAY)
    assert len(d["dates"]) == 30 and d["dates"][0] == "2026-11-28" and d["dates"][-1] == "2026-12-27"
    kitchen, master = d["rooms"]  # biggest this month first
    assert kitchen["name"] == "Kitchen" and kitchen["month"] == {"kwh": 4.5, "hours": 2.5}
    assert master["today"] == {"kwh": 1.5, "hours": 1.5} and master["month"] == {"kwh": 1.5, "hours": 1.5}
    assert master["daily"][0] == 5 and master["daily"][-1] == 1.5 and sum(master["daily"]) == 6.5


def test_month_includes_day_31():
    usage = {"devices": {}, "daily": {"2026-12-01": {"x": _bucket(2, 60)}}}
    d = energy.summarize(usage, datetime.date(2026, 12, 31))
    assert d["rooms"][0] == {"id": "x", "name": "x", "today": {"kwh": 0.0, "hours": 0.0},
                             "month": {"kwh": 2.0, "hours": 1.0}, "daily": [0.0] * 30}


def test_no_usage():
    assert energy.summarize({"devices": {}, "daily": {}}, TODAY)["rooms"] == []


CAMEL = {"tiered": True, "exchangeRate": 500, "monthlyKwh": 400,
         "tiers": [{"upTo": 200, "colonesPerKwh": 56}, {"upTo": 500, "colonesPerKwh": 74},
                   {"upTo": 999999, "colonesPerKwh": 127}]}


@pytest.mark.parametrize("settings,usd,crc", [
    (CAMEL, 74 / 500, 500),
    ({**CAMEL, "monthlyKwh": 900}, 127 / 500, 500),
    ({"tiered": False, "flatRate": 0.2, "exchangeRate": 500}, 0.2, 500),
    ({"tiered": True, "exchange_rate": 530, "monthly_kwh": 100,
      "tiers": [{"up_to": 200, "colones_per_kwh": 62}]}, 62 / 530, 530),
    ({}, 70 / 455, 455),
])
def test_rates(settings, usd, crc):
    assert energy.rates(settings) == (pytest.approx(usd), crc)


async def test_host_supplies_live_usage(api_module):
    host = sys.modules["plugin_host"]
    p = host.PLUGINS["energy"]
    assert host.is_active(p) is False  # off until ticked
    host.update(p, True, {})
    today = datetime.date.today().isoformat()
    api_module._state["usage"]["devices"]["a"] = {"name": "Master BR"}
    api_module._state["usage"]["daily"][today] = {"a": _bucket(2, 60)}
    await host.refresh(p)
    assert p.error is None and p.data["rooms"][0]["today"]["kwh"] == 2
    json.dumps(p.data)
    assert "usage" not in host._fetch_config(host.PLUGINS["tides"])


def test_duplicate_names_and_future_dates():
    usage = {"devices": {"a": {"name": "Room"}, "b": {"name": "Room"}},
             "daily": {"2026-12-27": {"a": _bucket(2, 60), "b": _bucket(1, 60)},
                       "2026-12-28": {"a": _bucket(99, 60)}}}
    rooms = energy.summarize(usage, TODAY)["rooms"]
    assert [r["id"] for r in rooms] == ["a", "b"]
    assert [r["month"]["kwh"] for r in rooms] == [2, 1]
