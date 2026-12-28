"""
HVAC Dashboard — background worker.

Owns everything that runs 24/7 regardless of whether a browser is
open: device polling, the max-temp guard, schedule firing (including
missed-schedule recovery), the watchdog, usage/health tracking, and
the nightly dongle reboot / daily exchange-rate refresh.

Exposes a small set of functions that api.py's REST endpoints call
directly (_send_cmd, _poll_device, _check_max_temp, _fetch_exchange_rate)
for on-demand actions like "poll this device now" or "test this device",
so those endpoints share exactly the same logic as the background loop
rather than duplicating it.
"""

import asyncio
import datetime
import logging
import re
import time
from collections import deque
from pathlib import Path
from urllib.parse import urlencode

import httpx

from diagnostics import DEBUG_KEYS, connectivity, health_changes, journal, number, observe
from maintenance_logic import _maintenance_status
from notify import notify
from state import (
    _add_log,
    _est_watts,
    _lock,
    _now_iso,
    _save_raw,
    _state,
    _today,
    _ts,
    _utcnow,
    _verbose,
)

log = logging.getLogger("hvac")


# ── Health history ────────────────────────────────────────

def _record_health_event(device: dict, event: str):
    """Record online/offline/reboot event, keep last 50."""
    if "_health_history" not in device:
        device["_health_history"] = []
    device["_health_history"].insert(0, {
        "ts": _now_iso(),
        "event": event,
    })
    device["_health_history"] = device["_health_history"][:50]


# ── AC communication ──────────────────────────────────────

# ESPHome entity paths — new firmware uses friendly name with spaces,
# old firmware uses underscored slugs. Try both; the one that works is cached
# per host (see _path_cache) so later requests don't pay a 404 first.
CLIMATE_PATHS = [
    "climate/Air%20Conditioner",
    "climate/air_conditioner",
]

# ── Dongle HTTP: timeouts, path cache, latency stats ─────────────────
#
# The ESP8266 web server answers LAN requests in well under a second and
# closes every connection ("Connection: close"), so there's nothing to gain
# from long timeouts or a shared keep-alive client. A dead dongle used to cost
# ~40s (2 paths × 3 tries × 5s + backoff), stalling polling of every other
# unit; it now fails in ~3.5s. The next poll, watchdog and retry queue handle
# recovery.
HTTP_TIMEOUT = httpx.Timeout(connect=1.5, read=2.5, write=2.5, pool=1.0)
POLL_ATTEMPTS = 2
RETRY_DELAY_SECS = 0.5
# An entity that 404s on every path (e.g. power_usage on units that don't
# report it) is re-probed only after this long.
PATH_MISS_TTL_SECS = 300
# wifi / uptime / beeper / firmware / ESPHome version change slowly — read
# them every 5 min (and on the first poll after startup or reconnect), not
# every poll. The firmware itself only publishes wifi every 63s, uptime 67s.
DIAGNOSTIC_INTERVAL_SECS = 300
LATENCY_WINDOW = 50

_MISSING = object()
_path_cache: dict = {}      # host -> {key: path | (_MISSING, epoch)}
_http_stats: dict = {}      # host -> {"samples": deque[ms | None], "last_ms": float | None}
_diag_at: dict = {}         # host -> epoch of last diagnostics read


class DongleUnreachable(Exception):
    """Transport-level failure talking to a dongle (connect/read timeout,
    refused). Other paths/entities on the same host won't do better this round."""


def _record_latency(host: str, ms):
    st = _http_stats.setdefault(host, {"samples": deque(maxlen=LATENCY_WINDOW), "last_ms": None})
    st["samples"].append(ms)
    if ms is not None:
        st["last_ms"] = ms


def _latency_summary(host: str) -> dict:
    st = _http_stats.get(host)
    if not st or not st["samples"]:
        return {}
    ok = [m for m in st["samples"] if m is not None]
    return {
        "http_ms_last": round(st["last_ms"]) if st["last_ms"] is not None else None,
        "http_ms_avg": round(sum(ok) / len(ok)) if ok else None,
        "http_ms_max": round(max(ok)) if ok else None,
        "http_fail": len(st["samples"]) - len(ok),
        "http_requests": len(st["samples"]),
    }


async def _request(client: httpx.AsyncClient, method: str, host: str, path: str) -> httpx.Response:
    """One timed request. Transport errors become DongleUnreachable."""
    t0 = time.monotonic()
    try:
        r = await getattr(client, method)(f"http://{host}/{path}")
    except Exception as e:
        _record_latency(host, None)
        log.debug(f"{host} {method.upper()} {path} failed after {(time.monotonic() - t0) * 1000:.0f}ms: {e}")
        raise DongleUnreachable(str(e)) from e
    ms = (time.monotonic() - t0) * 1000
    _record_latency(host, ms)
    log.debug(f"{host} {method.upper()} {path} → {r.status_code} in {ms:.0f}ms")
    return r


def _candidate_paths(host: str, key: str, paths) -> list:
    cached = _path_cache.get(host, {}).get(key)
    if isinstance(cached, str):
        return [cached] + [p for p in paths if p != cached]
    return list(paths)


def _is_known_missing(host: str, key: str) -> bool:
    cached = _path_cache.get(host, {}).get(key)
    return isinstance(cached, tuple) and time.time() - cached[1] < PATH_MISS_TTL_SECS


def _forget_host_paths(host: str):
    """Drop cached paths (e.g. the dongle came back online — possibly reflashed)."""
    _path_cache.pop(host, None)


async def _resolve(client, method: str, host: str, key: str, paths, suffix: str = "",
                   *, cache_missing: bool = True):
    """Request the first path that exists for `key`, trying the cached one
    first. Returns the response, or None if every path 404s. A cached path
    that starts 404ing is dropped and the others are tried."""
    if cache_missing and _is_known_missing(host, key):
        return None
    cache = _path_cache.setdefault(host, {})
    for path in _candidate_paths(host, key, paths):
        r = await _request(client, method, host, path + suffix)
        if r.status_code == 404:
            if cache.get(key) == path:
                cache.pop(key, None)
            continue
        if r.status_code < 300:
            cache[key] = path
        return r
    if cache_missing:
        cache[key] = (_MISSING, time.time())
    return None


async def _post_command(host: str, key: str, paths, suffix: str = ""):
    """POST a command (climate set / button press / switch) with one retry on a
    transport error. Returns the response, or None if unreachable or every
    path 404s. Commands are absolute (set X / press ECO-on / beeper-on), so a
    retry can't double-apply anything."""
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        for attempt in range(POLL_ATTEMPTS):
            try:
                return await _resolve(client, "post", host, key, paths, suffix, cache_missing=False)
            except DongleUnreachable as e:
                if attempt == POLL_ATTEMPTS - 1:
                    log.warning(f"{host} {key} command failed: {e}")
                    return None
                await asyncio.sleep(RETRY_DELAY_SECS)
    return None


def _failure_kind(exc):
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return "timeout"
    if isinstance(exc, ConnectionRefusedError) or "refused" in str(exc).lower():
        return "connection refused"
    return "unreachable"


async def _fetch_state(host: str) -> dict | None:
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        for attempt in range(POLL_ATTEMPTS):
            try:
                r = await _resolve(client, "get", host, "climate", CLIMATE_PATHS, cache_missing=False)
                if r is None:
                    return None
                if r.status_code == 200:
                    return r.json()
            except DongleUnreachable as e:
                if attempt == POLL_ATTEMPTS - 1:
                    if host in _http_stats:
                        _http_stats[host]["failure"] = _failure_kind(e.__cause__ or e)
                    log.warning(f"{host} fetch failed: {e}")
                    return None
            await asyncio.sleep(RETRY_DELAY_SECS)
    return None

# Newest firmware available: esphome.project.version of the repo's
# firmware/packages/slwf-base.yaml (copied into the image), read at import.
# _latest_firmware() also takes the newest version any dongle reports, so a
# dongle flashed ahead of this image isn't flagged. Dongles reporting an older
# version (or no air_conditioner_firmware sensor) are flagged outdated.
FIRMWARE_YAML = Path(__file__).resolve().parent / "firmware" / "packages" / "slwf-base.yaml"


def _parse_yaml_firmware_version(text: str) -> str | None:
    m = re.search(r'^\s+version:\s*"([^"]+)"', text or "", re.M)
    return m.group(1) if m else None


def _read_yaml_firmware_version(path: Path = FIRMWARE_YAML) -> str | None:
    try:
        return _parse_yaml_firmware_version(path.read_text())
    except OSError:
        return None


YAML_FIRMWARE_VERSION = _read_yaml_firmware_version()

# Newest firmware in the latest GitHub release (that tag's slwf-base.yaml), so
# dongles show "update available" even before this dashboard is upgraded.
# Checked every RELEASE_CHECK_INTERVAL_SECS; failure keeps the last value.
RELEASE_REPO = "dwightmulcahy/hvac-dashboard"
RELEASE_API_URL = f"https://api.github.com/repos/{RELEASE_REPO}/releases/latest"
RELEASE_YAML_URL = f"https://raw.githubusercontent.com/{RELEASE_REPO}/{{tag}}/firmware/packages/slwf-base.yaml"
RELEASE_CHECK_INTERVAL_SECS = 6 * 3600
_release_firmware: dict | None = None      # {"version", "tag"}
_release_last_check: float | None = None   # monotonic; None → check on the next loop

FIRMWARE_PATHS = [
    "text_sensor/Air%20Conditioner%20Firmware",
    "text_sensor/air_conditioner_firmware",
]
# sensors that only exist from a given firmware version on — skipped (no 404
# probing) for dongles that report an older version
MIN_FIRMWARE_FOR = {"eco_status": "1.1.0", **dict.fromkeys(DEBUG_KEYS, "1.1.3")}


