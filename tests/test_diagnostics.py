import httpx
import pytest


def test_journal_bounds_and_gaps(monkeypatch, state_module):
    import diagnostics as diag

    device = {}
    clock = [0]
    monkeypatch.setattr(diag.time, "time", lambda: clock[0])
    diag.connectivity(device, "timeout")
    clock[0] = 15
    diag.connectivity(device, "connection refused")
    diag.connectivity(device)
    record = diag.journal(device)
    assert len(record["events"]) == 2
    assert record["events"][0]["seconds"] == 15
    assert "since" not in record and "failure" not in record
    for _ in range(2):
        diag.observe(device, {}, {"free_heap": {"value": "nan"}, "loop_time": {"value": 600}}, False)
    assert len(record["samples"]) == 1
    assert record["samples"][0][2] is None
    assert len(record["events"]) == 3
    for _ in range(310):
        clock[0] += 300
        diag.observe(device, {"wifi_signal": -52}, {"wifi_signal": {"value": -52}}, True)
    assert len(record["events"]) == 100
    assert len(record["samples"]) == 288


async def test_recovery_after_save(worker_module, state_module, mocker):
    w = worker_module
    device = {"host": "room.local", "name": "Room"}
    w._state["devices"] = [device]
    mocker.patch.object(w, "_fetch_state", side_effect=[{"mode": "OFF"}, None, {"mode": "OFF"}])
    mocker.patch.object(w, "_fetch_sensors", side_effect=[
        {"firmware": {"state": "SMLIGHT.SLWF-01Pro-Pro 1.1.3"}, "uptime_days": {"value": 2}},
        {"uptime_days": {"value": 0.01}, "reset_reason": {"value": "Software/System restart"},
         "free_heap": {"value": 42000}, "loop_time": {"value": 40}},
    ])
    await w._poll_device(device)
    await w._poll_device(device)
    state_module._save_raw(w._state)
    restored = state_module._load_raw()["devices"][0]
    assert restored["_diagnostics"]["latest"]["firmware_version"] == "1.1.3"
    await w._poll_device(restored)
    record = restored["_diagnostics"]
    assert [e["kind"] for e in record["events"]] == ["reboot", "recovered", "offline"]
    assert record["events"][0]["reason"] == "Software/System restart"
    assert record["samples"][-1][2] == 42000


@pytest.mark.parametrize("error,label", [(httpx.ReadTimeout("x"), "timeout"),
                                         (httpx.ConnectError("refused"), "connection refused"),
                                         (OSError(), "unreachable")])
async def test_error_classification(worker_module, mocker, error, label):
    mocker.patch.object(httpx.AsyncClient, "get", side_effect=error)
    mocker.patch.object(worker_module, "RETRY_DELAY_SECS", 0)
    device = {"name": "Room", "host": "room.local"}
    await worker_module._poll_device(device)
    assert device["_diagnostics"]["failure"] == label


def test_diagnostics_api(client, auth_headers, api_module):
    import diagnostics as diag

    device = {"host": "room.local", "name": "Room"}
    diag.connectivity(device, "timeout")
    api_module._state["devices"] = [device]
    assert client.get("/diagnostics").status_code == 401
    data = client.get("/diagnostics", headers=auth_headers).json()
    assert data["devices"][0]["failure"] == "timeout"
    assert "_diagnostics" not in client.get("/devices", headers=auth_headers).json()["devices"][0]


async def test_firmware_gates(worker_module, mocker):
    version = ["1.1.2"]

    async def get(self, url, **kwargs):
        value = "SMLIGHT.SLWF-01Pro-Pro " + version[0] if url.lower().endswith("firmware") else 123
        return httpx.Response(200, json={"value": value})

    mocker.patch.object(httpx.AsyncClient, "get", get)
    assert "loop_time" not in await worker_module._fetch_sensors("old.local")
    version[0] = "1.1.3"
    assert set(worker_module.DEBUG_KEYS) <= (await worker_module._fetch_sensors("new.local")).keys()


def test_discovery_retries_configured_host(client, auth_headers, api_module, mocker):
    api_module._state["devices"] = [{"host": "192.168.99.1", "name": "Room"}]
    attempts = []

    async def get(self, url, **kwargs):
        if url.endswith("/"):
            attempts.append(url)
            if attempts.count(url) == 1:
                raise httpx.ConnectTimeout("timeout")
        return httpx.Response(200, json={"mode": "COOL"})

    mocker.patch.object(httpx.AsyncClient, "get", get)
    mocker.patch("socket.gethostbyaddr", side_effect=OSError())
    data = client.get("/discover?subnet=192.168.99.0/30", headers=auth_headers).json()
    assert [item["ip"] for item in data["found"]] == ["192.168.99.1"]
    assert attempts.count("http://192.168.99.2/") == 1


