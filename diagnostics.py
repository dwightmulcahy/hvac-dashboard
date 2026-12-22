"""Small, bounded per-device journals persisted with the normal state snapshot."""
import math
import time

DEBUG_KEYS = ("reset_reason", "free_heap", "largest_free_block", "heap_fragmentation", "loop_time")
METRICS = ("wifi_signal", *DEBUG_KEYS[1:])
IDENTITY = ("firmware_version", "esphome_version", "mac_address")
SAMPLE_LIMIT = 288
EVENT_LIMIT = 100


def journal(device):
    return device.setdefault("_diagnostics", {"events": [], "samples": [], "latest": {}})


def event(record, kind, now, **details):
    record["events"].insert(0, {"kind": kind, "at": now, **details})
    del record["events"][EVENT_LIMIT:]


def connectivity(device, failure=None):
    record = journal(device)
    now = int(time.time())
    if failure:
        if "since" not in record:
            record["since"] = now
            event(record, "offline", now, cause=failure)
        record["failure"] = failure
    else:
        start = record.pop("since", None)
        record.pop("failure", None)
        if start is not None:
            event(record, "recovered", now, seconds=max(0, now - start))


def number(value):
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def observe(device, ds, sensors, reboot, scheduled=False):
    record = journal(device)
    latest = record["latest"]
    now = int(time.time())
    for key in DEBUG_KEYS:
        raw = sensors.get(key)
        if not isinstance(raw, dict):
            continue
        value = raw.get("value", raw.get("state"))
        if key == "reset_reason":
            if isinstance(value, str) and value.strip():
                ds[key] = value[:120]
        elif (n := number(value)) is not None and n >= 0:
            ds[key] = n
    if reboot:
        event(record, "scheduled reboot" if scheduled else "reboot", now,
              reason=ds.get("reset_reason") if "reset_reason" in sensors else None)
    for key in (*IDENTITY, *DEBUG_KEYS, "wifi_signal", "uptime_days"):
        if ds.get(key) is not None:
            latest[key] = ds[key]
    if "loop_time" in ds and "loop_time" in sensors:
        slow = ds["loop_time"] > 500
        if slow and not record.get("slow"):
            event(record, "slow loop", now, ms=ds["loop_time"])
        record["slow"] = slow
    # Keep gaps for missing metrics. Manual tests cannot crowd out history.
    values = [number(ds.get(k)) if k in sensors else None for k in METRICS]
    if any(v is not None for v in values):
        samples = record["samples"]
        if samples and samples[-1][0] // 300 == now // 300:
            samples.pop()
        samples.append([now, *values])
        del samples[:-SAMPLE_LIMIT]
        record["sampled"] = now