def _parse_version(v) -> tuple:
    out = []
    for part in str(v or "").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out)


def _parse_firmware(raw) -> dict | None:
    """'SMLIGHT.SLWF-01Pro-Pro 1.1.0' → {name, version}."""
    if not raw:
        return None
    name, _, version = str(raw).strip().rpartition(" ")
    if not name:
        return {"name": version, "version": None}
    return {"name": name, "version": version}


def _parse_esphome_version(raw) -> dict:
    """ESPHome's version text sensor, either
    '2026.6.5 (config hash 0xbd538c66, built 2026-09-26 17:12:28 -0600)' or
    the older '2026.6.5 Sep 26 2026, 16:34:31'. → build time, date, config hash."""
    out = {"firmware_built": None, "firmware_built_date": None, "firmware_config_hash": None}
    if not raw or " " not in str(raw):
        return out
    rest = str(raw).split(" ", 1)[1].strip()
    m = re.search(r"config hash (0x[0-9a-fA-F]+)", rest)
    if m:
        out["firmware_config_hash"] = m.group(1)
    m = re.search(r"built ([^)]+)\)?\s*$", rest)
    built = (m.group(1) if m else rest).strip().strip("()")
    out["firmware_built"] = built or None
    m = re.match(r"(\d{4}-\d{2}-\d{2})", built)
    if m:
        out["firmware_built_date"] = m.group(1)
    else:
        try:
            out["firmware_built_date"] = datetime.datetime.strptime(
                built.split(",")[0].strip(), "%b %d %Y").date().isoformat()
        except ValueError:
            pass
    return out


def _latest_firmware(also: str | None = None) -> str | None:
    """Newest of the image's YAML version, the latest GitHub release's YAML
    version and every version a dongle reports (`also` = the version being
    evaluated, not yet in device_state)."""
    release = _release_firmware.get("version") if _release_firmware else None
    versions = [YAML_FIRMWARE_VERSION, release, also] + [
        ds.get("firmware_version") for ds in _state["device_state"].values()]
    versions = [v for v in versions if v]
    return max(versions, key=_parse_version) if versions else None


def _firmware_status(fw: dict | None) -> dict:
    version = fw.get("version") if fw else None
    latest = _latest_firmware(version)
    outdated = version is None or _parse_version(version) < _parse_version(latest)
    return {
        "firmware_name": fw.get("name") if fw else None,
        "firmware_version": version,
        "firmware_latest": latest,
        "firmware_outdated": outdated,
    }


# Sensors read every poll vs. every DIAGNOSTIC_INTERVAL_SECS.
LIVE_SENSOR_PATHS = {
    "outdoor_temp": [
        "sensor/Air%20Conditioner%20Outdoor%20Temperature",
        "sensor/air_conditioner_outdoor_temperature",
    ],
    "power_usage": [
        "sensor/Air%20Conditioner%20Power%20Usage",
        "sensor/air_conditioner_power_usage",
    ],
    # unit's ECO preset, "ON"/"OFF" — firmware with eco_on/eco_off buttons
    "eco_status": [
        "text_sensor/Air%20Conditioner%20Eco%20Status",
        "text_sensor/air_conditioner_eco_status",
    ],
}
DIAGNOSTIC_SENSOR_PATHS = {
    "uptime_days": [
        "sensor/Air%20Conditioner%20Uptime%20Days",
        "sensor/air_conditioner_uptime_days",
    ],
    # ESPHome exposes a switch's current state via GET on its base path
    # (POST .../turn_on and .../turn_off are actions) — same as BEEPER_PATHS.
    "beeper": [
        "switch/Air%20Conditioner%20Beeper",
        "switch/air_conditioner_beeper",
    ],
    "wifi_signal": [
        "sensor/Air%20Conditioner%20Wi-Fi%20Signal",
        "sensor/air_conditioner_wi-fi_signal",
        "sensor/air_conditioner_wi_fi_signal",
        "sensor/wifi_signal",
    ],
    "esphome_version": [
        "text_sensor/Air%20Conditioner%20ESPHome%20Version",
        "text_sensor/air_conditioner_esphome_version",
        "text_sensor/esphome_version",
    ],
    "mac_address": ["text_sensor/air_conditioner_mac_address"],
    "reset_reason": ["text_sensor/air_conditioner_reset_reason"],
    **{key: [f"sensor/air_conditioner_{key}"] for key in DEBUG_KEYS[1:]},
}


async def _fetch_sensors(host: str, *, diagnostics: bool = True, firmware_version: str | None = None) -> dict:
    """Read the dongle's sensors one request at a time (the ESP8266 web server
    handles concurrent requests poorly). Live sensors every call; firmware +
    DIAGNOSTIC_SENSOR_PATHS only when diagnostics=True. `firmware_version`
    (last known) gates MIN_FIRMWARE_FOR when firmware isn't re-read. Stops at
    the first transport error and marks the result "_aborted" — the caller
    keeps the previous values rather than waiting out every remaining timeout."""
    out = {}
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            if diagnostics:
                r = await _resolve(client, "get", host, "firmware", FIRMWARE_PATHS)
                if r is not None and r.status_code == 200:
                    out["firmware"] = r.json()
                    fw = _parse_firmware(out["firmware"].get("state") or out["firmware"].get("value"))
                    firmware_version = fw.get("version") if fw else None
            fw_version = _parse_version(firmware_version) if firmware_version else None
            groups = [LIVE_SENSOR_PATHS] + ([DIAGNOSTIC_SENSOR_PATHS] if diagnostics else [])
            for group in groups:
                for key, paths in group.items():
                    if key in DEBUG_KEYS and not fw_version:
                        continue
                    min_fw = MIN_FIRMWARE_FOR.get(key)
                    if min_fw and fw_version is not None and fw_version < _parse_version(min_fw):
                        continue
                    r = await _resolve(client, "get", host, key, paths)
                    if r is not None and r.status_code == 200:
                        if key in DEBUG_KEYS:
                            try:
                                out[key] = r.json()
                            except ValueError:
                                continue
                        else:
                            out[key] = r.json()
    except DongleUnreachable:
        out["_aborted"] = True
    return out

