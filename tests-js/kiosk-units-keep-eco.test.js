"use strict";
/**
 * kiosk.html: kiosk-local °C/°F/both toggle, power-on-to-last-mode when a
 * temp is adjusted on an OFF unit, FAN mode (no KEEP), and the unit's ECO preset toggle.
 * Separate jsdom instance from kiosk.test.js so device fixtures and
 * localStorage start clean.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const fs = require("fs");
const { JSDOM } = require("jsdom");

const html = fs.readFileSync(
  path.join(__dirname, "..", "frontend", "kiosk.html"),
  "utf8",
);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

const dev = (host, name, extra, state) => ({
  host,
  name,
  btu: 24000,
  seer: 20,
  max_temp: null,
  beeper: "OFF",
  lock_temp: false,
  locked_target_temp: null,
  _stale: false,
  _max_temp_active: false,
  _firmware_version: "2026.7.0",
  ...extra,
  state: {
    current_temperature: "24.5",
    target_temperature: "25.5",
    outdoor_temp: 30,
    ...state,
  },
});

test("kiosk: temp units, power-on to last mode, FAN mode, KEEP, ECO", async (t) => {
  const devices = {
    devices: [
      dev(
        "off-heat.local",
        "Off Heat",
        { _last_active_mode: "HEAT" },
        { mode: "OFF", target_temperature: "22" },
      ),
      dev(
        "off-new.local",
        "Off New",
        { _last_active_mode: null },
        {
          mode: "OFF",
          target_temperature: "22",
          firmware_version: "1.0.0",
          firmware_outdated: true,
          firmware_latest: "1.1.0",
        },
      ),
      dev(
        "keep.local",
        "Kept",
        {
          eco_auto: true,
          eco_wanted: true,
          _last_active_mode: "COOL",
        },
        { mode: "COOL", target_temperature: "25.5", eco: true },
      ),
      dev(
        "fan.local",
        "Fan",
        { _last_active_mode: "FAN_ONLY" },
        { mode: "FAN_ONLY", eco: true, preset: "NONE" },
      ),
      dev("legacy.local", "Legacy", {}, { mode: "COOL", preset: "ECO" }),
    ],
  };
  let cmdCalls = [];
  let mockSchedules = [];
  const ecoCalls = [];
  const ok = (body) => ({ ok: true, status: 200, json: async () => body });
  let mockWeather = null;
  const mockFetch = async (url, opts) => {
    const u = String(url);
    if (u.endsWith("/api/"))
      return ok({ status: "ok", version: "v0", git_sha: "x" });
    if (u.includes("/api/weather"))
      return ok({ configured: !!mockWeather, location_name: "", weather: mockWeather });
    if (u.includes("/auth/login-pin"))
      return ok({
        ok: true,
        token: "tok",
        username: "op",
        role: "operator",
        must_change_password: false,
      });
    if (u.includes("/eco/")) {
      ecoCalls.push(u);
      const d = devices.devices.find((x) => u.includes(`/devices/${x.host}/`));
      if (d) d.state.eco = u.endsWith("/on"); // backend updates eco optimistically
      return ok({ ok: true });
    }
    if (u.includes("/cmd")) {
      cmdCalls.push({ url: u, params: JSON.parse(opts.body).params });
      return ok({ ok: true });
    }
    if (u.includes("/api/devices")) return ok(devices);
    if (u.includes("/api/settings"))
      return ok({ exchangeRate: 455, tiered: false, flatRate: 70 });
    if (u.includes("/api/schedules")) return ok({ schedules: mockSchedules });
    if (u.includes("/api/maintenance")) return ok({ maintenance: [] });
    if (u.includes("/api/usage/summary")) return ok({ devices: [] });
    return { ok: false, status: 404, json: async () => ({}) };
  };

  const dom = new JSDOM(html, {
    runScripts: "dangerously",
    pretendToBeVisual: true,
    url: "http://localhost/kiosk.html",
    beforeParse(window) {
      window.fetch = mockFetch;
    },
  });
  const { window } = dom;
  const $ = (s) => window.document.querySelector(s);
  const click = (el) =>
    el.dispatchEvent(new window.Event("click", { bubbles: true }));
  const tile = (host) => $(`.tile[data-host="${host}"]`);
  await wait(50);
  [..."4821", "enter"].forEach((d) =>
    click(
      [...window.document.querySelectorAll("[data-key]")].find(
        (b) => b.dataset.key === d,
      ),
    ),
  );
  await wait(150);

  // ── Temp unit toggle ─────────────────────────────────────────

  await t.test("defaults to both units", () => {
    assert.equal($("#unit-toggle").textContent, "°C·°F");
    assert.match(tile("off-heat.local").textContent, /24\.5°\/76°/);
  });

  await t.test(
    "tapping cycles both → C → F → both and re-renders tiles",
    () => {
      click($("#unit-toggle"));
      assert.equal($("#unit-toggle").textContent, "°C");
      assert.match(tile("off-heat.local").textContent, /24\.5°C/);
      assert.doesNotMatch(tile("off-heat.local").textContent, /°F/);
      click($("#unit-toggle"));
      assert.equal($("#unit-toggle").textContent, "°F");
      assert.match(tile("off-heat.local").textContent, /76°F/);
      assert.doesNotMatch(tile("off-heat.local").textContent, /°C/);
    },
  );

  await t.test("choice persists in localStorage", () => {
    assert.equal(window.localStorage.getItem("kiosk_temp_unit"), "F");
    click($("#unit-toggle"));
    assert.equal(window.localStorage.getItem("kiosk_temp_unit"), "both");
  });

  // ── FAN mode (KEEP removed) ──────────────────────────────────

  await t.test("tiles never show KEEP; target is the unit's setpoint", () => {
    const txt = tile("keep.local").textContent;
    assert.doesNotMatch(txt, /KEEP/);
    assert.match(txt, /→ 25\.5°/);
    assert.doesNotMatch(tile("keep.local").getAttribute("style"), /--keep/);
    assert.equal(window.keepActive, undefined);
  });

  await t.test("a unit in FAN_ONLY shows FAN on its tile", () => {
    assert.match(tile("fan.local").textContent, /\bFAN\b/);
    assert.doesNotMatch(tile("fan.local").textContent, /FAN_ONLY/);
  });

  await t.test(
    "detail mode bar is OFF/COOL/HEAT/FAN/AUTO and FAN sends FAN_ONLY",
    async () => {
      click(tile("off-heat.local"));
      await wait(30);
      const btns = [...window.document.querySelectorAll("[data-mode]")];
      assert.deepEqual(
        btns.map((b) => b.textContent),
        ["OFF", "COOL", "HEAT", "FAN", "AUTO"],
      );
      cmdCalls = [];
      click(btns[3]);
      await wait(30);
      assert.deepEqual(cmdCalls[0].params, { mode: "FAN_ONLY" });
      click($("#sub-header"));
      await wait(30);
      devices.devices[0].state.mode = "OFF";
    },
  );

  // ── Power on to last mode ────────────────────────────────────

  const adjustOnce = async (host) => {
    cmdCalls = [];
    click(tile(host));
    await wait(30);
    click($('[data-act="up"]'));
    await wait(700);
    click($("#sub-header"));
    await wait(30);
  };

  await t.test(
    "OFF unit powers on in its last active mode with the new temp",
    async () => {
      await adjustOnce("off-heat.local");
      assert.equal(cmdCalls.length, 1);
      assert.deepEqual(cmdCalls[0].params, {
        mode: "HEAT",
        target_temperature: 22.5,
      });
    },
  );

  await t.test(
    "OFF unit with no known last mode powers on in COOL",
    async () => {
      await adjustOnce("off-new.local");
      assert.deepEqual(cmdCalls[0].params, {
        mode: "COOL",
        target_temperature: 22.5,
      });
    },
  );

  await t.test(
    "ECO on: running unit only changes its target and keeps ECO intent",
    async () => {
      click(tile("keep.local"));
      await wait(30);
      assert.equal(window.document.querySelector("[data-eco-setpoint]"), null);
      assert.doesNotMatch($("#grid-detail").textContent, /ECO SETPOINT/);
      click($("#sub-header"));
      await wait(30);
      await adjustOnce("keep.local");
      assert.deepEqual(cmdCalls[0].params, { target_temperature: 26 });
      assert.equal(window.eval("devices.find((d) => d.host === 'keep.local').eco_wanted"), true);
    },
  );

  // ── ECO preset ──────────────────────────────────────────────

  await t.test("tile leaf follows eco_status (eco) over climate preset", () => {
    assert.match(tile("fan.local").innerHTML, /<svg/);
    const leafCount = (h) =>
      (tile(h).innerHTML.match(/M5 20c0-9/g) || []).length;
    assert.equal(leafCount("fan.local"), 1);
    assert.equal(leafCount("off-heat.local"), 0);
    assert.equal(
      leafCount("legacy.local"),
      1,
      "falls back to climate preset without eco_status sensor",
    );
  });

  await t.test(
    "detail ECO button reflects preset and calls eco/off then eco/on",
    async () => {
      click(tile("fan.local"));
      await wait(30);
      const btn = () => $('[data-act="eco"]');
      assert.match(btn().getAttribute("aria-label"), /ECO is on/);
      click(btn());
      await wait(30);
      assert.match(ecoCalls.at(-1), /\/devices\/fan\.local\/eco\/off$/);
      assert.match(btn().getAttribute("aria-label"), /ECO is off/);
      click($("#sub-header"));
      await wait(30);
      click(tile("off-heat.local"));
      await wait(30);
      click(btn());
      await wait(30);
      assert.match(ecoCalls.at(-1), /\/devices\/off-heat\.local\/eco\/on$/);
      click($("#sub-header"));
      await wait(30);
    },
  );

  // ── Firmware identity ───────────────────────────────────────

  await t.test(
    "detail footer shows firmware version, build date, and outdated marker",
    async () => {
      devices.devices[0].state.firmware_version = "1.1.0";
      devices.devices[0].state.firmware_outdated = false;
      devices.devices[0].state.firmware_built = "2026-09-26 17:12:28 -0600";
      devices.devices[0].state.firmware_built_date = "2026-09-26";
      await window.refreshAll();
      click(tile("off-heat.local"));
      await wait(30);
      let txt = $("#grid-detail").textContent;
      assert.match(txt, /fw 1\.1\.0/);
      assert.match(txt, /built 2026-09-26/);
      assert.doesNotMatch(txt, /config hash|17:12/);
      assert.doesNotMatch(txt, /⬆/);
      click($("#sub-header"));
      await wait(30);
      click(tile("off-new.local"));
      await wait(30);
      txt = $("#grid-detail").textContent;
      assert.match(txt, /fw 1\.0\.0 ⬆ 1\.1\.0/);
      click($("#sub-header"));
      await wait(30);
    },
  );

  // ── Schedules with ECO action ───────────────────────────────

  await t.test(
    "schedules view shows ECO actions (alone and with a mode)",
    async () => {
      const days = [0, 1, 2, 3, 4, 5, 6];
      const base = {
        device_host: "off-heat.local",
        device_name: "Off Heat",
        days,
        enabled: true,
        end_time: null,
      };
      mockSchedules = [
        {
          ...base,
          id: "1",
          time: "23:58",
          power: null,
          mode: null,
          temp: null,
          eco: "on",
        },
        {
          ...base,
          id: "2",
          time: "23:59",
          power: "on",
          mode: "COOL",
          temp: 24,
          eco: "off",
        },
      ];
      await window.refreshAll();
      window.showSub("schedules");
      window.renderSchedulesView();
      await wait(30);
      const txt = $("#schedules-view").textContent;
      assert.match(txt, /ECO on/);
      assert.match(txt, /COOL 24°\/75° · ECO off/);
      window.showSub("grid");
      await wait(30);
    },
  );

  // ── footer clock stays put ──

  await t.test("footer is a 1fr/auto/1fr grid so the clock can't drift", () => {
    const css = window.getComputedStyle($("#footer-meta"));
    assert.equal(css.display, "grid");
    assert.equal(css.gridTemplateColumns, "1fr auto 1fr");
  });

  await t.test("footer-meta fills remaining height; outdoor temp has its own element", () => {
    const css = window.getComputedStyle($("#footer-meta"));
    assert.notEqual(css.height, "26px");
    window.tickClock();
    const temp = $("#footer-outdoor-temp");
    assert.ok(temp);
    assert.doesNotMatch(temp.textContent, /outdoor/);
  });

  await t.test("no weather → dongle outdoor average, no conditions icon", async () => {
    mockWeather = null;
    await window.refreshAll();
    window.tickClock();
    assert.equal($("#footer-outdoor-icon").style.display, "none");
    const avg = window.fmtTempCompact(
      devices.devices.map((d) => d.state.outdoor_temp).filter((v) => v != null)
        .reduce((a, b, _, arr) => a + b / arr.length, 0),
    );
    assert.equal($("#footer-outdoor-temp").textContent, avg);
  });

  await t.test("Open-Meteo weather replaces dongle temp and shows a conditions icon", async () => {
    mockWeather = { temp_c: 12.3, code: 63, is_day: true, fetched_at: new Date().toISOString() };
    await window.refreshAll();
    window.tickClock();
    assert.equal($("#footer-outdoor-temp").textContent, window.fmtTempCompact(12.3));
    assert.equal($("#footer-outdoor-icon").style.display, "inline-flex");
    assert.equal($("#footer-outdoor").title, "Rain");
    assert.match($("#saver-sub").textContent + window.fmtOutdoorShort(), /12/);
  });

  await t.test("stale weather (>2h) falls back to dongle temp", async () => {
    mockWeather = { temp_c: 12.3, code: 0, is_day: true,
      fetched_at: new Date(Date.now() - 3 * 3600e3).toISOString().replace("Z", "") };
    await window.refreshAll();
    window.tickClock();
    assert.notEqual($("#footer-outdoor-temp").textContent, window.fmtTempCompact(12.3));
    assert.equal($("#footer-outdoor-icon").style.display, "none");
  });

  await t.test("tapping the outdoor area opens the forecast popup; close/backdrop dismiss", async () => {
    mockWeather = {
      temp_c: 27, code: 1, is_day: true, feels_c: 29.4, humidity: 78, wind_kmh: 12.5,
      fetched_at: new Date().toISOString(),
      hourly: Array.from({ length: 12 }, (_, i) => ({
        time: `2026-12-03T${String(8 + i).padStart(2, "0")}:00`, temp_c: 22 + i, code: 61,
        is_day: true, precip_prob: i === 0 ? 40 : 0,
      })),
      daily: Array.from({ length: 7 }, (_, i) => ({
        time: `2026-12-0${3 + i}`, code: 0, max_c: 31, min_c: 21.5, precip_prob: 80,
        sunrise: "2026-12-03T05:45", sunset: "2026-12-03T17:22",
      })),
    };
    await window.refreshAll();
    const pop = $("#weather-pop");
    assert.ok(!pop.classList.contains("open"));
    $("#footer-outdoor").click();
    assert.ok(pop.classList.contains("open"));
    assert.equal(pop.querySelectorAll('[data-wx="hourly"] .wx-cell').length, 12);
    const days = pop.querySelectorAll('[data-wx="daily"] .wx-cell');
    assert.equal(days.length, 7);
    assert.match(days[0].textContent, /Today/);
    assert.match(days[0].textContent, /80%/);
    assert.equal(pop.querySelector('[data-wx="temp"]').textContent, window.fmtTempCompact(27));
    assert.match(pop.textContent, /78%/);
    assert.match(pop.textContent, /13 km\/h/);
    // hour label reads the location-local digits, not a UTC-shifted Date
    assert.equal(window.wxHour("2026-12-03T08:00"),
      new Date(2000, 0, 1, 8).toLocaleTimeString(undefined, { hour: "numeric" }));
    assert.equal(window.wxDay("2026-12-04", 1),
      new Date(2026, 11, 4).toLocaleDateString(undefined, { weekday: "short" }));
    // tap inside the card keeps it open
    pop.querySelector('[data-wx="daily"]').click();
    assert.ok(pop.classList.contains("open"));
    pop.querySelector('[data-act="wx-close"]').click();
    assert.ok(!pop.classList.contains("open"));
    $("#footer-outdoor").click();
    pop.click(); // backdrop
    assert.ok(!pop.classList.contains("open"));
  });

  await t.test("forecast popup without a location shows setup hint", async () => {
    mockWeather = null;
    await window.refreshAll();
    $("#footer-outdoor").click();
    assert.match($("#weather-pop").textContent, /Set a location/);
    window.closeWeatherPopup();
  });

  await t.test("screensaver closes the forecast popup", async () => {
    $("#footer-outdoor").click();
    window.showScreensaver();
    assert.ok(!$("#weather-pop").classList.contains("open"));
  });

  await t.test("weatherIcon maps WMO codes, day/night", () => {
    const n = (c, d) => window.weatherIcon(c, d)[0];
    assert.equal(n(0, true), "sun");
    assert.equal(n(0, false), "moon");
    assert.equal(n(2, true), "cloud-sun");
    assert.equal(n(1, false), "cloud-moon");
    assert.equal(n(3, true), "cloud");
    assert.equal(n(45, true), "fog");
    assert.equal(n(55, true), "drizzle");
    assert.equal(n(81, true), "rain");
    assert.equal(n(73, true), "snow");
    assert.equal(n(95, true), "storm");
    assert.equal(window.weatherIcon(null, true), null);
  });

  await t.test(
    "kiosk ECO button shows 'armed' when wanted but dropped by the unit",
    async () => {
      devices.devices[0].eco_wanted = true;
      devices.devices[0].state.eco = false;
      await window.refreshAll();
      click(tile("off-heat.local"));
      await wait(30);
      assert.match(
        $('[data-act="eco"]').getAttribute("aria-label"),
        /ECO is armed/,
      );
      click($("#sub-header"));
      await wait(30);
    },
  );

  window.close();
});
