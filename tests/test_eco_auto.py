"""ECO AUTO (per-device `eco_auto`, replaces KEEP): in COOL, ECO on once the
room is ECO_AUTO_BAND below target and off once it's that far above; HEAT is
mirrored. Acts only when the decision changes, so a manual ECO toggle holds
until the room crosses the band again. Presses are rate-limited and ECO is
never turned on in COOL below ECO_COOL_MIN_SETPOINT."""

import json

import pytest


def _device(worker_module, **kw):
    from state import DEVICE_DEFAULTS

    d = {**DEVICE_DEFAULTS, "_retry_queue": [], "host": "ac1.local", "name": "LR", "eco_auto": True, **kw}
    worker_module._state["devices"] = [d]
    return d


def _ds(worker_module, **kw):
    worker_module._state["device_state"]["ac1.local"] = {"target_temperature": "24", **kw}


@pytest.fixture
def eco_presses(worker_module, mocker):
    calls = []

    async def fake(host, state, *, remember=True):
        calls.append(state)
        if remember:
            worker_module._state["devices"][0]["eco_wanted"] = state == "on"
        return True

    mocker.patch.object(worker_module, "_send_eco", side_effect=fake)
    return calls


@pytest.mark.parametrize("mode,indoor,want", [
    ("COOL", "23.5", "on"), ("COOL", "24.5", "off"),
    ("HEAT", "24.5", "on"), ("HEAT", "23.5", "off"),
])
@pytest.mark.asyncio
async def test_direction_per_mode(worker_module, eco_presses, mode, indoor, want):
    d = _device(worker_module, eco_wanted=(want == "off"))
    _ds(worker_module, mode=mode, current_temperature=indoor, eco=(want == "off"))
    await worker_module._check_eco_auto(d)
    assert eco_presses == [want]
    assert d["eco_wanted"] is (want == "on")


@pytest.mark.asyncio
async def test_at_target_no_change(worker_module, eco_presses):
    d = _device(worker_module)
    _ds(worker_module, mode="COOL", current_temperature="24.0", eco=False)
    await worker_module._check_eco_auto(d)
    assert eco_presses == []


@pytest.mark.asyncio
async def test_acts_only_on_change_so_manual_toggle_holds(worker_module, eco_presses):
    d = _device(worker_module)
    _ds(worker_module, mode="COOL", current_temperature="23.0", eco=False)
    await worker_module._check_eco_auto(d)
    assert eco_presses == ["on"]
    d["eco_wanted"] = False  # user turned ECO off manually
    worker_module._state["device_state"]["ac1.local"]["eco"] = False
    await worker_module._check_eco_auto(d)
    assert eco_presses == ["on"]
    worker_module._state["device_state"]["ac1.local"]["current_temperature"] = "25.0"
    await worker_module._check_eco_auto(d)
    d["_eco_auto_pressed_at"] = None  # past the dwell window
    worker_module._state["device_state"]["ac1.local"]["current_temperature"] = "23.0"
    await worker_module._check_eco_auto(d)
    assert eco_presses == ["on", "on"]  # already off at 25 → no press; back below → on


@pytest.mark.asyncio
async def test_already_in_wanted_state_records_without_press(worker_module, eco_presses):
    d = _device(worker_module, eco_wanted=None)
    _ds(worker_module, mode="COOL", current_temperature="23.0", eco=True)
    await worker_module._check_eco_auto(d)
    assert eco_presses == []
    assert d["eco_wanted"] is True and d["_eco_auto_last"] is True


@pytest.mark.parametrize("extra,ds_extra", [
    ({"eco_auto": False}, {}),
    ({"_max_temp_active": True}, {}),
    ({"_stale": True}, {}),
    ({}, {"mode": "FAN_ONLY"}),
    ({}, {"mode": "OFF"}),
    ({}, {"error": "timeout"}),
    ({}, {"current_temperature": None}),
])
@pytest.mark.asyncio
async def test_skipped(worker_module, eco_presses, extra, ds_extra):
    d = _device(worker_module, **extra)
    _ds(worker_module, **{"mode": "COOL", "current_temperature": "22.0", "eco": False, **ds_extra})
    await worker_module._check_eco_auto(d)
    assert eco_presses == []


