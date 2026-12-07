"""Firmware "update available" from the latest GitHub release:
worker._check_release_firmware reads that tag's slwf-base.yaml version and
_latest_firmware() includes it."""

import time

import httpx

YAML = '''esphome:
  project:
    name: "SMLIGHT.SLWF-01Pro-Pro"
    version: "{v}"
'''


class _Resp:
    def __init__(self, status=200, json=None, text=""):
        self.status_code, self._json, self.text = status, json, text

    def json(self):
        return self._json

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("bad", request=None, response=None)


def _patch(mocker, tag="v2.7.0", version="1.2.0", api_status=200, exc=None, calls=None):
    async def fake_get(self, url, *a, **kw):
        if calls is not None:
            calls.append(url)
        if exc:
            raise exc
        if "api.github.com" in url:
            return _Resp(api_status, {"tag_name": tag})
        return _Resp(200, text=YAML.format(v=version))

    mocker.patch.object(httpx.AsyncClient, "get", fake_get)


async def test_reads_latest_release_yaml_version(worker_module, mocker):
    calls = []
    _patch(mocker, calls=calls)
    mocker.patch.object(worker_module, "YAML_FIRMWARE_VERSION", "1.1.2")
    assert await worker_module._check_release_firmware() == {"version": "1.2.0", "tag": "v2.7.0"}
    assert calls[0] == worker_module.RELEASE_API_URL
    assert calls[1].endswith("/v2.7.0/firmware/packages/slwf-base.yaml")
    assert any("1.2.0 available in release v2.7.0" in e["msg"] for e in worker_module._state["logs"])


async def test_release_version_makes_dongles_outdated(worker_module, mocker):
    _patch(mocker, version="1.2.0")
    mocker.patch.object(worker_module, "YAML_FIRMWARE_VERSION", "1.1.2")
    worker_module._state["device_state"] = {}
    await worker_module._check_release_firmware()
    st = worker_module._firmware_status({"name": "X", "version": "1.1.2"})
    assert st["firmware_latest"] == "1.2.0" and st["firmware_outdated"] is True


async def test_older_release_does_not_lower_latest_or_log(worker_module, mocker):
    _patch(mocker, version="1.1.0")
    mocker.patch.object(worker_module, "YAML_FIRMWARE_VERSION", "1.1.2")
    worker_module._state["device_state"] = {}
    await worker_module._check_release_firmware()
    assert worker_module._latest_firmware() == "1.1.2"
    assert not any("available in release" in e["msg"] for e in worker_module._state["logs"])


async def test_failure_keeps_last_value(worker_module, mocker):
    worker_module._release_firmware = {"version": "1.2.0", "tag": "v2.7.0"}
    _patch(mocker, exc=httpx.ConnectError("offline"))
    assert await worker_module._check_release_firmware() == {"version": "1.2.0", "tag": "v2.7.0"}
    _patch(mocker, api_status=404)
    assert await worker_module._check_release_firmware() == {"version": "1.2.0", "tag": "v2.7.0"}


async def test_maybe_check_throttles(worker_module, mocker):
    check = mocker.patch.object(worker_module, "_check_release_firmware", mocker.AsyncMock())
    worker_module._release_last_check = None
    await worker_module._maybe_check_release_firmware()
    worker_module._release_last_check = time.monotonic()
    await worker_module._maybe_check_release_firmware()
    assert check.await_count == 1
