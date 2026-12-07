# CLAUDE.md

Self-hosted dashboard + wall kiosk for Innovair mini-splits controlled via SMLIGHT SLWF-01pro ESPHome dongles (Midea serial protocol). FastAPI backend, runs 24/7 in Docker on a QNAP NAS. All automation runs server-side in `worker.py`.

Deeper docs (read before non-trivial changes):
- `docs/ARCHITECTURE.md` — module map, one-way dependency graph, refactor history
- `docs/TESTING.md` — test suites, coverage command
- `docs/KIOSK.md` — Raspberry Pi kiosk setup

## Commands

```bash
pip install -r requirements-dev.txt --break-system-packages
pytest                          # backend suite (asyncio_mode=auto)
ruff check .                    # lint gate in CI; do NOT run `ruff format` repo-wide
npm ci && npm run test:js       # JS suites (node --test tests-js/*.test.js)
npm run lint:js                 # eslint, scoped to tests-js/ only
```

## Layout

- Backend: `logging_config.py` → `state.py` → `auth.py` / `maintenance_logic.py` / `notify.py` → `worker.py` → `routers/*.py` → `api.py`. Imports only go down this chain; `worker.py` never imports from `routers/`. Routers may import from `worker.py`.
- Frontend: `frontend/hvac-dashboard.html`, `frontend/kiosk.html` — single-file, no build step, zero runtime deps. Don't run eslint/prettier on them.
- Firmware: `firmware/packages/slwf-base.yaml` (current base package, per-device files include it, e.g. `firmware/ac-guest-living-room.yaml`); other `firmware/*.yaml` are older configs. Entity names = REST paths the backend uses. No `api:` (no Home Assistant). Validate with `esphome config`.
- Tests: `tests/` (pytest), `tests-js/` (node test runner; `extract.js` pulls pure functions out of the HTML via sentinel comments).

## Rules / gotchas