@pytest.mark.asyncio
async def test_skipped_while_away(worker_module, eco_presses):
    d = _device(worker_module)
    worker_module._state["settings"]["away_mode"] = True
    _ds(worker_module, mode="COOL", current_temperature="22.0", eco=False)
    await worker_module._check_eco_auto(d)
    assert eco_presses == []


@pytest.mark.asyncio
async def test_failed_press_retried_next_poll(worker_module, mocker):
    calls = []

    async def fail(host, state, *, remember=True):
        calls.append(state)
        return False
    mocker.patch.object(worker_module, "_send_eco", side_effect=fail)
    d = _device(worker_module)
    _ds(worker_module, mode="COOL", current_temperature="22.0", eco=False)
    await worker_module._check_eco_auto(d)
    await worker_module._check_eco_auto(d)
    assert calls == ["on", "on"]


@pytest.mark.parametrize("indoor", ["23.6", "24.0", "24.4"])
@pytest.mark.asyncio
async def test_inside_band_no_change(worker_module, eco_presses, indoor):
    d = _device(worker_module)
    _ds(worker_module, mode="COOL", current_temperature=indoor, eco=False)
    await worker_module._check_eco_auto(d)
    assert eco_presses == []


@pytest.mark.asyncio
async def test_no_flapping_across_overnight_readings(worker_module, eco_presses, mocker):
    # regression: 23.5/24.5 readings around a 24°C target flipped ECO ~25×/night
    clock = [1000.0]
    mocker.patch.object(worker_module.time, "time", side_effect=lambda: clock[0])
    d = _device(worker_module)
    _ds(worker_module, mode="COOL", current_temperature="23.0", eco=False)
    for reading in ["23.0", "24.5", "23.5", "25.0", "25.0"]:
        worker_module._state["device_state"]["ac1.local"]["current_temperature"] = reading
        await worker_module._check_eco_auto(d)
        clock[0] += 240  # 4-min polls
    assert eco_presses == ["on"]  # 24.5/25.0 arrived inside the dwell window
    clock[0] += worker_module.ECO_AUTO_MIN_DWELL_SECS
    await worker_module._check_eco_auto(d)
    assert eco_presses == ["on", "off"]


@pytest.mark.asyncio
async def test_cool_below_min_setpoint_never_enables_eco(worker_module, eco_presses):
    # regression: ECO on at a 22°C COOL target made the unit raise it to 24°C
    d = _device(worker_module)
    _ds(worker_module, mode="COOL", current_temperature="21.0", target_temperature="22", eco=False)
    await worker_module._check_eco_auto(d)
    await worker_module._check_eco_auto(d)
    assert eco_presses == []
    assert d["_eco_auto_blocked"] == 22.0
    # HEAT is unaffected
    _ds(worker_module, mode="HEAT", current_temperature="23.0", target_temperature="22", eco=False)
    await worker_module._check_eco_auto(d)
    assert eco_presses == ["on"]


@pytest.mark.asyncio
async def test_maintain_eco_skips_cool_below_min_setpoint(worker_module, mocker):
    send = mocker.patch.object(worker_module, "_send_eco", return_value=True)
    d = _device(worker_module, eco_wanted=True)
    _ds(worker_module, mode="COOL", current_temperature="23.0", target_temperature="22", eco=False)
    await worker_module._maintain_eco(d, force=True)
    await worker_module._maintain_eco(d)
    send.assert_not_called()


def test_device_config_accepts_eco_auto(client, auth_headers, api_module):
    r = client.post("/devices", headers=auth_headers,
                    json={"host": "ac1.local", "name": "LR", "eco_auto": True})
    assert r.json()["ok"]
    assert api_module._state["devices"][0]["eco_auto"] is True


def test_load_migrates_keep_mode_to_eco_auto(state_module, temp_data_file):
    temp_data_file.write_text(json.dumps({"devices": [
        {"host": "a", "keep_mode": True, "_keep_paused": True, "_keep_target": 23, "eco_targets": {"COOL": 24}},
        {"host": "b", "keep_mode": False},
    ]}))
    a, b = state_module._load_raw()["devices"]
    assert a == {"host": "a", "eco_auto": True}
    assert b == {"host": "b", "eco_auto": False}


def test_restore_migrates_keep_mode(client, auth_headers, api_module):
    client.post("/restore", headers=auth_headers, json={"devices": [{"host": "a", "name": "A", "keep_mode": True}]})
    d = api_module._state["devices"][0]
    assert d["eco_auto"] is True and "keep_mode" not in d
