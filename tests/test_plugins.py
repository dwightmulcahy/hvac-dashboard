"""Kiosk info-screen plugins: plugin_host, /plugins routes, and the tides plugin."""

import asyncio
import importlib
import json
import math
import os
import stat
import sys

import httpx
import pytest

sys.path.insert(0, ".")
tides = importlib.import_module("plugins.tides.plugin")

TOWN = {"lat": 10.3, "lon": -85.84, "name": "Tamarindo"}


@pytest.fixture
def host(api_module):
    return sys.modules["plugin_host"]


@pytest.fixture
def plug(host):
    """The tides entry with its fetch swapped for a controllable one."""
    p = host.PLUGINS["tides"]
    host.update(p, True, {"location": TOWN})
    return p


def _logs(api_module):
    return [e["msg"] for e in api_module._state["logs"]]


# ── Isolation and fetch failures ──────────────────────────

async def test_hung_fetch_times_out(host, plug, monkeypatch):
    async def hang(cfg, http):
        await asyncio.sleep(3600)

    plug.fetch = hang
    monkeypatch.setattr(host, "FETCH_TIMEOUT_SECS", 0.01)
    await host.refresh(plug)
    assert plug.error == "Data source timed out"
    assert host.next_delay(plug) == host.RETRY_BASE_SECS


async def test_failed_fetch_keeps_last_data_then_recovers(host, plug, api_module):
    async def good(cfg, http):
        return {"n": 1}

    async def bad(cfg, http):
        raise httpx.ConnectError("https://api.example/?token=SECRET")

    plug.fetch = good
    await host.refresh(plug)
    first = plug.fetched_at
    plug.fetch = bad
    await host.refresh(plug)
    await host.refresh(plug)
    assert plug.data == {"n": 1} and plug.fetched_at == first
    assert plug.error == "Can't reach the data source"
    assert host.next_delay(plug) == 2 * host.RETRY_BASE_SECS
    assert len([m for m in _logs(api_module) if "Can't reach" in m]) == 1  # logged once, not per retry
    assert not any("SECRET" in m for m in _logs(api_module))
    plug.fetch = good
    await host.refresh(plug)
    assert plug.error is None and host.next_delay(plug) == plug.refresh_secs


def test_error_text_hides_library_details(host):
    req = httpx.Request("GET", "https://api.example/?token=SECRET")
    err = httpx.HTTPStatusError("SECRET", request=req, response=httpx.Response(429, request=req))
    assert host._describe_error(err) == "Data source returned HTTP 429"
    assert host._describe_error(KeyError("SECRET")) == "Unexpected error (KeyError)"
    assert host._describe_error(host.PluginError("Pick a coast")) == "Pick a coast"


def test_retry_delay_is_capped(host, plug):
    plug.failures = 5000
    assert host.next_delay(plug) == host.RETRY_MAX_SECS


@pytest.mark.parametrize("fails", [False, True])
async def test_result_for_old_settings_is_dropped(host, plug, fails):
    async def slow(cfg, http):
        host.update(plug, None, {"location": {"lat": 1, "lon": 2}})
        if fails:
            raise ValueError
        return {"for": cfg["location"]["name"]}

    plug.fetch = slow
    await host.refresh(plug)
    assert plug.data is None and plug.error is None


async def test_loop_fetches_on_settings_change_and_survives_a_hung_neighbour(host, plug, monkeypatch):
    calls = []

    async def fetch(cfg, http):
        calls.append(cfg["location"]["lat"])
        return {}

    async def hang(cfg, http):
        await asyncio.sleep(3600)

    plug.fetch = fetch
    other = host.Plugin("other", {"name": "Other", "refresh_secs": 60}, hang)
    monkeypatch.setitem(host.PLUGINS, "other", other)
    tasks = host.start()
    try:
        await asyncio.sleep(0.05)
        host.update(plug, None, {"location": {"lat": 5, "lon": 6}})
        await asyncio.sleep(0.05)
        host.update(plug, False, {})
        await asyncio.sleep(0.05)
        assert calls == [10.3, 5.0]
        assert host.next_delay(plug) is None
    finally:
        for t in tasks:
            t.cancel()


def test_broken_plugin_is_skipped(host, tmp_path, monkeypatch, api_module):
    root = tmp_path / "fakeplugs"
    manifest = {"name": "X", "refresh_secs": 60}
    for name, code, extra in [
        ("good", "async def fetch(cfg, http): return {}", {}),
        ("boom", "raise RuntimeError('x')", {}),
        ("badtype", "async def fetch(cfg, http): return {}",
         {"settings": [{"key": "a", "label": "A", "type": "nope"}]}),
        ("Bad-Name", "", {}),
    ]:
        (root / name).mkdir(parents=True)
        (root / name / "manifest.json").write_text(json.dumps({**manifest, **extra}))
        (root / name / "plugin.py").write_text(code)
    monkeypatch.syspath_prepend(str(tmp_path))
    assert list(host.discover(root, "fakeplugs")) == ["good"]
    assert any("'boom' failed to load" in m for m in _logs(api_module))


# ── Settings ──────────────────────────────────────────────

def test_config_file_is_private_and_reloads(host, plug):
    assert stat.S_IMODE(os.stat(host.CONFIG_FILE).st_mode) == 0o600
    assert host._load_config()["tides"]["config"]["location"]["name"] == "Tamarindo"


def test_unreadable_config_falls_back_to_empty(host):
    with open(host.CONFIG_FILE, "w") as f:
        f.write("{not json")
    assert host._load_config() == {}