- **New module importing `_state`** → add it to the reload list in `tests/conftest.py`'s `api_module` fixture AND the copy in `tests/test_api_lifespan.py`, or tests break order-dependently.
- **ruff target is py313, not py314** — py314 formatter corrupts `except (A, B):`. See `pyproject.toml`.
- **Device commands can silently not apply.** An HTTP 2xx from the dongle does not mean the unit changed state (e.g. temp sent right after a mode change). Any code path that sets `target_temperature` must go through `worker._verify_temp_command` (re-poll after `VERIFY_DELAY_SECS`=1.5s — must exceed the firmware's midea `period: 1s` — retry once, else `_retry_queue`; test fixtures set it to 0). Currently wired into `_check_schedules`, `_check_missed_schedules`, and `/cmd` in `routers/devices_control.py`. The dashboard's `adjustTemp()` has its own client-side equivalent (`VERIFY_DELAY_MS`).
- **ECO AUTO** (`worker._check_eco_auto`, per-device `eco_auto`, COOL/HEAT only; replaced KEEP mode, `state._migrate_device` maps old `keep_mode` → `eco_auto` on load/restore): COOL → ECO on once `current_temperature` ≤ target − `ECO_AUTO_BAND` (0.5°C), off once ≥ target + band (HEAT mirrored), no change inside the band. Acts only when the decision changes (`_eco_auto_last`), via `_send_eco(remember=True)`, so a manual ECO toggle holds until the room crosses the band again; presses ≥ `ECO_AUTO_MIN_DWELL_SECS` (20 min) apart (`_eco_auto_pressed_at`) so the inverter can settle (toggling ECO causes no hardware wear). Skipped while AWAY / max-temp guard / stale / error.
- **ECO** is the unit's own preset: `POST /devices/{host}/eco/{on|off}` presses firmware buttons `eco_on`/`eco_off`; schedules can set it (`eco: on|off`, sent last as `{"eco": ...}`, dispatched by `worker._send_action` — also used for the retry queue); intent persists in `device.eco_wanted` (set by `_send_eco(remember=True)` from the endpoint/schedules): the unit drops ECO on any mode/temp change and in OFF/FAN_ONLY. **ECO raises a COOL setpoint below `ECO_COOL_MIN_SETPOINT` (24°C) to 24°C** and the unit keeps it after ECO goes off (observed: ECO AUTO press at a 22°C target → 24°C). At or above 24°C (and in HEAT) ECO and an explicit temperature coexist. `_eco_bumps_setpoint` gates every automatic press: ECO AUTO won't turn ECO on and `_maintain_eco` won't re-press in COOL below 24°C. `worker._maintain_eco` re-presses eco_on after mode/temp changes from /cmd, schedules and AWAY restore (`force=True`) or when a poll shows it off (max `ECO_REAPPLY_MAX_TRIES` per mode); skipped while `lock_temp` is on. Frontends show `ecoState(d)` on/armed/off; state comes from text sensor `eco_status` (ON/OFF → `device_state.eco`), falling back to the climate `preset` field on firmware without it.
- **Firmware version:** bump `esphome.project.version` in `firmware/packages/slwf-base.yaml` on every firmware change; that's the only place. The Dockerfile copies the file into the image and `worker.YAML_FIRMWARE_VERSION` reads it at import; `worker._latest_firmware()` = max of it and every dongle's reported version (so a dongle flashed ahead of the image isn't outdated) → `firmware_latest`. Dongles report it via `text_sensor/air_conditioner_firmware` → `device_state.firmware_version` / `firmware_outdated` (no sensor = legacy = outdated). Sensors added in a firmware version go in `worker.MIN_FIRMWARE_FOR` so older dongles aren't probed for them.
- **Dongle HTTP** (`worker.py`): all dongle requests go through `_request` (timed → `_http_stats`, surfaced as `http_ms_*` in device_state and `/health`) and `_resolve` (per-host cache of which entity path works, 404-missing entities re-probed after `PATH_MISS_TTL_SECS`). Timeouts are short (`HTTP_TIMEOUT`, `POLL_ATTEMPTS`=2); a transport error raises `DongleUnreachable` and aborts the rest of that host's round. Commands use `_post_command` (one retry). The dongle closes every connection, so a shared keep-alive client wouldn't help. Diagnostic sensors (`DIAGNOSTIC_SENSOR_PATHS` + firmware) are read every `DIAGNOSTIC_INTERVAL_SECS`, on first poll, after reconnect, or `_poll_device(full=True)`; otherwise `DIAGNOSTIC_FIELDS` carry over. Never fire concurrent requests at one dongle.
- **AWAY** (`POST /away/{on|off}`, kiosk door button/banner, `settings.away_mode`): on → `worker._away_on` snapshots each running unit's user-intended mode/temp into `device._away_snapshot` (through the guard), turns it off, and `_check_schedules`/`_check_missed_schedules` return early. Off → `_away_off`: per unit, the latest schedule start/end inside the away window wins (start → its commands, end → OFF, marked `last_run`/`_last_end_run`), else the snapshot is restored (mode, temp, then ECO re-pressed when `eco_wanted`). Max-temp guard keeps running. Refused (409) while vacation is on.
- **Sleep curve** (`sch["sleep"]` = `models.SleepCurve`: rise/rise_hours/wake_hours/wake_temp/step; requires end_time, mode COOL/HEAT, temp, not power off — 422 otherwise): a firing schedule calls `worker._start_sleep_curve` → `device._sleep` {sch_id, start, end, mode, last, seen, stopped}; a mode/temp schedule without a curve clears it. `_check_sleep_curve` (per poll) derives the target from time-of-night via pure `_sleep_target` (COOL warmer / HEAT cooler; rise n=rise/step intervals, return n+1 so wake temp lands one interval before end; ramps scale to fit), sends only on change, verifies. Skipped while AWAY / temp lock / guard active. Stops for the night on any `/cmd` mode/temp or a mode change after the schedule mode was seen. Dashboard `sleepCurvePoints`/`fmtSleepCurve` (TESTABLE `sleep-curve`) mirror it for the preview — change both together.
- **Weather** (Open-Meteo, free/no key): location = `settings.weather_lat/lon/location_name` (dashboard Settings → General → LOCATION, search via `GET /weather/geocode` → `worker._geocode`). `worker._maybe_fetch_weather` (per loop, every `WEATHER_INTERVAL_SECS`=900) → `_fetch_weather` → `_state["weather"]` {temp_c, code (WMO), is_day, feels_c, humidity, wind_kmh, hourly[12] {time, temp_c, code, is_day, precip_prob}, daily[7] {time, code, max_c, min_c, precip_prob, sunrise, sunset}, lat, lon, fetched_at UTC}; forecast times are location-local (`timezone=auto`), the kiosk reads their digits rather than parsing through its own TZ; PUT /settings refetches when lat/lon change; failure keeps the last reading. Kiosk reads `GET /weather` each refresh: footer conditions icon (`weatherIcon`) + temp; tapping it opens `#weather-pop` (`renderWeatherPopup`: current + 12h + 7-day, auto-closes after `INFO_IDLE_SECONDS`, closes on screensaver/relock); screensaver uses it too. Missing or >2h old → falls back to the dongles' outdoor-coil average. Per-unit OUTDOOR stat card still shows that unit's own sensor.
- `_verify_temp_command` sleeps inside the sequential worker loop; many devices firing in the same minute add ~1.5s each.

## Conventions

- Conventional commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:` …) — `git-cliff` builds release notes from them (`cliff.toml`).
- The owner handles merging to `release` and tagging.
- Every fix gets a regression test; keep the suite green before committing.
- Responses: terse, factual, compact diffs only, ≤3 bullets of reasoning, ask instead of speculating.

## Git workflow (applies to every change)

1. **One PR per change.** Every change goes through its own pull request and is merged only after CI passes. If CI fails, keep fixing it on the same branch until it is green.
2. **Merge order.** When several PRs are open, merge them in a deliberate order (dependencies first), rebasing each onto the updated default branch before merging.
3. **Conventional Commits.** Commit messages and PR titles use `feat:`, `fix:`, `docs:`, `test:`, `ci:`, `build:`, `refactor:`, `chore:` … (release notes and version bumps are built from them).
4. **No direct commits to the default branch.** It only changes by merging or rebasing PRs.
5. **Claude merges, rebases and fixes its own PRs.** No need to ask. After pushing, open the PR via REST (`gh api repos/dwightmulcahy/hvac-dashboard/pulls -f title=… -f head=… -f base=main -f body=…`; GraphQL/`gh pr create` is blocked in Claude sessions). If CI fails, fix it on the same branch; if the PR falls behind or conflicts with `main`, rebase it and force-push the branch (`--force-with-lease`). Once every check run passes (`gh api repos/dwightmulcahy/hvac-dashboard/commits/<sha>/check-runs`), merge it as a **squash** whose commit message is a Conventional Commit (normally the PR title plus its number, e.g. `feat: add X (#12)`): `gh api -X PUT repos/dwightmulcahy/hvac-dashboard/pulls/<n>/merge -f merge_method=squash -f commit_title="feat: add X (#12)"`. Never a merge commit or a plain rebase-merge. A check stuck as in progress after its workflow run finished can be cleared by re-running that run. Never merge with failing or pending checks.
