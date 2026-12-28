"""Runs the kiosk's info-screen plugins (plugins/<id>/ — see docs/PLUGINS.md).

Every plugin gets its own asyncio task, separate from worker.py's HVAC loop, so
a slow or broken data source can't delay polling or schedules. Settings live in
their own file rather than _state["settings"], which keeps API keys out of
GET /settings and /backup.
"""

import asyncio
import datetime
import importlib
import json
import logging
import os
import re
import time
from pathlib import Path

import httpx

from plugins import PluginError
from state import DATA_FILE, _add_log, _state

log = logging.getLogger("hvac")

PLUGINS_DIR = Path(__file__).parent / "plugins"
CONFIG_FILE = os.environ.get("PLUGINS_FILE") or os.path.join(
    os.path.dirname(os.path.abspath(DATA_FILE)), "plugins.json")
FETCH_TIMEOUT_SECS = 20
RETRY_BASE_SECS = 60
RETRY_MAX_SECS = 3600
FOOTER_KEY = "_footer"  # beside the plugin ids in plugins.json; ids never start with _
FOOTER_MAX = 4
FIELD_TYPES = ("text", "number", "secret", "location", "date")


class Plugin:
    def __init__(self, pid: str, manifest: dict, fetch, next_refresh=None):
        self.id = pid
        self.manifest = manifest
        self.fields = manifest.get("settings", [])
        self.refresh_secs = manifest["refresh_secs"]
        self.fetch = fetch
        self.next_refresh = next_refresh
        self.interval: float = self.refresh_secs  # set after each good fetch
        self.data = None
        self.fetched_at: float | None = None
        self.error: str | None = None
        self.failures = 0
        self.wake = asyncio.Event()


def discover(root: Path = PLUGINS_DIR, package: str = "plugins") -> dict[str, Plugin]:
    """Load every plugins/<id>/. One that fails to load is logged and skipped."""
    found = {}
    for path in sorted(root.glob("*/manifest.json")):
        pid = path.parent.name
        try:
            if not re.fullmatch(r"[a-z][a-z0-9_]*", pid):
                raise ValueError("folder name must be lowercase letters, digits and _")
            manifest = json.loads(path.read_text(encoding="utf-8"))
            for f in manifest.get("settings", []):
                if f["type"] not in FIELD_TYPES:
                    raise ValueError(f"unknown setting type {f['type']!r}")
            module = importlib.import_module(f"{package}.{pid}.plugin")
            found[pid] = Plugin(pid, manifest, module.fetch, getattr(module, "next_refresh", None))
        except Exception as e:
            log.exception(f"Plugin {pid} failed to load")
            _add_log(f"Info screen '{pid}' failed to load: {type(e).__name__}", "err")
    return found


# ── Settings ──────────────────────────────────────────────

def _load_config() -> dict:
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except Exception:
        log.exception("Failed to load plugin settings")
        return {}


def _save_config():
    os.makedirs(os.path.dirname(os.path.abspath(CONFIG_FILE)), exist_ok=True)
    tmp = CONFIG_FILE + ".tmp"
    # owner-only: may hold API keys
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(_config, f, indent=2)
    os.replace(tmp, CONFIG_FILE)


_config = _load_config()
PLUGINS = discover()


def _values(p: Plugin) -> dict:
    return _config.get(p.id, {}).get("config", {})


def _fetch_config(p: Plugin) -> dict:
    """What fetch() receives: saved settings, plus the dashboard's weather
    location for plugins whose manifest asks for it."""
    cfg = dict(_values(p))
    if source := PLUGINS.get(p.manifest.get("fallback_location_from")):
        cfg["fallback_location"] = _values(source).get("location")
    if p.manifest.get("uses_weather_location") or p.manifest.get("uses_weather"):
        s = _state["settings"]
        lat, lon = s.get("weather_lat"), s.get("weather_lon")
        cfg["weather_location"] = None if lat in (None, "") or lon in (None, "") else {
            "lat": float(lat), "lon": float(lon), "name": s.get("weather_location_name", "")}
    if p.manifest.get("uses_weather"):
        cfg["weather"] = _state.get("weather")
    if p.manifest.get("uses_usage"):
        # the live objects, not copies: plugins must only read them
        cfg["usage"], cfg["settings"] = _state["usage"], _state["settings"]
    return cfg


def _enabled(p: Plugin) -> bool:
    # nothing to fill in = nothing says the owner wants it, so it starts off
    default = _always_on(p) or any(f.get("required") for f in p.fields)
    return _config.get(p.id, {}).get("enabled", default)


def _always_on(p: Plugin) -> bool:
    """Keeps fetching when unticked, because the kiosk opens it another way too."""
    return bool(p.manifest.get("always_on"))


def is_configured(p: Plugin) -> bool:
    if p.manifest.get("uses_weather") and _fetch_config(p)["weather_location"] is None:
        return False
    values = _values(p)
    return all(values.get(f["key"]) is not None for f in p.fields if f.get("required"))


def is_active(p: Plugin) -> bool:
    return (_enabled(p) or _always_on(p)) and is_configured(p)