@pytest.mark.parametrize("booted_after,kind,history", [
    (20, "scheduled reboot", "scheduled_reboot"),
    (7200, "reboot", "reboot"),
])
async def test_nightly_reboot_is_labelled(worker_module, mocker, booted_after, kind, history):
    w = worker_module
    now = 1_800_000_000
    mocker.patch.object(w.time, "time", return_value=now)
    device = {"host": "room.local", "name": "Room", "_reboot_sent_at": now - booted_after - 180}
    w._state["devices"] = [device]
    mocker.patch.object(w, "_fetch_state", return_value={"mode": "OFF"})
    # the poll right after boot has no uptime yet; the reboot must still be found
    mocker.patch.object(w, "_fetch_sensors", side_effect=[
        {"uptime_days": {"value": 1.0}}, {"uptime_days": {"value": None}}, {"uptime_days": {"value": 180 / 86400}},
    ])
    for _ in range(3):
        await w._poll_device(device, full=True)
    assert [e["kind"] for e in device["_diagnostics"]["events"]] == [kind]
    assert device["_health_history"][0]["event"] == history


@pytest.mark.parametrize("metric,bad,between,ok,label", [
    ("wifi_signal", -84, -78, -60, "weak Wi-Fi (-84 dBm)"),
    ("free_heap", 6000, 9000, 20000, "low free memory (6000 B)"),
    ("largest_free_block", 3000, 4500, 9000, "fragmented memory, largest block (3000 B)"),
])
def test_metric_alert_is_sustained_and_raised_once(monkeypatch, state_module, metric, bad, between, ok, label):
    import diagnostics as diag

    clock = [1_800_000_000]
    monkeypatch.setattr(diag.time, "time", lambda: clock[0])
    device = {}

    def sample(value):
        clock[0] += 300
        diag.observe(device, {metric: value}, {metric: {"value": value}}, False)
        return diag.health_changes(device)

    assert [sample(v) for v in (bad, bad, ok, bad, bad)] == [[]] * 5  # brief dips
    assert sample(bad) == [(True, label)]
    assert [sample(v) for v in (bad, between, between, between, ok, ok)] == [[]] * 6
    assert sample(ok) == [(False, label)]
    assert diag.journal(device)["alerts"] == {}


def test_metric_alert_ignores_gaps(monkeypatch, state_module):
    import diagnostics as diag

    clock = [1_800_000_000]
    monkeypatch.setattr(diag.time, "time", lambda: clock[0])
    device = {}
    for step in (0, 300, 7200):
        clock[0] += step
        diag.observe(device, {"wifi_signal": -90}, {"wifi_signal": {"value": -90}}, False)
    assert diag.health_changes(device) == []


def test_repeated_reboot_alert_excludes_scheduled(monkeypatch, state_module):
    import diagnostics as diag

    clock = [1_800_000_000]
    monkeypatch.setattr(diag.time, "time", lambda: clock[0])
    device = {}
    for _ in range(3):
        diag.observe(device, {}, {}, True, True)
    diag.observe(device, {}, {}, True)
    diag.observe(device, {}, {}, True)
    assert diag.health_changes(device) == []
    diag.observe(device, {}, {}, True)
    assert diag.health_changes(device) == [(True, "3 unexpected reboots in 24h")]
    assert diag.health_changes(device) == []
    clock[0] += 86401
    assert diag.health_changes(device) == [(False, "3 unexpected reboots in 24h")]


async def test_health_alert_reaches_webhook_once(worker_module, mocker):
    w = worker_module
    clock = [1_800_000_000]
    mocker.patch.object(w.time, "time", side_effect=lambda: clock[0])
    notify = mocker.patch.object(w, "notify", mocker.AsyncMock())
    mocker.patch.object(w, "_fetch_state", return_value={"mode": "OFF"})
    mocker.patch.object(w, "_fetch_sensors", return_value={"wifi_signal": {"value": "-85 dBm"}})
    device = {"host": "room.local", "name": "Room"}
    for _ in range(5):
        clock[0] += 300
        await w._poll_device(device, full=True)
    notify.assert_called_once_with("Room: ⚠ weak Wi-Fi (-85 dBm)", title="HVAC Dongle Health")
