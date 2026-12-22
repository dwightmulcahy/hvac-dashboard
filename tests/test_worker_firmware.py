"""Firmware identity: air_conditioner_firmware sensor, outdated flag, build
date, and skipping sensors older firmware can't have."""

import re
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

import worker


def test_yaml_firmware_version_read_from_base_package(worker_module):
    yaml = Path("firmware/packages/slwf-base.yaml").read_text()
    version = re.search(r'^\s+version:\s*"([^"]+)"', yaml, re.M).group(1)
    assert worker_module.YAML_FIRMWARE_VERSION == version


def test_yaml_firmware_version_missing_file(worker_module, tmp_path):
    assert worker_module._read_yaml_firmware_version(tmp_path / "nope.yaml") is None


def test_dockerfile_ships_base_package():
    """worker reads the version from the YAML at runtime — it must be in the image."""
    assert "COPY firmware/packages/slwf-base.yaml /app/firmware/packages/slwf-base.yaml" in Path("Dockerfile").read_text()
    assert "!firmware/packages/slwf-base.yaml" in Path(".dockerignore").read_text().splitlines()


@pytest.mark.parametrize("yaml_v,fleet,version,latest,outdated", [
    ("1.1.2", ["1.1.1"], "1.1.1", "1.1.2", True),     # repo ahead of every dongle
    ("1.1.2", ["1.1.2"], "1.1.2", "1.1.2", False),
    ("1.1.2", ["1.2.0"], "1.1.2", "1.2.0", True),     # a dongle flashed ahead of the image
    ("1.1.2", [], "1.3.0", "1.3.0", False),           # evaluated dongle itself is newest
    (None, ["1.1.1", "1.1.0"], "1.1.0", "1.1.1", True),  # YAML missing → fleet max
    (None, [], "1.1.0", "1.1.0", False),
    ("1.1.2", ["1.1.2"], None, "1.1.2", True),        # legacy (no sensor)
])
def test_latest_is_max_of_yaml_and_fleet(worker_module, mocker, yaml_v, fleet, version, latest, outdated):
    mocker.patch.object(worker_module, "YAML_FIRMWARE_VERSION", yaml_v)
    worker_module._state["device_state"] = {f"h{i}": {"firmware_version": v} for i, v in enumerate(fleet)}
    st = worker_module._firmware_status({"name": "X", "version": version} if version else None)
    assert st["firmware_latest"] == latest and st["firmware_outdated"] is outdated


def test_wifi_recovers_without_power_cycle():
    """Regression: wifi reboot_timeout 0s left dongles stuck in the fallback AP
    after a power outage (router back after the dongle) until power-cycled."""
    import re

    yaml = Path("firmware/packages/slwf-base.yaml").read_text()
    wifi = yaml.split("\nwifi:\n", 1)[1].split("\n\n", 1)[0]
    m = re.search(r"^  reboot_timeout: (\S+)", wifi, re.M)
    assert m and m.group(1) not in ("0s", "0min", "0"), "wifi reboot_timeout must be non-zero"
    assert re.search(r"^    ap_timeout: \S+", wifi, re.M), "fallback AP should wait for the router"


@pytest.mark.parametrize("raw,expected", [
    ("SMLIGHT.SLWF-01Pro-Pro 1.1.0", {"name": "SMLIGHT.SLWF-01Pro-Pro", "version": "1.1.0"}),
    ("  SMLIGHT.SLWF-01Pro-Pro 1.2.0-beta ", {"name": "SMLIGHT.SLWF-01Pro-Pro", "version": "1.2.0-beta"}),
    ("", None),
    (None, None),
])
def test_parse_firmware(worker_module, raw, expected):
    assert worker_module._parse_firmware(raw) == expected


@pytest.mark.parametrize("version,outdated", [("1.0.0", True), ("1.1.0", True), (worker.YAML_FIRMWARE_VERSION, False), ("1.10.0", False), (None, True)])
def test_firmware_status_outdated(worker_module, version, outdated):
    fw = {"name": "X", "version": version} if version else None
    st = worker_module._firmware_status(fw)
    assert st["firmware_outdated"] is outdated
    assert st["firmware_latest"] == max(worker_module.YAML_FIRMWARE_VERSION, version or "", key=worker_module._parse_version)