def test_secret_is_masked_kept_and_absent_from_backup(host, client, auth_headers, monkeypatch):
    async def fetch(cfg, http):
        return {}

    p = host.Plugin("stocks", {"name": "Stocks", "refresh_secs": 60, "settings": [
        {"key": "api_key", "type": "secret", "label": "API key", "required": True},
        {"key": "count", "type": "number", "label": "Count"},
        {"key": "symbols", "type": "text", "label": "Symbols"},
    ]}, fetch)
    monkeypatch.setitem(host.PLUGINS, "stocks", p)

    def put(cfg):
        return client.put("/plugins/stocks", json={"config": cfg}, headers=auth_headers)

    r = put({"api_key": "SECRET", "count": "3", "symbols": " AAPL "})
    assert r.json()["config"] == {"api_key": True, "count": 3.0, "symbols": "AAPL"}
    put({"symbols": "MSFT"})
    assert host._values(p)["api_key"] == "SECRET"
    for path in ("/plugins", "/settings", "/backup", "/plugins/stocks/data"):
        assert "SECRET" not in client.get(path, headers=auth_headers).text
    assert put({"count": "many"}).status_code == 422
    assert put({"api_key": ""}).json()["configured"] is False


# ── Routes ────────────────────────────────────────────────

def test_list_shows_unconfigured_tides(client, auth_headers):
    p = next(x for x in client.get("/plugins", headers=auth_headers).json()["plugins"] if x["id"] == "tides")
    assert p["configured"] is False and p["enabled"] is True and p["config"] == {"location": None}


@pytest.mark.parametrize("bad", [
    {"location": {"lat": 91, "lon": 0}},
    {"location": {"lat": "x", "lon": 0}},
    {"location": "Tamarindo"},
    {"nope": 1},
])
def test_bad_settings_rejected(client, auth_headers, bad):
    assert client.put("/plugins/tides", json={"config": bad}, headers=auth_headers).status_code == 422


def test_unknown_plugin_404(client, auth_headers):
    assert client.get("/plugins/nope/data", headers=auth_headers).status_code == 404


def test_requires_login_and_admin_to_change(client, api_module):
    assert client.get("/plugins").status_code == 401
    token = sys.modules["auth"]._create_token("v", "viewer")
    h = {"Authorization": f"Bearer {token}"}
    assert client.get("/plugins", headers=h).status_code == 200
    assert client.put("/plugins/tides", json={"enabled": False}, headers=h).status_code == 403


def test_data_endpoint_flags_stale(host, plug, client, auth_headers):
    plug.data, plug.fetched_at = {"n": 1}, 1000.0
    r = client.get("/plugins/tides/data", headers=auth_headers).json()
    assert r["data"] == {"n": 1} and r["stale"] is True and r["fetched_at"].startswith("1970-01-01T00:16:40")


# ── Tides ─────────────────────────────────────────────────

M2 = 12.4206 * 3600


def _marine(heights, offset=-21600):
    times = [f"2026-12-{25 + i // 24:02d}T{i % 24:02d}:00" for i in range(len(heights))]
    return {"utc_offset_seconds": offset, "hourly": {"time": times, "sea_level_height_msl": heights}}


class _Http:
    def __init__(self, body, status=200):
        self.body, self.status = body, status

    async def get(self, url, params=None):
        self.params = params
        return httpx.Response(self.status, json=self.body, request=httpx.Request("GET", url))


async def test_tides_finds_turns_between_hourly_samples():
    peak = 5.4 * 3600  # seconds after the first sample
    heights = [1.4 * math.cos(2 * math.pi * (i * 3600 - peak) / M2) for i in range(48)]
    http = _Http(_marine(heights))
    d = await tides.fetch({"location": TOWN}, http)
    assert http.params["cell_selection"] == "sea" and http.params["latitude"] == 10.3
    t0 = 1798178400  # 2026-12-25 00:00 at UTC-6
    assert d["series"][0][0] == t0
    first, second = d["extremes"][:2]
    assert first["type"] == "high" and abs(first["t"] - (t0 + peak)) < 180
    assert first["h"] == pytest.approx(1.4, abs=0.02)
    assert second["type"] == "low" and abs(second["t"] - (t0 + peak + M2 / 2)) < 180


async def test_tides_flat_top_and_gaps():
    ext = tides.find_extremes([[0, 0], [10, 1], [20, 1], [30, 0]])
    assert [(e["t"], e["type"]) for e in ext] == [(15, "high")]
    assert tides.find_extremes([[0, 0], [10, 1], [50, 0]]) == []


async def test_tides_inland_and_name_fallback():
    with pytest.raises(tides.PluginError, match="coast"):
        await tides.fetch({"location": TOWN}, _Http(_marine([None] * 24)))
    d = await tides.fetch({"location": {"lat": 1, "lon": 2, "name": ""}}, _Http(_marine([0, 1, 0, 1])))
    assert d["location"] == "1, 2"


async def test_tides_http_error_propagates():
    with pytest.raises(httpx.HTTPStatusError):
        await tides.fetch({"location": TOWN}, _Http({}, 500))


def test_every_plugin_folder_loads(host):
    """Regression: .gitignore's *.json kept tides/manifest.json out of the repo, and a
    folder without a manifest is skipped silently."""
    folders = {d.parent.name for d in host.PLUGINS_DIR.glob("*/plugin.py")}
    assert folders and folders == set(host.PLUGINS)


def test_every_plugin_ships_a_view(host):
    for pid in host.PLUGINS:
        view = (host.PLUGINS_DIR / pid / "view.js").read_text(encoding="utf-8")
        assert f'KioskPlugins.register("{pid}"' in view
