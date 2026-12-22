"""Small, bounded per-device journals persisted with the normal state snapshot."""
import math
import time

DEBUG_KEYS = ("reset_reason", "free_heap", "largest_free_block", "heap_fragmentation", "loop_time")
METRICS = ("wifi_signal", *DEBUG_KEYS[1:])
IDENTITY = ("firmware_version", "esphome_version", "mac_address")
SAMPLE_LIMIT = 288
EVENT_LIMIT = 100

# Health alerts. A metric must be bad in ALERT_SAMPLES consecutive samples
# (~10-15 min) to raise one, and past the separate "ok" level in as many to
# clear it, so a value hovering at the limit doesn't alert repeatedly.
ALERT_SAMPLES = 3
ALERT_SAMPLE_WINDOW_SECS = 1200
METRIC_ALERTS = {  # key: (metric, bad at or below, ok at or above, label, unit)
    "weak_wifi": ("wifi_signal", -80, -75, "weak Wi-Fi", "dBm"),
    "low_heap": ("free_heap", 8192, 10240, "low free memory", "B"),
    "low_block": ("largest_free_block", 4096, 5120, "fragmented memory, largest block", "B"),
}
REBOOT_ALERT_COUNT = 3        # unscheduled reboots within REBOOT_WINDOW_SECS
REBOOT_CLEAR_COUNT = 1
REBOOT_WINDOW_SECS = 86400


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


def _metric_level(samples, column, bad, ok, now):
    """True = sustained bad, False = sustained ok, None = undecided."""
    recent = samples[-ALERT_SAMPLES:]
    if len(recent) < ALERT_SAMPLES or now - recent[0][0] > ALERT_SAMPLE_WINDOW_SECS:
        return None
    values = [row[column] for row in recent]
    if any(v is None for v in values):
        return None
    if all(v <= bad for v in values):
        return True
    return False if all(v >= ok for v in values) else None


def health_changes(device):
    """Update record["alerts"] ({key: {"at", "text"}}) and return the changes
    as (raised, text) pairs. Each condition is raised once until it clears."""
    record = journal(device)
    alerts = record.setdefault("alerts", {})
    now = int(time.time())
    samples = record["samples"]
    checks = []
    for key, (metric, bad, ok, label, unit) in METRIC_ALERTS.items():
        column = METRICS.index(metric) + 1
        level = _metric_level(samples, column, bad, ok, now)
        text = f"{label} ({samples[-1][column]:g} {unit})" if level is not None else ""
        checks.append((key, level, text))
    reboots = sum(e["kind"] == "reboot" and now - e["at"] <= REBOOT_WINDOW_SECS for e in record["events"])
    level = True if reboots >= REBOOT_ALERT_COUNT else False if reboots <= REBOOT_CLEAR_COUNT else None
    checks.append(("reboots", level, f"{reboots} unexpected reboots in 24h"))

    changes = []
    for key, level, text in checks:
        if level is True and key not in alerts:
            alerts[key] = {"at": now, "text": text}
            changes.append((True, text))
        elif level is False and key in alerts:
            changes.append((False, alerts.pop(key)["text"]))
    return changes