@pytest.mark.asyncio
async def test_poll_sets_firmware_fields_and_build_date(worker_module, mocker):
    mocker.patch.object(worker_module, "YAML_FIRMWARE_VERSION", "1.1.2")
    device = {"host": "ac1.local", "name": "LR", "_retry_queue": []}
    worker_module._state["devices"] = [device]
    mocker.patch.object(worker_module, "_fetch_state", AsyncMock(return_value={"mode": "COOL"}))
    mocker.patch.object(worker_module, "_fetch_sensors", AsyncMock(return_value={
        "firmware": {"state": "SMLIGHT.SLWF-01Pro-Pro 1.1.2"},
        "esphome_version": {"state": "2026.6.5 Sep 26 2026, 16:34:31"},
    }))
    await worker_module._poll_device(device)
    ds = worker_module._state["device_state"]["ac1.local"]
    assert ds["firmware_name"] == "SMLIGHT.SLWF-01Pro-Pro"
    assert ds["firmware_version"] == "1.1.2"
    assert ds["firmware_outdated"] is False
    assert ds["firmware_built"] == "Sep 26 2026, 16:34:31"
    assert ds["firmware_built_date"] == "2026-09-26"


@pytest.mark.asyncio
async def test_poll_legacy_firmware_is_outdated(worker_module, mocker):
    device = {"host": "ac1.local", "name": "LR", "_retry_queue": []}
    worker_module._state["devices"] = [device]
    mocker.patch.object(worker_module, "_fetch_state", AsyncMock(return_value={"mode": "COOL"}))
    mocker.patch.object(worker_module, "_fetch_sensors", AsyncMock(return_value={}))
    await worker_module._poll_device(device)
    ds = worker_module._state["device_state"]["ac1.local"]
    assert ds["firmware_version"] is None
    assert ds["firmware_outdated"] is True


class _Resp:
    def __init__(self, status, data=None):
        self.status_code = status
        self._data = data or {}

    def json(self):
        return self._data


def _fake_get(firmware_state, calls):
    async def get(self, url, *a, **kw):
        calls.append(url)
        if url.endswith("/text_sensor/air_conditioner_firmware") and firmware_state:
            return _Resp(200, {"state": firmware_state})
        if url.endswith("/text_sensor/air_conditioner_eco_status"):
            return _Resp(200, {"state": "ON"})
        return _Resp(404)
    return get


@pytest.mark.asyncio
async def test_fetch_sensors_skips_eco_status_on_older_firmware(worker_module, mocker):
    calls = []
    mocker.patch.object(httpx.AsyncClient, "get", _fake_get("SMLIGHT.SLWF-01Pro-Pro 1.0.0", calls))
    out = await worker_module._fetch_sensors("ac1.local")
    assert "eco_status" not in out
    assert not any("eco_status" in c for c in calls)


@pytest.mark.asyncio
async def test_fetch_sensors_reads_eco_status_on_current_firmware(worker_module, mocker):
    calls = []
    mocker.patch.object(httpx.AsyncClient, "get", _fake_get("SMLIGHT.SLWF-01Pro-Pro 1.1.0", calls))
    out = await worker_module._fetch_sensors("ac1.local")
    assert out["eco_status"]["state"] == "ON"
    assert out["firmware"]["state"].endswith("1.1.0")


@pytest.mark.asyncio
async def test_fetch_sensors_without_firmware_sensor_still_probes_eco(worker_module, mocker):
    """Unknown version (sensor missing or failed to read) must not hide ECO."""
    calls = []
    mocker.patch.object(httpx.AsyncClient, "get", _fake_get(None, calls))
    out = await worker_module._fetch_sensors("ac1.local")
    assert out["eco_status"]["state"] == "ON"


@pytest.mark.parametrize("raw,built,date,hash_", [
    ("2026.6.5 (config hash 0xbd538c66, built 2026-09-26 17:12:28 -0600)",
     "2026-09-26 17:12:28 -0600", "2026-09-26", "0xbd538c66"),
    ("2026.6.5 Sep 26 2026, 16:34:31", "Sep 26 2026, 16:34:31", "2026-09-26", None),
    ("2026.6.5", None, None, None),
    (None, None, None, None),
])
def test_parse_esphome_version(worker_module, raw, built, date, hash_):
    """Current ESPHome formats the build as '(config hash …, built …)'; the
    tile showed that whole string before this was parsed."""
    out = worker_module._parse_esphome_version(raw)
    assert out == {"firmware_built": built, "firmware_built_date": date, "firmware_config_hash": hash_}


def test_base_package_has_no_hardcoded_passwords():
    """Regression: the fallback hotspot password was committed to a public repo."""
    yaml = Path("firmware/packages/slwf-base.yaml").read_text()
    passwords = re.findall(r"^\s+password:\s*(.+?)\s*$", yaml, re.M)
    assert len(passwords) == 3  # wifi, fallback AP, OTA
    assert all(p.startswith("!secret ") for p in passwords)