async def _fetch_exchange_rate() -> dict | None:
    """Fetch live USD/CRC rate from frankfurter.app (ECB data, free, no key)."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get("https://api.frankfurter.app/latest?from=USD&to=CRC")
            if r.status_code == 200:
                data = r.json()
                rate = round(data["rates"]["CRC"])
                date = data.get("date", datetime.date.today().isoformat())
                _state["settings"]["exchangeRate"] = rate
                _state["settings"]["_rate_date"] = date
                async with _lock:
                    _save_raw(_state)
                _add_log(f"Exchange rate updated: ₡{rate}/USD as of {date}", "info")
                return {"rate": rate, "date": date}
    except Exception as e:
        _add_log(f"Exchange rate fetch failed: {e}", "warn")
    return None

# ── Outdoor weather (Open-Meteo, free, no key) ─────────────
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
WEATHER_INTERVAL_SECS = 900
_weather_last_fetch: float | None = None  # monotonic; None forces a fetch on the next loop


def _weather_location() -> tuple[float, float] | None:
    s = _state["settings"]
    try:
        lat, lon = float(s.get("weather_lat")), float(s.get("weather_lon"))
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


WEATHER_HOURLY_COUNT = 12
WEATHER_DAILY_COUNT = 7


def _weather_series(block: dict | None, keys: dict[str, str], conv: dict) -> list[dict]:
    """Open-Meteo column arrays → list of row dicts (missing block/column → [] / None)."""
    if not block or not block.get("time"):
        return []
    rows = []
    for i, t in enumerate(block["time"]):
        row = {"time": t}
        for out, src in keys.items():
            col = block.get(src) or []
            v = col[i] if i < len(col) else None
            row[out] = conv[out](v) if v is not None and out in conv else v
        rows.append(row)
    return rows


async def _fetch_weather() -> dict | None:
    """Current conditions + hourly/daily forecast for the configured location →
    _state["weather"]. No location → clears it. Failure keeps the last good reading.
    Forecast times are local to the location (timezone=auto)."""
    global _weather_last_fetch
    _weather_last_fetch = time.monotonic()
    loc = _weather_location()
    if loc is None:
        _state["weather"] = None
        return None
    lat, lon = loc
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": "temperature_2m,weather_code,is_day,apparent_temperature,"
        "relative_humidity_2m,wind_speed_10m",
        "hourly": "temperature_2m,weather_code,is_day,precipitation_probability",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
        "precipitation_probability_max,sunrise,sunset",
        "timezone": "auto",
        "forecast_days": WEATHER_DAILY_COUNT,
    }
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(WEATHER_URL, params=params)
        r.raise_for_status()
        data = r.json()
        cur = data["current"]
        f = float
        hourly = _weather_series(
            data.get("hourly"),
            {"temp_c": "temperature_2m", "code": "weather_code", "is_day": "is_day",
             "precip_prob": "precipitation_probability"},
            {"temp_c": f, "code": int, "is_day": bool, "precip_prob": int},
        )
        # current.time is local "YYYY-MM-DDTHH:MM"; keep the hours from this one on
        now_hour = str(cur.get("time") or "")[:13]
        if now_hour:
            hourly = [h for h in hourly if str(h["time"])[:13] >= now_hour]
        daily = _weather_series(
            data.get("daily"),
            {"code": "weather_code", "max_c": "temperature_2m_max", "min_c": "temperature_2m_min",
             "precip_prob": "precipitation_probability_max", "sunrise": "sunrise", "sunset": "sunset"},
            {"code": int, "max_c": f, "min_c": f, "precip_prob": int},
        )
        opt = lambda k: f(cur[k]) if cur.get(k) is not None else None  # noqa: E731
        w = {
            "temp_c": float(cur["temperature_2m"]),
            "code": int(cur["weather_code"]),
            "is_day": bool(cur.get("is_day", 1)),
            "feels_c": opt("apparent_temperature"),
            "humidity": opt("relative_humidity_2m"),
            "wind_kmh": opt("wind_speed_10m"),
            "hourly": hourly[:WEATHER_HOURLY_COUNT],
            "daily": daily[:WEATHER_DAILY_COUNT],
            "lat": lat,
            "lon": lon,
            "fetched_at": _utcnow().isoformat(),
        }
    except Exception as e:
        _verbose(f"Weather fetch failed: {e}", "warn")
        return None
    if _weather_location() != loc:
        return None  # location changed while this request was in flight
    _state["weather"] = w
    return w


async def _check_release_firmware() -> dict | None:
    """Latest release tag → its slwf-base.yaml version → _release_firmware.
    Logs once when it's newer than this image's firmware."""
    global _release_firmware, _release_last_check
    _release_last_check = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
            r = await client.get(RELEASE_API_URL, headers={"Accept": "application/vnd.github+json"})
            r.raise_for_status()
            tag = r.json().get("tag_name")
            if not tag:
                return _release_firmware
            r = await client.get(RELEASE_YAML_URL.format(tag=tag))
            r.raise_for_status()
            version = _parse_yaml_firmware_version(r.text)
    except Exception as e:
        log.debug(f"release firmware check failed: {e}")
        return _release_firmware
    if not version:
        return _release_firmware
    prev = _release_firmware.get("version") if _release_firmware else None
    _release_firmware = {"version": version, "tag": tag}
    if version != prev and (YAML_FIRMWARE_VERSION is None
                            or _parse_version(version) > _parse_version(YAML_FIRMWARE_VERSION)):
        _add_log(f"⬆ Dongle firmware {version} available in release {tag} "
                 f"(this dashboard ships {YAML_FIRMWARE_VERSION or 'none'})", "info")
    return _release_firmware


async def _maybe_check_release_firmware():
    if _release_last_check is None or time.monotonic() - _release_last_check >= RELEASE_CHECK_INTERVAL_SECS:
        await _check_release_firmware()


async def _maybe_fetch_weather():
    if _weather_last_fetch is None or time.monotonic() - _weather_last_fetch >= WEATHER_INTERVAL_SECS:
        await _fetch_weather()


async def _geocode(q: str) -> list[dict]:
    async with httpx.AsyncClient(timeout=10) as client:
        r = await client.get(GEOCODE_URL, params={"name": q, "count": 6, "format": "json"})
    r.raise_for_status()
    out = []
    for g in r.json().get("results") or []:
        label = ", ".join(x for x in (g.get("name"), g.get("admin1"), g.get("country")) if x)
        out.append({"name": label, "lat": g["latitude"], "lon": g["longitude"]})
    return out


async def _send_cmd(host: str, params: dict) -> bool:
    """Send a climate command."""
    r = await _post_command(host, "climate", CLIMATE_PATHS, f"/set?{urlencode(params)}")
    if r is None or r.status_code >= 300:
        return False
    # update _last_mode immediately so the next poll doesn't
    # re-log this as a separate "detected externally"/"turned off" event
    if "mode" in params:
        device = next((d for d in _state["devices"] if d["host"] == host), None)
        if device is not None:
            device["_last_mode"] = params["mode"]
            if params["mode"] != "OFF":
                device["_last_active_mode"] = params["mode"]
    return True

ECO_BUTTON_PATHS = {
    "on": ("button/Air%20Conditioner%20Eco%20On/press", "button/air_conditioner_eco_on/press"),
    "off": ("button/Air%20Conditioner%20Eco%20Off/press", "button/air_conditioner_eco_off/press"),
}


async def _send_eco(host: str, state: str, *, remember: bool = True) -> bool:
    """Set the unit's ECO preset via the firmware's eco_on/eco_off buttons.
    Updates device_state optimistically; the eco_status sensor confirms on
    the next poll. remember=True (user/schedule) records the intent in
    device["eco_wanted"] so _maintain_eco keeps it applied; the reapply path
    itself passes remember=False."""
    if state not in ECO_BUTTON_PATHS:
        return False
    if remember:
        device = next((d for d in _state["devices"] if d["host"] == host), None)
        if device is not None:
            device["eco_wanted"] = state == "on"
            device["_eco_reapply_tries"] = 0
            device["_eco_gave_up_mode"] = None
    r = await _post_command(host, f"eco_{state}", ECO_BUTTON_PATHS[state])
    if r is None or r.status_code >= 300:
        return False
    ds = _state["device_state"].get(host)
    if ds is not None and not ds.get("error"):
        ds["preset"] = "ECO" if state == "on" else "NONE"
        ds["eco"] = state == "on"
    return True


ECO_REAPPLY_MAX_TRIES = 2          # per mode, when a poll shows the unit dropped ECO
ECO_NO_REAPPLY_MODES = ("OFF", "FAN_ONLY")


# Midea/Innovair units raise a COOL setpoint below this to it when ECO turns
# on (observed: 22°C → 24°C right after an ECO AUTO press) and keep it after
# ECO goes off, so ECO is never pressed in COOL below it.
ECO_COOL_MIN_SETPOINT = 24.0


def _eco_bumps_setpoint(mode: str, target) -> bool:
    try:
        return mode == "COOL" and float(target) < ECO_COOL_MIN_SETPOINT
    except (TypeError, ValueError):
        return False


def _eco_reported(ds: dict) -> bool:
    if ds.get("eco") is not None:
        return bool(ds["eco"])
    return str(ds.get("preset") or "").upper() == "ECO"


async def _maintain_eco(device: dict, *, force: bool = False):
    """Keep the unit's ECO preset on while device["eco_wanted"] is True.

    Midea units silently drop ECO when the mode or setpoint changes (and it
    can't apply in fan-only / off). force=True is used right after we changed
    mode/temp ourselves — the cached eco flag is stale then, so press eco_on
    without waiting for a poll. Otherwise re-press only when a poll shows ECO
    off, at most ECO_REAPPLY_MAX_TRIES times per mode, so a mode the unit
    won't run ECO in (it keeps reporting OFF) isn't retried forever."""
    if device.get("eco_wanted") is not True:
        return
    if device.get("lock_temp"):
        return  # temp lock restores its setpoint, which drops ECO — let the lock win
    host, name = device["host"], device["name"]
    ds = _state["device_state"].get(host, {})
    if ds.get("error"):
        return
    mode = ds.get("mode", "OFF")
    if mode in ECO_NO_REAPPLY_MODES:
        return
    if _eco_bumps_setpoint(mode, ds.get("target_temperature")):
        return  # pressing ECO would raise the setpoint we (or a schedule) just set
    if device.get("_eco_reapply_mode") != mode:
        device["_eco_reapply_mode"] = mode
        device["_eco_reapply_tries"] = 0
    if force:
        if await _send_eco(host, "on", remember=False):
            _verbose(f"{name}: 🌿 ECO re-applied after {mode} command", "info")
        return
    if _eco_reported(ds):
        device["_eco_reapply_tries"] = 0
        return
    if device.get("_eco_reapply_tries", 0) >= ECO_REAPPLY_MAX_TRIES:
        if device.get("_eco_gave_up_mode") != mode:
            device["_eco_gave_up_mode"] = mode
            _add_log(f"{name}: 🌿 unit won't hold ECO in {mode} — will retry after the next mode change", "warn")
        return
    device["_eco_reapply_tries"] = device.get("_eco_reapply_tries", 0) + 1
    if await _send_eco(host, "on", remember=False):
        _add_log(f"{name}: 🌿 ECO re-enabled (unit dropped it)", "info")


def _commands_touch_climate(commands) -> bool:
    return any("mode" in c or "target_temperature" in c for c in commands)


ECO_AUTO_MODES = ("COOL", "HEAT")
ECO_AUTO_BAND = 0.5                # °C past target before ECO AUTO switches
# Min time between ECO AUTO presses. Toggling ECO doesn't wear an inverter
# (it only caps compressor frequency), but each switch restarts the ramp, so
# rapid toggling keeps the unit from settling into its low-power cruise.
ECO_AUTO_MIN_DWELL_SECS = 20 * 60


def _eco_auto_wanted(mode: str, indoor: float, target: float) -> bool | None:
    """ECO AUTO decision with hysteresis: True once the room is ECO_AUTO_BAND
    past target in the direction the mode drives it (COOL: below, HEAT:
    above), False once it's ECO_AUTO_BAND short of target, None inside the
    band (no change)."""
    delta = (target - indoor) if mode == "COOL" else (indoor - target)
    if delta >= ECO_AUTO_BAND:
        return True
    if delta <= -ECO_AUTO_BAND:
        return False
    return None


async def _check_eco_auto(device: dict):
    """ECO AUTO (per-device `eco_auto`, COOL/HEAT only): ECO on once the
    room is well past target, off once it's well short of it. Acts only when
    the decision changes, so a manual ECO toggle holds until the room crosses
    the band again; presses are at least ECO_AUTO_MIN_DWELL_SECS apart, and
    never turn ECO on in COOL below ECO_COOL_MIN_SETPOINT."""
    if not device.get("eco_auto"):
        device["_eco_auto_last"] = None
        return
    if device.get("_max_temp_active") or _state["settings"].get("away_mode"):
        return
    host, name = device["host"], device["name"]
    ds = _state["device_state"].get(host, {})
    if ds.get("error") or device.get("_stale"):
        return
    mode = ds.get("mode", "OFF")
    if mode not in ECO_AUTO_MODES:
        device["_eco_auto_last"] = None
        return
    try:
        indoor = float(ds["current_temperature"])
        target = float(ds["target_temperature"])
    except (KeyError, TypeError, ValueError):
        return
    want = _eco_auto_wanted(mode, indoor, target)
    if want is None or want == device.get("_eco_auto_last"):
        return
    state = "on" if want else "off"
    if want == _eco_reported(ds) and device.get("eco_wanted") in (want, None):
        device["eco_wanted"] = want
        device["_eco_auto_last"] = want
        return
    if want and _eco_bumps_setpoint(mode, target):
        if device.get("_eco_auto_blocked") != target:
            device["_eco_auto_blocked"] = target
            _add_log(f"{name}: 🌿 ECO AUTO — not enabling ECO: unit would raise "
                     f"{target:g}°C to {ECO_COOL_MIN_SETPOINT:g}°C", "info")
        return
    last_press = device.get("_eco_auto_pressed_at")
    if last_press is not None and time.time() - last_press < ECO_AUTO_MIN_DWELL_SECS:
        return
    if await _send_eco(host, state):
        device["_eco_auto_last"] = want
        device["_eco_auto_pressed_at"] = time.time()
        device["_eco_auto_blocked"] = None
        rel = "below" if indoor < target else "above"
        _add_log(f"{name}: 🌿 ECO AUTO — {indoor:g}°C {rel} target {target:g}°C, ECO {state}", "info")


async def _send_action(host: str, cmd: dict) -> bool:
    """Dispatch one queued/scheduled command: {"eco": "on"|"off"} goes to the
    ECO buttons, everything else is a climate call."""
    if "eco" in cmd:
        return await _send_eco(host, cmd["eco"])
    return await _send_cmd(host, cmd)


BEEPER_PATHS = [
    "switch/Air%20Conditioner%20Beeper",
    "switch/air_conditioner_beeper",
]

async def _send_switch(host: str, path: str) -> bool:
    # if path contains a known beeper slug, try both variants
    if "beeper" in path.lower():
        action = path.split("/")[-1]  # turn_on / turn_off
        # same cache key as the beeper state read in _fetch_sensors
        r = await _post_command(host, "beeper", BEEPER_PATHS, f"/{action}")
        return r is not None and r.status_code < 300
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
            r = await _request(client, "post", host, path)
            return r.status_code < 300
    except DongleUnreachable:
        return False

# ── Poll a single device ──────────────────────────────────

# device_state fields that come from diagnostic sensors (or are derived from
# them). Carried over from the previous poll when diagnostics aren't re-read.
DIAGNOSTIC_FIELDS = (
    "uptime_days", "wifi_signal", "beeper", "esphome_version",
    "firmware_name", "firmware_version", "firmware_built", "firmware_built_date",
    "firmware_config_hash", "mac_address", *DEBUG_KEYS,
)
# live-sensor fields kept from the previous poll if this round's sensor read
# was cut short by a transport error
LIVE_FIELDS = ("outdoor_temp", "actual_power_watts", "eco")


def _is_scheduled_reboot(device: dict, uptime_days: float) -> bool:
    """True if the dongle's boot time (now − uptime) falls just after the
    nightly restart was sent. The reported uptime can lag by about a minute
    (67s sensor interval), hence the window."""
    sent = device.get("_reboot_sent_at")
    if not sent:
        return False
    booted = time.time() - uptime_days * 86400
    return -60 <= booted - sent <= 180


async def _poll_device(device: dict, *, full: bool = False):
    """Poll one dongle. Climate state + live sensors every call; diagnostics
    every DIAGNOSTIC_INTERVAL_SECS, on the first poll after startup or after
    the dongle comes back online, or when full=True (manual poll/test)."""
    host = device["host"]
    name = device["name"]

    _http_stats.get(host, {}).pop("failure", None)
    state = await _fetch_state(host)
    if state is None:
        failure = _http_stats.get(host, {}).get("failure", "unreachable")
        connectivity(device, failure)
        prev_stale = device.get("_stale", False)
        device["_stale"] = True
        device["_consecutive_failures"] = device.get("_consecutive_failures", 0) + 1
        failures = device["_consecutive_failures"]
        if not prev_stale:
            _add_log(f"{name}: 🔴 went offline", "err")
            _record_health_event(device, "offline")
        elif failures % 10 == 0:
            # log every 10th consecutive failure
            _add_log(f"{name}: still unreachable ({failures} consecutive failures)", "warn")
        # cap retry queue at 10 entries
        if len(device.get("_retry_queue", [])) > 10:
            dropped = len(device["_retry_queue"]) - 10
            device["_retry_queue"] = device["_retry_queue"][-10:]
            _verbose(f"{name}: retry queue capped — dropped {dropped} oldest entries", "warn")
        _state["device_state"][host] = {"error": "unreachable", "host": host, "failure": failure,
                                         "last_seen": device.get("_last_seen")}
        return

    # ── watchdog: mark recovered if was stale ─────────────
    down_since = journal(device).get("since")
    connectivity(device)
    recovered = bool(device.get("_stale"))
    if recovered:
        _forget_host_paths(host)  # may have been reflashed with different entity names
        failures = device.get("_consecutive_failures", 0)
        device["_stale"] = False
        device["_consecutive_failures"] = 0
        _add_log(f"{name}: 🟢 back online (was down {failures} poll(s))", "ok")
        _record_health_event(device, "online")
        if device.get("_fail_notified"):  # only announce outages that were alerted
            device["_fail_notified"] = False
            mins = f" after {max(1, int((time.time() - down_since) / 60))}m" if down_since else ""
            await notify(f"{name}: 🟢 back online{mins}", title="HVAC Device Online")

    device["_last_seen"] = _now_iso()
    device["_stale"] = False

    prev_ds = _state["device_state"].get(host, {})
    now_mono = time.monotonic()
    want_diag = (full or recovered or host not in _diag_at
                 or now_mono - _diag_at[host] >= DIAGNOSTIC_INTERVAL_SECS)
    sensors = await _fetch_sensors(
        host, diagnostics=want_diag,
        firmware_version=None if want_diag else prev_ds.get("firmware_version"),
    )
    got_diag = want_diag and not sensors.get("_aborted")
    if got_diag:
        _diag_at[host] = now_mono

    # merge into device_state
    ds = {**state, "host": host}
    if not got_diag:
        ds.update({k: prev_ds[k] for k in DIAGNOSTIC_FIELDS if k in prev_ds})
    if sensors.get("_aborted"):
        ds.update({k: prev_ds[k] for k in LIVE_FIELDS if k in prev_ds})
    if "outdoor_temp" in sensors:
        ds["outdoor_temp"] = sensors["outdoor_temp"].get("value")
    reboot = scheduled = False
    if "uptime_days" in sensors:
        # A freshly booted dongle reports no uptime for the first minute, so
        # fall back to the last known value instead of comparing with None.
        prev_uptime = number(prev_ds.get("uptime_days"))
        if prev_uptime is None:
            prev_uptime = number(journal(device)["latest"].get("uptime_days"))
        new_uptime = sensors["uptime_days"].get("value")
        up = number(new_uptime)
        if prev_uptime is not None and up is not None and up < prev_uptime - 0.001:
            reboot = True
            scheduled = _is_scheduled_reboot(device, up)
            if scheduled:
                _add_log(f"{name}: scheduled reboot completed", "info")
            else:
                _add_log(f"{name}: ⚠ dongle rebooted (uptime reset)", "warn")
            _record_health_event(device, "scheduled_reboot" if scheduled else "reboot")
        ds["uptime_days"] = new_uptime
    if "wifi_signal" in sensors:
        raw = sensors["wifi_signal"].get("value")
        if raw is not None:
            try:
                ds["wifi_signal"] = float(str(raw).split()[0])
            except Exception:
                ds["wifi_signal"] = raw
        log.debug(f"{name}: wifi={ds.get('wifi_signal')}dBm")
    mac = sensors.get("mac_address", {})
    if mac:
        ds["mac_address"] = mac.get("value") or mac.get("state")
    if "esphome_version" in sensors:
        fw = sensors["esphome_version"].get("state") or \
             sensors["esphome_version"].get("value")
        ds["esphome_version"] = fw
        # store short version (strip build hash if present)
        if fw:
            device["_firmware_version"] = fw.split(" ")[0] if fw else None
    # firmware identity (air_conditioner_firmware) + build time from the
    # ESPHome version sensor ("2026.6.5 Sep 26 2026, 16:34:31")
    if got_diag:
        fw_raw = sensors.get("firmware", {})
        fw = _parse_firmware(fw_raw.get("state") or fw_raw.get("value"))
    else:
        fw = {"name": ds.get("firmware_name"), "version": ds.get("firmware_version")} \
            if ds.get("firmware_version") or ds.get("firmware_name") else None
    ds.update(_firmware_status(fw))  # outdated flag always vs. the current LATEST
    ds.update(_parse_esphome_version(ds.get("esphome_version")))
    ds.update(_latency_summary(host))
    # actual power_usage — use if non-zero, otherwise fall back to estimation
    if "power_usage" in sensors:
        raw_power = sensors["power_usage"].get("value")
        if raw_power is not None:
            try:
                pw = float(str(raw_power).split()[0])
                ds["actual_power_watts"] = pw if pw > 0 else None
            except Exception:
                ds["actual_power_watts"] = None

    # beeper sync — read device state as source of truth, update saved if different
    if "beeper" in sensors:
        raw = sensors["beeper"].get("value")
        if raw is not None:
            device_beeper = "ON" if raw is True or str(raw).upper() == "ON" else "OFF"
            ds["beeper"] = device_beeper
            if device.get("beeper") != device_beeper:
                device["beeper"] = device_beeper
                _verbose(f"{name}: beeper state updated → {device_beeper.lower()}", "info")

    # ECO preset — text sensor is authoritative; older firmware only has
    # the climate preset field, which the frontends fall back to
    if "eco_status" in sensors:
        raw = sensors["eco_status"].get("state", sensors["eco_status"].get("value"))
        if raw is not None:
            eco = str(raw).strip().upper() == "ON"
            prev = _state["device_state"].get(host, {}).get("eco")
            ds["eco"] = eco
            if prev is not None and prev != eco:
                _verbose(f"{name}: 🌿 ECO {'on' if eco else 'off'} (reported by unit)", "info")


    # on-time tracking
    now_epoch = _utcnow().timestamp()
    last_epoch = device.get("_last_poll_epoch")
    last_mode = device.get("_last_mode")
    if last_epoch and last_mode and last_mode != "OFF":
        elapsed_mins = (now_epoch - last_epoch) / 60
        device["_on_time_minutes"] = device.get("_on_time_minutes", 0) + elapsed_mins
        _record_usage(device, ds, elapsed_mins)

    # log mode changes — skip first poll after restart (last_mode=None means no prior state)
    cur_mode = state.get("mode", "OFF")
    if last_mode is not None and last_mode != cur_mode:
        if cur_mode == "OFF":
            prev = f" (was {last_mode})" if last_mode != "OFF" else ""
            _add_log(f"{name}: turned off{prev}", "info")
        else:
            _add_log(f"{name}: turned on ({cur_mode}) — detected externally", "ok")

    device["_last_mode"] = cur_mode
    if cur_mode != "OFF":
        device["_last_active_mode"] = cur_mode
    device["_last_poll_epoch"] = now_epoch
    device["_last_poll"] = _now_iso()
    ds["last_seen"] = device["_last_seen"]
    ds["stale"] = False
    if want_diag:
        observe(device, ds, sensors, reboot, scheduled)
        for raised, text in health_changes(device):
            if raised:
                _add_log(f"{name}: ⚠ {text}", "warn")
                await notify(f"{name}: ⚠ {text}", title="HVAC Dongle Health")
            else:
                _add_log(f"{name}: cleared — {text}", "ok")
    _state["device_state"][host] = ds

    _verbose(f"{name}: {state.get('current_temperature')}°C in, {ds.get('outdoor_temp')}°C out, mode={cur_mode}", "ok")

    # ── temperature history (hourly) ──────────────────────
    _record_temp_history(host, ds)

    # ── override protection ───────────────────────────────
    if device.get("lock_temp") and device.get("locked_target_temp") is not None:
        if cur_mode not in ("OFF", "FAN_ONLY"):
            reported = state.get("target_temperature")
            locked = device["locked_target_temp"]
            try:
                if reported is not None and abs(float(reported) - float(locked)) >= 0.5:
                    _add_log(f"{name}: 🔒 remote override detected ({reported}°C → locking back to {locked}°C)", "warn")
                    ok = await _send_cmd(host, {"target_temperature": locked})
                    if ok:
                        ds["target_temperature"] = str(locked)
                        _add_log(f"{name}: 🔒 temp restored to {locked}°C", "ok")
            except Exception as e:
                _add_log(f"{name}: lock restore failed — {e}", "err")

    # ── drain retry queue ─────────────────────────────────
    queue = device.get("_retry_queue", [])
    if queue:
        retry = queue.pop(0)
        device["_retry_queue"] = queue
        _add_log(f"{name}: retrying queued command {retry}", "info")
        await _send_action(host, retry)

# ── Temperature history ───────────────────────────────────

def _record_temp_history(host: str, ds: dict):
    """Store one reading per hour per device, keep 48 hours."""
    indoor = ds.get("current_temperature")
    outdoor = ds.get("outdoor_temp")
    if indoor is None:
        return
    try:
        indoor = round(float(indoor), 1)
        outdoor = round(float(outdoor), 1) if outdoor is not None else None
    except Exception:
        return

    hour_key = datetime.datetime.now().strftime("%Y-%m-%dT%H:00")
    if "temp_history" not in _state["usage"]:
        _state["usage"]["temp_history"] = {}

    history = _state["usage"]["temp_history"].setdefault(host, [])
    # update existing entry for this hour or append
    for entry in history:
        if entry["t"] == hour_key:
            entry["in"] = indoor
            if outdoor is not None:
                entry["out"] = outdoor
            return
    history.append({"t": hour_key, "in": indoor, "out": outdoor})
    # keep only last 48 hours
    if len(history) > 48:
        _state["usage"]["temp_history"][host] = history[-48:]


# ── Usage recording ───────────────────────────────────────

def _record_usage(device: dict, ds: dict, interval_mins: float):
    host = device["host"]
    name = device["name"]
    btu = device.get("btu", 24000)
    seer = device.get("seer", 20)
    day = _today()
    usage = _state["usage"]

    if host not in usage["devices"]:
        usage["devices"][host] = {"name": name, "first_seen": _now_iso()}
    else:
        usage["devices"][host]["name"] = name

    if day not in usage["daily"]:
        usage["daily"][day] = {}
    if host not in usage["daily"][day]:
        usage["daily"][day][host] = {
            "runtime_minutes": 0.0, "est_kwh": 0.0,
            "peak_watts": 0.0, "snapshots": 0,
            "avg_indoor": [], "avg_outdoor": [],
        }

    bucket = usage["daily"][day][host]
    watts = _est_watts(ds, btu, seer) or 0
    kwh = (watts * interval_mins / 60) / 1000
    bucket["runtime_minutes"] += interval_mins
    bucket["est_kwh"] += kwh
    if watts > bucket["peak_watts"]:
        bucket["peak_watts"] = watts
    if ds.get("current_temperature") is not None:
        try:
            bucket["avg_indoor"].append(float(ds["current_temperature"]))
        except Exception:
            pass
    if ds.get("outdoor_temp") is not None:
        try:
            bucket["avg_outdoor"].append(float(ds["outdoor_temp"]))
        except Exception:
            pass
    bucket["snapshots"] += 1

# ── Watchdog ──────────────────────────────────────────────

async def _check_watchdog(device: dict):
    """Alert once per outage when a device exceeds its watchdog_minutes.

    A failed poll marks the device stale straight away, so `_stale` can't tell
    whether an alert went out; `_fail_notified` does (cleared on recovery).
    While polls are failing the clock starts at the first failure, so time the
    dashboard itself was down doesn't count as a dongle outage."""
    last_seen = device.get("_last_seen")
    if not last_seen or device.get("_fail_notified"):
        return
    threshold = device.get("watchdog_minutes", 5)
    try:
        since = journal(device).get("since")
        if since is not None:
            elapsed = (time.time() - since) / 60
        else:
            last_dt = datetime.datetime.fromisoformat(last_seen)
            elapsed = (_utcnow() - last_dt).total_seconds() / 60
        if elapsed <= threshold:
            return
        device["_fail_notified"] = True
        device["_stale"] = True
        if since is None:
            connectivity(device, "stale")
        _state["device_state"].get(device["host"], {})["stale"] = True
        msg = f"{device['name']}: ⚠ no response for {int(elapsed)}m (watchdog: {threshold}m)"
        _add_log(msg, "warn")
        await notify(msg, title="HVAC Device Offline")
    except Exception as e:
        log.debug(f"{device.get('name')}: watchdog check failed: {e}")


async def _check_maintenance():
    """Log + notify once per overdue transition (mirrors the watchdog's
    was_stale pattern via the `_notified_overdue` flag) so this doesn't
    re-fire every background-loop cycle. Runs against whole-house items
    too (device_host is None), not just device-scoped ones."""
    for item in _state["maintenance"]:
        status = _maintenance_status(item)
        overdue = status.get("overdue", False)
        already_notified = item.get("_notified_overdue", False)
        if overdue and not already_notified:
            item["_notified_overdue"] = True
            name = item.get("name", "Maintenance item")
            msg = f"🔧 Maintenance overdue: {name}"
            _add_log(msg, "warn")
            await notify(msg, title="HVAC Maintenance Overdue")
        elif not overdue and already_notified:
            item["_notified_overdue"] = False




async def _check_max_temp(device: dict):
    max_temp = device.get("max_temp")
    if max_temp is None:
        return
    host = device["host"]
    name = device["name"]
    ds = _state["device_state"].get(host, {})
    if ds.get("error"):
        return
    try:
        indoor = float(ds.get("current_temperature", 0))
    except Exception:
        return
    cur_mode = ds.get("mode", "OFF")
    # consider unit "cooling" only if it's in COOL or AUTO mode
    is_cooling = cur_mode in ("COOL", "AUTO", "HEAT_COOL")
    active = device.get("_max_temp_active", False)

    # guard hours only apply to triggering auto-on — auto-off always allowed
    now_hour = datetime.datetime.now().hour
    guard_start = _state["settings"].get("max_temp_guard_start", 8)
    guard_end = _state["settings"].get("max_temp_guard_end", 22)
    within_guard_hours = guard_start <= now_hour < guard_end

    if indoor >= max_temp and not is_cooling and not active and within_guard_hours:
        device["_max_temp_active"] = True
        device["_pre_autocool_mode"] = cur_mode
        device["_pre_autocool_temp"] = ds.get("target_temperature")
        # target temp: 2°C below max, clamped to device min
        try:
            target = max(float(ds.get("min_temp", 17)), max_temp - 2)
        except Exception:
            target = max_temp - 2
        _add_log(f"{name}: 🌡 {indoor}°C ≥ max {max_temp}°C — auto cool to {target}°C (was {cur_mode})", "warn")
        # mode and temperature are sent as two separate device commands,
        # so they can fail independently — the dashboard's own history
        # of this exact failure mode (mode command succeeds, temperature
        # command silently fails, unit stays at its old high setpoint
        # doing nothing while the dashboard optimistically claims
        # success) is why each one below is checked and recovered from
        # on its own, not just as a combined ok1-and-ok2 pass/fail.
        ok1 = await _send_cmd(host, {"mode": "COOL"})
        if ok1:
            ds["mode"] = "COOL"
        else:
            device.setdefault("_retry_queue", []).append({"mode": "COOL"})
            _add_log(f"{name}: max-temp guard — mode command failed, queued for retry", "warn")

        ok2 = await _send_cmd(host, {"target_temperature": target})
        if ok2:
            ds["target_temperature"] = str(target)
        else:
            device.setdefault("_retry_queue", []).append({"target_temperature": target})
            _add_log(f"{name}: max-temp guard — temperature command failed, queued for retry", "warn")

        if not ok1 and not ok2:
            device["_max_temp_active"] = False
    elif indoor < (max_temp - 1) and active:
        # hysteresis: turn off 1°C below max to prevent rapid cycling
        device["_max_temp_active"] = False
        prev_mode = device.pop("_pre_autocool_mode", "OFF")
        prev_temp = device.pop("_pre_autocool_temp", None)
        if prev_mode in ("OFF", "FAN_ONLY", None):
            # was off or fan — just turn off
            _add_log(f"{name}: 🌡 {indoor}°C < max {max_temp}°C — auto off (restoring OFF)", "ok")
            ok = await _send_cmd(host, {"mode": "OFF"})
            if ok:
                ds["mode"] = "OFF"
            else:
                device.setdefault("_retry_queue", []).append({"mode": "OFF"})
                _add_log(f"{name}: max-temp guard recovery — off command failed, queued for retry", "warn")
        else:
            # restore previous mode and temp
            _add_log(f"{name}: 🌡 {indoor}°C < max {max_temp}°C — restoring {prev_mode}" +
                     (f" @ {prev_temp}°C" if prev_temp else ""), "ok")
            ok1 = await _send_cmd(host, {"mode": prev_mode})
            if ok1:
                ds["mode"] = prev_mode
            else:
                device.setdefault("_retry_queue", []).append({"mode": prev_mode})
                _add_log(f"{name}: max-temp guard recovery — mode restore failed, queued for retry", "warn")
            if prev_temp:
                ok2 = await _send_cmd(host, {"target_temperature": float(prev_temp)})
                if ok2:
                    ds["target_temperature"] = str(prev_temp)
                else:
                    device.setdefault("_retry_queue", []).append({"target_temperature": float(prev_temp)})
                    _add_log(f"{name}: max-temp guard recovery — temperature restore failed, queued for retry", "warn")

def _release_max_temp_guard(device: dict, by: str):
    """A schedule or user took control of the unit: the max-temp guard no
    longer owns it, so it must not later 'restore' its pre-guard mode
    (e.g. turn a scheduled COOL run OFF once the room drops below max-1)."""
    if not device.get("_max_temp_active"):
        return
    device["_max_temp_active"] = False
    device.pop("_pre_autocool_mode", None)
    device.pop("_pre_autocool_temp", None)
    _add_log(f"{device['name']}: 🌡 max-temp guard released ({by} took control)", "info")


# ── Scheduler ─────────────────────────────────────────────

# Must exceed the dongle's midea `period` (1s in firmware/packages/slwf-base.yaml),
# or the re-poll can read the pre-command value and trigger a needless retry.
VERIFY_DELAY_SECS = 1.5


async def _verify_temp_command(host: str, device: dict, name: str, target) -> bool:
    """After a target_temperature command reports success, re-poll the
    device and confirm it actually applied it, retrying once if not.

    Mirrors the browser-side check in hvac-dashboard.html's adjustTemp()
    (device reports X (expected Y) — retrying / corrected), which only
    protects manual dashboard clicks. This is the same protection for
    schedule-fired commands, which previously had none — _send_cmd only
    confirms the HTTP POST was accepted, not that the AC applied it."""
    try:
        target = float(target)
    except (TypeError, ValueError):
        return True

    await asyncio.sleep(VERIFY_DELAY_SECS)
    state = await _fetch_state(host)
    confirmed = state.get("target_temperature") if state else None
    try:
        confirmed = float(confirmed) if confirmed is not None else None
    except (TypeError, ValueError):
        confirmed = None

    if confirmed is None or abs(confirmed - target) < 0.5:
        return True

    _add_log(f"{name}: ⚠ device reports {confirmed}°C (expected {target}°C) — retrying", "warn")
    ok = await _send_cmd(host, {"target_temperature": target})
    if ok:
        _add_log(f"{name}: ↩ corrected → {target}°C", "ok")
        return True

    _add_log(f"{name}: correction failed — queued for retry", "err")
    if "_retry_queue" not in device:
        device["_retry_queue"] = []
    device["_retry_queue"].append({"target_temperature": target})
    return False


async def _eco_after_schedule(device: dict, sch: dict, commands: list):
    """A schedule's own ECO action already ran (sent last). Otherwise a
    mode/temp change re-applies a wanted ECO the unit dropped."""
    if sch.get("eco") in ("on", "off"):
        return
    if _commands_touch_climate(commands):
        await _maintain_eco(device, force=True)


def _build_schedule_commands(sch: dict) -> list:
    """Build the list of command dicts a schedule should send, given its
    power/mode/temp fields. Shared by _check_schedules and
    _check_missed_schedules to avoid the two copies drifting apart."""
    power = sch.get("power")
    mode = sch.get("mode")
    temp = sch.get("temp")
    eco = sch.get("eco")
    commands = []
    if power == "off":
        commands.append({"mode": "OFF"})
    else:
        if mode:
            commands.append({"mode": mode})
        if temp:
            commands.append({"target_temperature": temp})
        # last: the unit only honours a preset once it's running in the new mode
        if eco in ("on", "off"):
            commands.append({"eco": eco})
    return commands


# ── Sleep curve ───────────────────────────────────────────
# A COOL/HEAT schedule with an end time can carry sch["sleep"]: the setpoint
# drifts away from the schedule temp in steps (warmer in COOL, cooler in
# HEAT), holds, then steps back to the wake temp before end_time. The target
# is derived from the time of night, never from a step counter, so restarts,
# missed polls and an unreachable dongle all land on the right value.
# Any manual temperature or mode change stops the curve for that night.

SLEEP_MIN_TEMP, SLEEP_MAX_TEMP = 17.0, 30.0


def _sleep_window(sch: dict, fired: datetime.datetime) -> tuple:
    """(start, end) datetimes for the schedule window that started on `fired`'s date."""
    sh, sm = map(int, sch["time"].split(":"))
    eh, em = map(int, sch["end_time"].split(":"))
    start = fired.replace(hour=sh, minute=sm, second=0, microsecond=0)
    end = start.replace(hour=eh, minute=em)
    if end <= start:
        end += datetime.timedelta(days=1)
    return start, end


def _sleep_target(sch: dict, start: datetime.datetime, end: datetime.datetime,
                  now: datetime.datetime) -> float | None:
    """Setpoint the curve wants at `now`, or None outside the window. The rise
    takes n equal intervals (n = rise/step), stepping at the end of each; the
    return takes n+1, so the peak is held for at least one interval and the
    wake temp is reached one interval before end_time. Ramps are scaled down
    proportionally when they don't fit the window."""
    cfg = sch.get("sleep") or {}
    base = float(sch["temp"])
    sign = 1 if sch.get("mode") == "COOL" else -1
    step = float(cfg.get("step") or 0.5)
    peak = base + sign * abs(float(cfg.get("rise", 2.0)))
    wake = float(cfg["wake_temp"]) if cfg.get("wake_temp") is not None else base
    total = (end - start).total_seconds()
    rise_s = float(cfg.get("rise_hours", 2.0)) * 3600
    wake_s = float(cfg.get("wake_hours", 2.0)) * 3600
    if rise_s + wake_s > total > 0:
        k = total / (rise_s + wake_s)
        rise_s, wake_s = rise_s * k, wake_s * k
    t = (now - start).total_seconds()
    if t < 0 or t >= total:
        return None

    def ramp(a: float, b: float, frac: float, extra: int) -> float:
        n = round(abs(b - a) / step)
        if n == 0:
            return b
        k = min(n, int(frac * (n + extra)))
        return a + (1 if b > a else -1) * k * step

    if t < rise_s:
        v = ramp(base, peak, t / rise_s, 0)
    elif t < total - wake_s:
        v = peak
    else:
        v = ramp(peak, wake, (t - (total - wake_s)) / wake_s, 1)
    v = round(v * 2) / 2  # unit accepts 0.5°C steps
    return min(SLEEP_MAX_TEMP, max(SLEEP_MIN_TEMP, v))


def _start_sleep_curve(device: dict, sch: dict, fired: datetime.datetime, commands: list):
    """Called whenever a schedule fires. A schedule that sets mode/temp owns the
    unit: it starts its own curve, or ends any other schedule's curve."""
    if not any("mode" in c or "target_temperature" in c for c in commands):
        return
    if not sch.get("sleep") or not sch.get("end_time") or sch.get("power") == "off":
        if device.get("_sleep"):
            device["_sleep"] = None
        return
    try:
        start, end = _sleep_window(sch, fired)
    except Exception:
        return
    device["_sleep"] = {
        "sch_id": sch.get("id"), "start": start.isoformat(), "end": end.isoformat(),
        "mode": sch["mode"], "last": float(sch["temp"]), "seen": False, "stopped": False,
    }
    cfg = sch["sleep"]
    sign = "+" if sch["mode"] == "COOL" else "−"
    _add_log(f"{device['name']}: 🌙 sleep curve started ({sign}{cfg.get('rise', 2.0):g}°C, "
             f"until {sch['end_time']})", "info")


def _stop_sleep_curve(device: dict, why: str):
    sl = device.get("_sleep")
    if sl and not sl.get("stopped"):
        sl["stopped"] = True
        _add_log(f"{device['name']}: 🌙 sleep curve stopped — {why}", "info")


async def _check_sleep_curve(device: dict):
    sl = device.get("_sleep")
    if not sl or sl.get("stopped"):
        return
    now = datetime.datetime.now()
    try:
        start = datetime.datetime.fromisoformat(sl["start"])
        end = datetime.datetime.fromisoformat(sl["end"])
    except Exception:
        device["_sleep"] = None
        return
    if now >= end:
        device["_sleep"] = None
        return
    if _state["settings"].get("away_mode"):
        return
    sch = next((s for s in _state["schedules"] if s.get("id") == sl.get("sch_id")), None)
    if not sch or not sch.get("sleep") or not sch.get("enabled", True) or sch.get("temp") is None:
        device["_sleep"] = None
        return
    host, name = device["host"], device["name"]
    ds = _state["device_state"].get(host, {})
    if ds.get("error") or device.get("_stale"):
        return
    if device.get("lock_temp") or device.get("_max_temp_active"):
        return
    if ds.get("mode") == sl["mode"]:
        sl["seen"] = True
    elif sl.get("seen"):
        # only after the unit was seen in the schedule's mode, so a queued
        # (failed) schedule mode command doesn't read as a user change
        _stop_sleep_curve(device, f"mode changed to {ds.get('mode')}")
        return
    else:
        return
    target = _sleep_target(sch, start, end, now)
    if target is None or target == sl.get("last"):
        return
    if await _send_cmd(host, {"target_temperature": target}):
        ds["target_temperature"] = str(target)
        sl["last"] = target
        _add_log(f"{name}: 🌙 sleep curve → {target:g}°C", "info")
        await _verify_temp_command(host, device, name, target)
    # on failure `last` is unchanged, so the next poll simply retries


async def _check_schedules():
    if _state["settings"].get("away_mode"):
        return  # held; replayed by _away_off
    now = datetime.datetime.now()
    today = now.strftime("%Y-%m-%d")
    js_day = now.isoweekday() % 7  # Sun=0, Mon=1 ... Sat=6

    for sch in _state["schedules"]:
        if not sch.get("enabled", True):
            continue
        if js_day not in sch.get("days", []):
            continue
        try:
            sch_hh, sch_mm = map(int, sch["time"].split(":"))
        except Exception:
            continue
        sch_dt = now.replace(hour=sch_hh, minute=sch_mm, second=0, microsecond=0)
        if now < sch_dt:
            continue  # hasn't happened yet today
        # within a reasonable catch-up window so we don't fire hours-old triggers
        if (now - sch_dt).total_seconds() > 10 * 60:
            continue
        last_run = sch.get("last_run", "")
        if last_run and last_run.startswith(today):
            continue

        host = sch.get("device_host", "")
        device = next((d for d in _state["devices"] if d["host"] == host), None)
        if not device:
            _add_log(f"Schedule: device {host} not found", "warn")
            continue

        name = device["name"]
        _add_log(f"Schedule firing: {name} @ {sch['time']}", "info")

        power = sch.get("power")
        commands = _build_schedule_commands(sch)
        if any("mode" in c for c in commands):
            _release_max_temp_guard(device, "schedule")

        # send commands — queue any that fail for retry on next poll
        all_ok = True
        for cmd in commands:
            ok = await _send_action(host, cmd)
            if ok:
                if "eco" in cmd:
                    _add_log(f"{name}: scheduled 🌿 ECO {cmd['eco']}", "ok")
                if "mode" in cmd:
                    m = cmd["mode"]
                    if m == "OFF":
                        _add_log(f"{name}: scheduled off", "ok")
                    elif power == "on":
                        _add_log(f"{name}: scheduled on → {m}", "ok")
                    else:
                        _add_log(f"{name}: scheduled mode → {m}", "ok")
                if "target_temperature" in cmd:
                    _add_log(f"{name}: scheduled temp → {cmd['target_temperature']}°C", "ok")
                    verified = await _verify_temp_command(host, device, name, cmd["target_temperature"])
                    if not verified:
                        all_ok = False
            else:
                all_ok = False
                if "_retry_queue" not in device:
                    device["_retry_queue"] = []
                device["_retry_queue"].append(cmd)
                _add_log(f"{name}: schedule command failed — queued for retry: {cmd}", "warn")

        await _eco_after_schedule(device, sch, commands)
        _start_sleep_curve(device, sch, now, commands)

        if not all_ok:
            msg = f"{name}: schedule @ {sch['time']} partially failed — {len(device['_retry_queue'])} cmd(s) queued"
            _add_log(msg, "warn")
            await notify(msg, title="HVAC Schedule Failed")

        sch["last_run"] = f"{today} {_ts()}"

    # ── Check schedule end times ──────────────────────────────
    for sch in _state["schedules"]:
        end_time = sch.get("end_time")
        if not end_time or not sch.get("enabled", True):
            continue
        try:
            end_hh, end_mm = map(int, end_time.split(":"))
        except Exception:
            continue
        # for end times, check if yesterday's day is in the schedule
        # (handles overnight schedules like 20:45–06:45)
        start_time = sch.get("time", "00:00")
        is_overnight = end_time < start_time  # e.g. end=06:45 < start=20:45
        if is_overnight:
            check_day = (js_day - 1) % 7
        else:
            check_day = js_day
        if check_day not in sch.get("days", []):
            continue
        end_dt = now.replace(hour=end_hh, minute=end_mm, second=0, microsecond=0)
        if now < end_dt:
            continue  # hasn't happened yet
        if (now - end_dt).total_seconds() > 10 * 60:
            continue  # catch-up window exceeded
        last_end_run = sch.get("_last_end_run", "")
        if last_end_run and last_end_run.startswith(today):
            continue
        host = sch.get("device_host", "")
        device = next((d for d in _state["devices"] if d["host"] == host), None)
        if not device:
            continue
        name = device["name"]
        ok = await _send_cmd(host, {"mode": "OFF"})
        if ok:
            _add_log(f"Schedule end: {name} @ {end_time} — auto off", "ok")
        else:
            if "_retry_queue" not in device:
                device["_retry_queue"] = []
            device["_retry_queue"].append({"mode": "OFF"})
            _add_log(f"Schedule end: {name} @ {end_time} — failed, queued for retry", "warn")
        sch["_last_end_run"] = f"{today} {_ts()}"

async def _check_missed_schedules():
    """Fire any schedules that were missed while the API was down.
    Only fires if missed within the last MISSED_WINDOW_MINUTES minutes."""
    MISSED_WINDOW_MINUTES = 30
    if _state["settings"].get("away_mode"):
        return  # held; replayed by _away_off
    now = datetime.datetime.now()
    today = now.strftime("%Y-%m-%d")
    js_day = now.isoweekday() % 7

    for sch in _state["schedules"]:
        if not sch.get("enabled", True):
            continue
        if js_day not in sch.get("days", []):
            continue

        # parse schedule time
        try:
            sch_hh, sch_mm = map(int, sch["time"].split(":"))
        except Exception:
            continue

        sch_dt = now.replace(hour=sch_hh, minute=sch_mm, second=0, microsecond=0)
        if sch_dt > now:
            continue  # hasn't happened yet today

        # check if it was missed — last_run not today or before scheduled time
        last_run = sch.get("last_run", "")
        if last_run and last_run.startswith(today):
            continue  # already ran today

        # only fire if within the missed window
        missed_mins = (now - sch_dt).total_seconds() / 60
        if missed_mins > MISSED_WINDOW_MINUTES:
            continue

        host = sch.get("device_host", "")
        device = next((d for d in _state["devices"] if d["host"] == host), None)
        if not device:
            continue

        name = device["name"]
        _add_log(f"⚡ Missed schedule recovered: {name} @ {sch['time']} ({int(missed_mins)}m late)", "warn")

        commands = _build_schedule_commands(sch)
        if any("mode" in c for c in commands):
            _release_max_temp_guard(device, "schedule")

        for cmd in commands:
            ok = await _send_action(host, cmd)
            if not ok:
                if "_retry_queue" not in device:
                    device["_retry_queue"] = []
                device["_retry_queue"].append(cmd)
            elif "target_temperature" in cmd:
                await _verify_temp_command(host, device, name, cmd["target_temperature"])

        await _eco_after_schedule(device, sch, commands)
        _start_sleep_curve(device, sch, sch_dt, commands)

        sch["last_run"] = f"{today} {_ts()}"

    # ── Check for missed schedule END times (e.g. overnight shutoff) ──
    for sch in _state["schedules"]:
        end_time = sch.get("end_time")
        if not end_time or not sch.get("enabled", True):
            continue

        try:
            end_hh, end_mm = map(int, end_time.split(":"))
        except Exception:
            continue

        start_time = sch.get("time", "00:00")
        is_overnight = end_time < start_time
        check_day = (js_day - 1) % 7 if is_overnight else js_day
        if check_day not in sch.get("days", []):
            continue

        end_dt = now.replace(hour=end_hh, minute=end_mm, second=0, microsecond=0)
        if end_dt > now:
            continue  # hasn't happened yet

        last_end_run = sch.get("_last_end_run", "")
        if last_end_run and last_end_run.startswith(today):
            continue  # already ran today

        missed_mins = (now - end_dt).total_seconds() / 60
        if missed_mins > MISSED_WINDOW_MINUTES:
            continue

        host = sch.get("device_host", "")
        device = next((d for d in _state["devices"] if d["host"] == host), None)
        if not device:
            continue

        name = device["name"]
        _add_log(f"⚡ Missed schedule end recovered: {name} @ {end_time} ({int(missed_mins)}m late) — auto off", "warn")
        ok = await _send_cmd(host, {"mode": "OFF"})
        if not ok:
            if "_retry_queue" not in device:
                device["_retry_queue"] = []
            device["_retry_queue"].append({"mode": "OFF"})
        sch["_last_end_run"] = f"{today} {_ts()}"

    async with _lock:
        _save_raw(_state)


# ── AWAY mode ─────────────────────────────────────────────
# Short-term "everyone's out": turn every running unit off and remember how
# it was set; schedules are held (not fired) while away. On return each unit
# gets the latest schedule event that fell inside the away window (start →
# that schedule's settings, end → OFF), otherwise its pre-away snapshot.
# The max-temp guard keeps running while away.

AWAY_REPLAY_MAX_DAYS = 31


def _away_snapshot(device: dict) -> dict | None:
    """The user-intended state to restore, or None if the unit was off.
    Looks through the max-temp guard so its temporary mode isn't restored."""
    ds = _state["device_state"].get(device["host"], {})
    mode = ds.get("mode", "OFF")
    temp = ds.get("target_temperature")
    if device.get("_max_temp_active"):
        mode = device.get("_pre_autocool_mode") or "OFF"
        temp = device.get("_pre_autocool_temp")
    if mode in ("OFF", None):
        return None
    return {"mode": mode, "target_temperature": temp}


async def _away_on():
    s = _state["settings"]
    s["away_mode"] = True
    s["away_started_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    off = 0
    for d in _state["devices"]:
        d["_away_snapshot"] = _away_snapshot(d)
        _release_max_temp_guard(d, "AWAY")
        ds = _state["device_state"].setdefault(d["host"], {})
        if ds.get("mode", "OFF") in ("OFF", None):
            continue
        if await _send_cmd(d["host"], {"mode": "OFF"}):
            ds["mode"] = "OFF"
        else:
            d.setdefault("_retry_queue", []).append({"mode": "OFF"})
        off += 1
    _add_log(f"🚪 AWAY on — {off} unit(s) off, schedules held", "warn")


def _away_schedule_events(start: datetime.datetime, end: datetime.datetime) -> list:
    """(when, kind, sch) for every enabled schedule start/end in (start, end]."""
    events = []
    first = max(start.date(), end.date() - datetime.timedelta(days=AWAY_REPLAY_MAX_DAYS))
    days = (end.date() - first).days
    for sch in _state["schedules"]:
        if not sch.get("enabled", True):
            continue
        try:
            sh, sm = map(int, sch["time"].split(":"))
        except Exception:
            continue
        end_time = sch.get("end_time")
        eh = em = None
        if end_time:
            try:
                eh, em = map(int, end_time.split(":"))
            except Exception:
                end_time = None
        overnight = bool(end_time) and end_time < sch["time"]
        # include the day before the window so an overnight end inside it is seen
        for i in range(-1, days + 1):
            day = first + datetime.timedelta(days=i)
            if (day.isoweekday() % 7) not in sch.get("days", []):
                continue
            base = datetime.datetime.combine(day, datetime.time())
            on_at = base.replace(hour=sh, minute=sm)
            if start < on_at <= end:
                events.append((on_at, "start", sch))
            if end_time:
                off_at = base.replace(hour=eh, minute=em)
                if overnight:
                    off_at += datetime.timedelta(days=1)
                if start < off_at <= end:
                    events.append((off_at, "end", sch))
    events.sort(key=lambda e: e[0])
    return events


async def _away_off():
    s = _state["settings"]
    now = datetime.datetime.now()
    today = now.strftime("%Y-%m-%d")
    try:
        started = datetime.datetime.fromisoformat(s.get("away_started_at") or "")
    except ValueError:
        started = now
    s["away_mode"] = False
    s["away_started_at"] = None

    latest, latest_when = {}, {}
    for when, kind, sch in _away_schedule_events(started, now):
        latest[sch.get("device_host", "")] = (kind, sch)
        latest_when[sch.get("device_host", "")] = when
        # mark as handled so the normal checks don't fire them again today
        if when.strftime("%Y-%m-%d") == today:
            sch["last_run" if kind == "start" else "_last_end_run"] = f"{today} {_ts()}"

    for d in _state["devices"]:
        host, name = d["host"], d["name"]
        snap = d.pop("_away_snapshot", None)
        ds = _state["device_state"].setdefault(host, {})
        if host in latest:
            kind, sch = latest[host]
            _release_max_temp_guard(d, "schedule")
            if kind == "end":
                _add_log(f"{name}: AWAY off — schedule @ {sch['time']} ended while away, staying off", "info")
                commands = [{"mode": "OFF"}]
            else:
                _add_log(f"{name}: AWAY off — applying schedule @ {sch['time']}", "ok")
                commands = _build_schedule_commands(sch)
            for cmd in commands:
                if await _send_action(host, cmd):
                    if "mode" in cmd:
                        ds["mode"] = cmd["mode"]
                    if "target_temperature" in cmd:
                        await _verify_temp_command(host, d, name, cmd["target_temperature"])
                else:
                    d.setdefault("_retry_queue", []).append(cmd)
            if kind == "start":
                await _eco_after_schedule(d, sch, commands)
                _start_sleep_curve(d, sch, latest_when[host], commands)
            continue
        if not snap:
            continue
        _release_max_temp_guard(d, "AWAY")
        mode, temp = snap["mode"], snap.get("target_temperature")
        _add_log(f"{name}: AWAY off — restoring {mode}" + (f" @ {temp}°C" if temp else ""), "ok")
        if not await _send_cmd(host, {"mode": mode}):
            d.setdefault("_retry_queue", []).append({"mode": mode})
            continue
        ds["mode"] = mode
        if temp is not None:
            target = float(temp)
            if await _send_cmd(host, {"target_temperature": target}):
                await _verify_temp_command(host, d, name, target)
            else:
                d.setdefault("_retry_queue", []).append({"target_temperature": target})
        await _maintain_eco(d, force=True)
    _add_log("🏠 AWAY off — units restored, schedules resumed", "ok")


# ── Main background worker ────────────────────────────────

async def _background_worker():
    _add_log("Background worker started", "info")
    last_schedule_check = ""
    last_rate_update = ""
    last_nightly_reboot = ""

    # ── Startup retry with exponential backoff ────────────────
    # Wait for network before first real poll
    for attempt in range(8):
        if not _state["devices"]:
            break
        try:
            first = _state["devices"][0]
            async with httpx.AsyncClient(timeout=4) as client:
                r = await client.get(f"http://{first['host']}/{CLIMATE_PATHS[0]}")
                if r.status_code < 500:
                    _add_log("Network ready", "ok")
                    break
        except Exception:
            delay = min(2 ** attempt, 60)
            _add_log(f"Network not ready — retrying in {delay}s (attempt {attempt+1})", "warn")
            await asyncio.sleep(delay)

    # ── Check for missed schedules during downtime ────────────
    await _check_missed_schedules()

    while True:
        interval = 120  # safe default in case settings lookup fails below
        try:
            interval = _state["settings"].get("poll_interval", 60)

            # Poll all devices with jitter to avoid simultaneous requests
            for device in _state["devices"]:
                await _poll_device(device)
                await _check_max_temp(device)
                await _check_sleep_curve(device)
                await _check_eco_auto(device)
                await _maintain_eco(device)
                await _check_watchdog(device)
                await asyncio.sleep(0.5)  # jitter between devices

            await _maybe_fetch_weather()
            await _maybe_check_release_firmware()

            # Check schedules (once per minute)
            hhmm = datetime.datetime.now().strftime("%H:%M")
            if hhmm != last_schedule_check:
                last_schedule_check = hhmm
                await _check_schedules()
                await _check_maintenance()

            # Auto-update exchange rate daily at 06:00
            today = datetime.date.today().isoformat()
            if hhmm == "06:00" and today != last_rate_update:
                last_rate_update = today
                await _fetch_exchange_rate()

            # Nightly dongle reboot
            nightly_reboot_time = _state["settings"].get("nightly_reboot_time", "03:00")
            if nightly_reboot_time and hhmm == nightly_reboot_time and today != last_nightly_reboot:
                last_nightly_reboot = today
                _add_log("🔄 Nightly dongle reboot starting…", "info")
                for device in _state["devices"]:
                    host = device["host"]
                    name = device["name"]
                    paths = [
                        f"http://{host}/button/air_conditioner_restart/press",
                        f"http://{host}/button/Air%20Conditioner%20Restart/press",
                    ]
                    rebooted = False
                    # set before sending: the dongle may restart before it replies
                    device["_reboot_sent_at"] = time.time()
                    for path in paths:
                        try:
                            async with httpx.AsyncClient(timeout=5) as client:
                                r = await client.post(path)
                                if r.status_code < 300:
                                    rebooted = True
                                    break
                        except Exception:
                            pass
                    if rebooted:
                        _verbose(f"{name}: nightly reboot sent", "info")
                    else:
                        _add_log(f"{name}: nightly reboot failed — unreachable", "warn")
                    await asyncio.sleep(5)  # stagger 5s apart
                _add_log("🔄 Nightly dongle reboot complete", "ok")

            # Auto-end vacation mode if time limit exceeded
            s = _state["settings"]
            if s.get("vacation_mode") and s.get("vacation_started_at"):
                days_limit = s.get("vacation_days_limit", 14)
                if days_limit > 0:
                    try:
                        started = datetime.datetime.fromisoformat(s["vacation_started_at"])
                        elapsed_days = (_utcnow() - started).days
                        if elapsed_days >= days_limit:
                            _add_log(f"🌴 Vacation mode auto-ended after {elapsed_days} days", "warn")
                            # inline vacation off logic
                            s["vacation_mode"] = False
                            s["vacation_started_at"] = None
                            for d in _state["devices"]:
                                d["max_temp"] = d.pop("_pre_vacation_max_temp", None)
                                d.pop("_pre_vacation_mode", None)
                            for sch in _state["schedules"]:
                                if sch.pop("_vacation_paused", False):
                                    sch["enabled"] = True
                    except Exception:
                        pass

            # Save state after each cycle
            async with _lock:
                _save_raw(_state)

        except Exception as e:
            log.error(f"Worker error: {e}", exc_info=True)

        await asyncio.sleep(interval)
