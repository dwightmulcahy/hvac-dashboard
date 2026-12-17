"use strict";
/**
 * hvac-dashboard.html unit tile: plain mode bar (KEEP removed), ECO doesn't
 * relabel the target, and the footer shows only "fw <version>" with details
 * in the tooltip.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const fs = require("fs");
const { JSDOM } = require("jsdom");

const html = fs.readFileSync(
  path.join(__dirname, "..", "frontend", "hvac-dashboard.html"),
  "utf8",
);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

const DEVICE = {
  host: "ac1.local",
  name: "Main LR",
  btu: 24000,
  seer: 20,
  max_temp: 30,
  beeper: "OFF",
  lock_temp: false,
  locked_target_temp: null,
  watchdog_minutes: 5,
  eco_auto: true,
  _max_temp_active: false,
  _retry_queue: [],
  _consecutive_failures: 0,
  state: {
    mode: "FAN_ONLY",
    current_temperature: 24.5,
    target_temperature: 25,
    outdoor_temp: 27,
    wifi_signal: -50,
    esphome_version:
      "2026.6.5 (config hash 0xbd538c66, built 2026-09-26 17:12:28 -0600)",
    firmware_name: "SMLIGHT.SLWF-01Pro-Pro",
    firmware_version: "1.1.0",
    firmware_latest: "1.1.0",
    firmware_outdated: false,
    firmware_built: "2026-09-26 17:12:28 -0600",
    firmware_built_date: "2026-09-26",
    firmware_config_hash: "0xbd538c66",
  },
};

const OFF_DEVICE = {
  ...DEVICE,
  host: "ac2.local",
  name: "A Very Long Bedroom Name",
  beeper: "ON",
  eco_auto: false,
  lock_temp: true,
  locked_target_temp: 23,
  state: { ...DEVICE.state, mode: "OFF", target_temperature: 23, eco: true },
};

test("dashboard unit tile: KEEP in mode bar, compact firmware line", async (t) => {
  const ok = (body) => ({ ok: true, status: 200, json: async () => body });
  const mockFetch = async (url) => {
    const u = String(url);
    if (u.endsWith("/api/"))
      return ok({ status: "ok", version: "v0", git_sha: "x", build: "" });
    if (u.includes("/auth/me"))
      return ok({
        role: "admin",
        username: "admin",
        must_change_password: false,
      });
    if (u.includes("/vacation")) return ok({ vacation_mode: false });
    if (u.includes("/devices")) return ok({ devices: [DEVICE, OFF_DEVICE] });
    if (u.includes("/schedules")) return ok({ schedules: [] });
    if (u.includes("/settings")) return ok({});
    if (u.includes("/logs")) return ok({ logs: [] });
    if (u.includes("/usage")) return ok({ devices: [] });
    if (u.includes("/maintenance")) return ok({ maintenance: [] });
    return { ok: false, status: 404, json: async () => ({}) };
  };
  const dom = new JSDOM(html, {
    runScripts: "dangerously",
    pretendToBeVisual: true,
    url: "http://localhost/hvac-dashboard.html",
    beforeParse(window) {
      window.fetch = mockFetch;
    },
  });
  const { window } = dom;
  await wait(150);
  const tile = window.document.querySelector("#tile-0");

  await t.test("tile rendered", () => assert.ok(tile, "tile-0 missing"));

  await t.test("running tile is tinted by mode, like the kiosk", () => {
    assert.ok(tile.classList.contains("m-FAN_ONLY"));
    assert.ok(tile.querySelector(".dot").classList.contains("d-FAN_ONLY"));
    const t1 = window.document.querySelector("#tile-1");
    assert.ok(![...t1.classList].some((c) => c.startsWith("m-")));
    assert.ok(t1.querySelector(".dot").classList.contains("d-off"));
  });

  await t.test("tileModeClass: plain when off, stale or unknown", () => {
    const c = (mode, stale) => window.tileModeClass({ stale, state: { mode } });
    assert.equal(c("COOL", false), "m-COOL");
    assert.equal(c("HEAT_COOL", false), "m-HEAT_COOL");
    assert.equal(c("OFF", false), "");
    assert.equal(c("COOL", true), "");
    assert.equal(c("BOGUS", false), "");
    assert.equal(window.tileModeClass({}), "");
  });

  await t.test("fan segment is a plain mode button (no KEEP)", () => {
    const fanBtn = [...tile.querySelectorAll("button")].find(
      (b) => b.getAttribute("onclick") === "setMode(0,'FAN_ONLY')",
    );
    assert.ok(fanBtn);
    assert.doesNotMatch(fanBtn.textContent, /keep/i);
    assert.equal(fanBtn.getAttribute("title"), null);
    assert.equal(window.keepActive, undefined);
    assert.doesNotMatch(tile.getAttribute("style"), /--keep/);
  });

  await t.test("footer shows 'fw 1.1.0' only; build details in tooltip", () => {
    const fw = [...tile.querySelectorAll("span[title]")].find((s) =>
      s.textContent.startsWith("fw "),
    );
    assert.equal(fw.textContent, "fw 1.1.0");
    assert.doesNotMatch(tile.textContent, /config hash/);
    assert.match(fw.getAttribute("title"), /Built 2026-09-26 17:12:28 -0600/);
    assert.match(fw.getAttribute("title"), /Config hash 0xbd538c66/);
  });

  // ── decluttered header ──
  const tile1 = window.document.querySelector("#tile-1");
  const headerButtons = (t) =>
    [...t.firstElementChild.querySelectorAll(":scope > div > button")].map(
      (b) => b.textContent.trim(),
    );

  await t.test("header keeps only −, +, ⋯ and power as buttons", () => {
    const btns = headerButtons(tile);
    assert.deepEqual(btns.slice(0, 3), ["−", "+", "⋯"]);
    assert.equal(btns.length, 4);
  });

  await t.test("⋯ menu holds beeper and lock with ✓ state", () => {
    const menu = window.document.querySelector("#tile-menu-1");
    const items = [...menu.querySelectorAll(".menu-item")].map((m) =>
      m.textContent.trim(),
    );
    assert.deepEqual(items, ["✓🔔 Beeper", "✓🔒 Locked at 23°C"]);
    assert.equal(menu.style.display, "");
    window.toggleTileMenu(1);
    assert.equal(menu.style.display, "block");
    window.closeTileMenus();
    assert.equal(menu.style.display, "none");
  });

  await t.test(
    "ECO and lock show as status icons after the name only when on",
    () => {
      const stats = [...tile1.querySelectorAll(".tstat")].map(
        (e) => e.textContent,
      );
      assert.deepEqual(stats, ["🌿", "🔒"]);
      assert.equal(tile.querySelectorAll(".tstat").length, 0);
    },
  );

  await t.test(
    "long name truncates via .uname with full name in tooltip",
    () => {
      const name = tile1.querySelector(".uname");
      assert.equal(name.getAttribute("title"), "A Very Long Bedroom Name");
    },
  );

  await t.test("off unit shows greyed target instead of 'off'", () => {
    const tdisp = tile1.querySelector(".tdisp");
    assert.doesNotMatch(tdisp.textContent, /off/);
    assert.match(tdisp.innerHTML, /var\(--text3\)/);
  });

  await t.test(
    "mode bar ends with an ECO leaf toggle reflecting ECO state",
    () => {
      const eco0 = tile.querySelector(".eco-seg");
      const eco1 = tile1.querySelector(".eco-seg");
      assert.equal(eco0.textContent.trim(), "🌿");
      assert.equal(eco0.getAttribute("onclick"), "toggleEco(0)");
      assert.equal(eco0.dataset.eco, "off");
      assert.equal(eco1.dataset.eco, "on");
      // enabled even while the unit is off, so ECO intent can still be changed
      assert.ok(!eco1.disabled);
    },
  );

  await t.test(
    "ecoState: on / armed / off from intent + reported state",
    () => {
      const st = (eco_wanted, eco) =>
        window.ecoState({ eco_wanted, state: { eco } });
      assert.equal(st(true, true), "on");
      assert.equal(st(true, false), "armed"); // unit dropped it (off, fan, mode/temp change)
      assert.equal(st(false, true), "off");
      assert.equal(st(null, true), "on"); // never toggled: follow the unit
      assert.equal(st(undefined, false), "off");
    },
  );

  await t.test(
    "ECO on: target shown as the plain setpoint, +/− carry no ECO warning",
    async () => {
      window.eval(
        "devices[1].state.mode='COOL';devices[1].state.eco=true;devices[1].eco_wanted=true;renderUnits();",
      );
      const t1 = window.document.querySelector("#tile-1");
      const tdisp = t1.querySelector(".tdisp");
      assert.doesNotMatch(tdisp.textContent, /ECO/);
      assert.doesNotMatch(tdisp.innerHTML, /var\(--eco\)/);
      const plus = [...t1.querySelectorAll("button")].find(
        (b) => b.getAttribute("onclick") === "adjustTemp(1,1)",
      );
      assert.equal(plus.getAttribute("title"), null);
    },
  );

  await t.test("schedule modal has no Temp + ECO On warning", () => {
    assert.equal(window.document.getElementById("sch-eco-hint"), null);
    assert.equal(window.updateSchEcoHint, undefined);
  });

  await t.test("adjusting temp keeps ECO intent", async () => {
    window.eval("devices[1].eco_wanted=true;");
    window.fetch = async (url) => (String(url).includes("/cmd") ? ok({ ok: true }) : mockFetch(url));
    window.adjustTemp(1, 1);
    assert.equal(window.eval("devices[1].eco_wanted"), true);
  });

  window.close();
});