def _clean(field: dict, value):
    """Validated value for one setting. None clears it. Raises ValueError."""
    label = field["label"]
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if field["type"] == "location":
        try:
            lat, lon = float(value["lat"]), float(value["lon"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"{label}: needs a latitude and longitude") from None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError(f"{label}: latitude or longitude is out of range")
        return {"lat": lat, "lon": lon, "name": str(value.get("name") or "")[:120]}
    if field["type"] == "number":
        try:
            return float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{label}: must be a number") from None
    if field["type"] == "date":
        try:
            return datetime.date.fromisoformat(value).isoformat()
        except (TypeError, ValueError):
            raise ValueError(f"{label}: must be a date (YYYY-MM-DD)") from None
    return str(value).strip()


def update(p: Plugin, enabled: bool | None, values: dict):
    """Save settings. Keys left out of `values` keep what they had."""
    known = {f["key"]: f for f in p.fields}
    if unknown := set(values) - set(known):
        raise ValueError(f"Unknown setting: {', '.join(sorted(unknown))}")
    old = _values(p)
    new = {**old, **{k: _clean(known[k], v) for k, v in values.items()}}
    _config[p.id] = {"enabled": _enabled(p) if enabled is None else enabled, "config": new}
    _save_config()
    if new != old:
        _reset(p)
        for other in PLUGINS.values():
            if other.manifest.get("fallback_location_from") == p.id:
                _reset(other)
                other.wake.set()
    p.wake.set()


def footer_icons() -> list[str]:
    """Ids shown in the kiosk footer, in order."""
    return [i for i in _config.get(FOOTER_KEY, []) if i in PLUGINS and PLUGINS[i].manifest.get("footer")]


def set_footer_icons(ids: list[str]):
    ids = list(dict.fromkeys(ids))
    if len(ids) > FOOTER_MAX:
        raise ValueError(f"The footer holds {FOOTER_MAX} icons at most")
    for i in ids:
        if i not in PLUGINS or not PLUGINS[i].manifest.get("footer"):
            raise ValueError(f"'{i}' can't be a footer icon")
    _config[FOOTER_KEY] = ids
    _save_config()


def _reset(p: Plugin):
    """Data for the previous settings (another town, say) must not linger."""
    p.data = p.fetched_at = p.error = None
    p.failures = 0


def weather_location_changed():
    """Refetch the plugins that use it. Called by PUT /settings."""
    for p in PLUGINS.values():
        if p.manifest.get("uses_weather_location") or p.manifest.get("uses_weather"):
            _reset(p)
            p.wake.set()


# ── What the API returns ──────────────────────────────────

def status(p: Plugin) -> dict:
    fetched = p.fetched_at
    max_age = p.manifest.get("stale_secs") or p.interval + p.refresh_secs
    return {
        "fetched_at": datetime.datetime.fromtimestamp(fetched, datetime.UTC).isoformat() if fetched else None,
        "stale": fetched is not None and time.time() - fetched > max_age,
        "error": p.error,
    }


def describe(p: Plugin) -> dict:
    values = _values(p)
    return {
        "id": p.id,
        "name": p.manifest["name"],
        "icon": p.manifest.get("icon", ""),
        "description": p.manifest.get("description", ""),
        "settings": p.fields,
        # a saved secret is only ever reported as present
        "config": {
            f["key"]: values.get(f["key"]) is not None if f["type"] == "secret" else values.get(f["key"])
            for f in p.fields
        },
        "enabled": _enabled(p),
        "always_on": _always_on(p),
        "footer": bool(p.manifest.get("footer")),
        "configured": is_configured(p),
        **status(p),
    }


# ── Fetching ──────────────────────────────────────────────

def _describe_error(e: Exception) -> str:
    """Short text for the kiosk. Never str(e) for library errors: httpx puts the
    full request URL in some of them."""
    if isinstance(e, PluginError):
        return str(e)
    if isinstance(e, httpx.HTTPStatusError):
        return f"Data source returned HTTP {e.response.status_code}"
    if isinstance(e, (TimeoutError, httpx.TimeoutException)):
        return "Data source timed out"
    if isinstance(e, httpx.TransportError):
        return "Can't reach the data source"
    return f"Unexpected error ({type(e).__name__})"


async def refresh(p: Plugin):
    """One fetch. Failure keeps the last good data."""
    values = _fetch_config(p)
    try:
        async with asyncio.timeout(FETCH_TIMEOUT_SECS):
            async with httpx.AsyncClient(timeout=10) as http:
                data = await p.fetch(dict(values), http)
    except Exception as e:
        if _fetch_config(p) != values:
            return  # settings changed meanwhile; the loop fetches again right away
        p.error = _describe_error(e)
        p.failures += 1
        log.debug(f"plugin {p.id} fetch failed: {p.error}")
        if p.failures == 1:
            _add_log(f"{p.manifest['name']} info screen: {p.error}", "warn")
        return
    if _fetch_config(p) != values:
        return
    if p.failures:
        _add_log(f"{p.manifest['name']} info screen: updating again", "ok")
    # a plugin passing on older data says when that was fetched
    fetched_at = data.pop("fetched_at", None) or time.time()
    p.data, p.fetched_at, p.error, p.failures = data, fetched_at, None, 0
    p.interval = p.next_refresh(datetime.datetime.now(datetime.UTC)) if p.next_refresh else p.refresh_secs


def next_delay(p: Plugin) -> float | None:
    """Seconds until the next fetch; None = wait until settings change."""
    if not is_active(p):
        return None
    if p.failures:
        return min(RETRY_BASE_SECS * 2 ** min(p.failures - 1, 10), RETRY_MAX_SECS)
    return p.interval


async def _run(p: Plugin):
    while True:
        p.wake.clear()
        if is_active(p):
            await refresh(p)
        try:
            await asyncio.wait_for(p.wake.wait(), next_delay(p))
        except TimeoutError:
            pass


def start() -> list[asyncio.Task]:
    """Caller must keep the returned tasks referenced and cancel them on shutdown."""
    return [asyncio.create_task(_run(p), name=f"plugin-{p.id}") for p in PLUGINS.values()]
