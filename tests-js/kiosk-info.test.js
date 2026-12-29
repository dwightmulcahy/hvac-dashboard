"use strict";
/**
 * kiosk.html Info screens: plugin list → Info button, view.js loading, stale
 * and error states, a throwing view, swipe navigation. Runs the real tides
 * view.js.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const fs = require("fs");
const { JSDOM } = require("jsdom");

const root = path.join(__dirname, "..");
const html = fs.readFileSync(path.join(root, "frontend", "kiosk.html"), "utf8");
const weatherView = fs.readFileSync(path.join(root, "plugins", "weather", "view.js"), "utf8");
const tidesView = fs.readFileSync(path.join(root, "plugins", "tides", "view.js"), "utf8");

async function waitFor(fn, ms = 5000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    if (fn()) return;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error("waitFor timed out");
}

const HOUR = 3600;
function tideData(now = Date.now() / 1000) {
  const t0 = Math.floor(now / HOUR) * HOUR - 6 * HOUR;
  const h = (t) => Math.cos((2 * Math.PI * (t - now - 2 * HOUR)) / (12 * HOUR));
  return {
    location: "Tamarindo <b>",
    utc_offset_secs: -21600,
    series: Array.from({ length: 60 }, (_, i) => [t0 + i * HOUR, h(t0 + i * HOUR)]),
    extremes: [2, 8, 14, 20, 26].map((n, i) => ({
      t: Math.round(now + n * HOUR + 30),
      h: i % 2 ? -1 : 1,
      type: i % 2 ? "low" : "high",
    })),
  };
}

async function boot(plugins, results, footer = [], saves = null, saveHook = null) {
  const requests = [];
  const ok = (body) => ({ ok: true, status: 200, json: async () => body });
  const dom = new JSDOM(html, {
    runScripts: "dangerously",
    pretendToBeVisual: true,
    url: "http://localhost/kiosk.html",
    beforeParse(window) {
      window.console.error = () => {};
      window.fetch = async (url, opts) => {
        const u = String(url);
        if (u.includes("/auth/login-pin")) return ok({ token: "t", username: "me", role: "viewer" });
        requests.push(u);
        if (u.endsWith("/footer-icons")) {
          const ids = JSON.parse(opts.body).ids;
          if (!saves) return { ok: false, status: 403 };
          saves.push(ids);
          if (saveHook && !(await saveHook(ids))) return { ok: false, status: 500 };
          footer = ids;
          return ok({ footer });
        }
        if (u.endsWith("/plugins")) return ok({ plugins, footer });
        const m = u.match(/\/plugins\/(\w+)\/data/);
        if (m) return results[m[1]] ? ok(results[m[1]]) : { ok: false, status: 500 };
        if (u.includes("/devices")) return ok({ devices: [] });
        return ok({});
      };
    },
  });
  const { window } = dom;
  const $ = (s) => window.document.querySelector(s);
  // stand in for the <script src="plugins/<id>/view.js"> request
  const append = window.document.head.appendChild.bind(window.document.head);
  window.document.head.appendChild = (s) => {
    if (s.tagName !== "SCRIPT") return append(s);
    setTimeout(() => {
      const id = s.src.match(/plugins\/(\w+)\/view\.js$/)[1];
      if (id === "missing") return s.onerror();
      if (id === "tides") window.eval(tidesView);
      if (id === "weather") window.eval(weatherView);
      if (id === "broken")
        window.KioskPlugins.register("broken", {
          render() {
            throw new Error("boom");
          },
        });
      s.onload();
    }, 0);
    return s;
  };
  const click = (el) => el.dispatchEvent(new window.Event("click", { bubbles: true }));
  await waitFor(() => $('[data-key="1"]'));
  for (const k of ["1", "2", "3", "4", "enter"]) click($(`[data-key="${k}"]`));
  await waitFor(() => $("#footer-updated").textContent || $("#main-screen").classList.contains("active"));
  await window.refreshAll();
  return { window, $, click, requests };
}

const plugin = (id, extra) => ({ id, name: id, icon: "waves", enabled: true, configured: true, ...extra });
const fresh = (data, extra) => ({
  data,
  fetched_at: new Date(Date.now() - 2 * HOUR * 1000).toISOString(),
  stale: false,
  error: null,
  ...extra,
});

test("Info button is hidden until a plugin is enabled and set up", async () => {
  const { window, $ } = await boot([plugin("a", { enabled: false }), plugin("b", { configured: false })], {});
  assert.equal($("#info-btn").style.display, "none");
  window.close();
});

test("single plugin opens directly and draws tides", async () => {
  const { window, $, click } = await boot([plugin("tides", { name: "Tides" })], { tides: fresh(tideData()) });
  click($("#info-btn"));
  await waitFor(() => $('[data-tide="level"]'));
  assert.equal($("#info-view").style.display, "flex");
  assert.equal($("#sub-header span:last-child").textContent, "Tides");
  assert.match($('[data-tide="level"]').textContent, /^0\.5 m$/);
  assert.match($('[data-tide="trend"]').textContent, /^Rising · high in 2h [01]m$/);
  assert.equal($('[data-tide="next"]').children.length, 4);
  assert.ok($("#info-body").textContent.includes("Tamarindo <b>")); // escaped
  assert.match($("#info-foot").textContent, /updated 2h ago/);
  click($("#sub-header"));
  assert.equal($("#info-view").style.display, "none");
  window.close();
});

test("near-zero level has no minus sign, and feet follow the °F setting", async () => {
  const data = tideData();
  data.series = data.series.map(([t]) => [t, -0.01]);
  const { window, $, click } = await boot([plugin("tides")], { tides: fresh(data) });
  click($("#info-btn"));
  await waitFor(() => $('[data-tide="level"]'));
  assert.equal($('[data-tide="level"]').textContent, "0.0 m");
  click($("#sub-header"));
  for (let i = 0; i < 2; i++) click($("#unit-toggle")); // both → C → F
  click($("#info-btn"));
  await waitFor(() => $('[data-tide="level"]')?.textContent === "0.0 ft");
  window.close();
});

test("info view sets a text color (black on dark otherwise)", () => {
  assert.match(html, /#info-view\{[^}]*color:var\(--text\)/);
});

test("failed refresh keeps the chart and warns", async () => {
  const { window, $, click } = await boot([plugin("tides")], {
    tides: fresh(tideData(), { error: "Data source timed out" }),
  });
  click($("#info-btn"));
  await waitFor(() => $('[data-tide="level"]'));
  assert.match($("#info-foot").textContent, /⚠ updated 2h ago · Data source timed out/);
  window.close();
});

test("expired forecast says so instead of drawing old data", async () => {
  const { window, $, click } = await boot([plugin("tides")], {
    tides: fresh(tideData(Date.now() / 1000 - 10 * 86400)),
  });
  click($("#info-btn"));
  await waitFor(() => /run out/.test($("#info-body").textContent));
  window.close();
});

const forecast = {
  temp_c: 27, code: 1, is_day: true, feels_c: 29.4, humidity: 78, wind_kmh: 12.5, location: "San José",
  hourly: Array.from({ length: 12 }, (_, i) => ({
    time: `2026-12-03T${String(8 + i).padStart(2, "0")}:00`, temp_c: 22 + i, code: 61, is_day: true, precip_prob: i ? 0 : 40,
  })),
  daily: Array.from({ length: 7 }, (_, i) => ({
    time: `2026-12-0${3 + i}`, code: 0, max_c: 31, min_c: 21.5, precip_prob: 80,
    sunrise: "2026-12-03T05:45", sunset: "2026-12-03T17:22",
  })),
};

test("footer weather opens the Weather screen, even when it's hidden from the picker", async () => {
  const hidden = plugin("weather", { name: "Weather", enabled: false, always_on: true });
  const { window, $, click } = await boot([hidden, plugin("tides"), plugin("broken")], { weather: fresh(forecast) });
  click($("#info-btn"));
  assert.equal(window.document.querySelectorAll("[data-plugin]").length, 2);
  click($("#footer-outdoor"));
  await waitFor(() => $('[data-wx="temp"]'));
  assert.equal($("#sub-header span:last-child").textContent, "Weather");
  assert.equal($('[data-wx="temp"]').textContent, window.fmtTempCompact(27));
  assert.equal($('[data-wx="hourly"]').children.length, 12);
  assert.match($('[data-wx="hourly"]').children[0].textContent, /^8 AM.*40%$/); // the forecast's own digits
  const days = $('[data-wx="daily"]').children;
  assert.equal(days.length, 7);
  assert.match(days[0].textContent, /Today[^]*80%/);
  assert.equal(days[1].firstElementChild.textContent, "Fri");
  assert.match($("#info-body").textContent, /78%/);
  assert.match($("#info-body").textContent, /13 km\/h/);
  assert.equal(window.document.querySelectorAll(".info-dot").length, 0);
  await window.refreshAll();
  assert.equal($("#info-view").style.display, "flex"); // stays open
  window.close();
});

test("footer weather without a location explains how to set one", async () => {
  const { window, $, click } = await boot([plugin("weather", { configured: false, always_on: true })], {});
  assert.equal($("#info-btn").style.display, "none");
  click($("#footer-outdoor"));
  await window.refreshAll();
  assert.match($("#info-body").textContent, /Set a location/);
  click($("#sub-header"));
  assert.equal($("#info-view").style.display, "none");
  window.close();
});

const footerSet = () => ["tides", "a", "b", "c", "d"].map((id) => plugin(id, { footer: true, fetched_at: "T1" }));
const footerIds = (window) => [...window.document.querySelectorAll("[data-footer]")].map((e) => e.dataset.footer);

test("footer icons: live value, tap to open, four in either unit mode", async () => {
  const { window, $, click, requests } = await boot(footerSet(), { tides: fresh(tideData(), { fetched_at: "T1" }) }, ["tides", "a", "b", "c"]);
  assert.deepEqual(footerIds(window), ["tides", "a", "b", "c"]);
  await waitFor(() => $('[data-footer="tides"]').textContent === "0.5m");
  assert.equal($('[data-footer="tides"] .trend').dataset.trend, "up");
  assert.equal($('[data-footer="tides"]').getAttribute("aria-label"), "tides, 0.5m, rising");
  assert.equal($('[data-footer="a"]').textContent, "–"); // no view, no data: still tappable
  click($("#unit-toggle"));
  assert.deepEqual(footerIds(window), ["tides", "a", "b", "c"]);
  // the weather re-renders in the same pass, since its width sets how many fit
  assert.equal($("#footer-outdoor-temp").textContent, window.fmtOutdoorShort());
  const loads = () => requests.filter((u) => u.includes("/tides/data")).length;
  await waitFor(() => loads() === 1);
  await window.refreshAll();
  await window.refreshAll();
  assert.equal(loads(), 1); // same fetched_at: not downloaded again
  click($('[data-footer="tides"]'));
  await waitFor(() => $('[data-tide="level"]'));
  window.close();
});

test("footer icons are picked in the Info picker and saved at once", async () => {
  const saves = [];
  const list = [plugin("weather", { always_on: true }), ...footerSet()];
  const { window, $, click } = await boot(list, { tides: fresh(tideData()) }, [], saves);
  assert.equal($("#footer-edit-btn").style.display, "none");
  click($("#info-btn"));
  click($("#footer-edit-btn"));
  assert.equal($("#info-view").style.display, "flex"); // the header's own tap would have left
  assert.equal($('[data-plugin="weather"]').disabled, true);
  for (const id of ["b", "tides", "a", "c"]) {
    click($(`[data-plugin="${id}"]`));
    await waitFor(() => !$(`[data-plugin="${id}"]`).disabled);
  }
  assert.deepEqual(saves[3], ["b", "tides", "a", "c"]);
  assert.match($("#sub-header").textContent, /4 of 4 saved · 4 shown/);
  assert.deepEqual(footerIds(window), ["b", "tides", "a", "c"]);
  click($('[data-plugin="tides"]'));
  await waitFor(() => saves.length === 5 && !$(`[data-plugin="tides"]`).disabled);
  assert.deepEqual(footerIds(window), ["b", "a", "c"]);
  click($("#footer-edit-btn")); // Done
  click($('[data-plugin="tides"]'));
  await waitFor(() => $('[data-tide="level"]')); // tiles open screens again
  assert.equal($("#footer-edit-btn").style.display, "none");
  assert.equal(saves.length, 5);
  window.close();
});

test("a view-only PIN gets told and the choice reverts", async () => {
  const { window, $, click } = await boot(footerSet(), {}, ["a"]);
  click($("#info-btn"));
  click($("#footer-edit-btn"));
  click($('[data-plugin="b"]'));
  await waitFor(() => /view-only/.test($("#sub-header").textContent));
  assert.deepEqual(footerIds(window), ["a"]);
  window.close();
});

test("picker, swipe, and a broken or missing view stays contained", async () => {
  const { window, $, click } = await boot([plugin("tides"), plugin("broken"), plugin("missing"), plugin("nodata")], {
    tides: fresh(tideData()),
    broken: fresh({}),
    missing: fresh({}),
  });
  click($("#info-btn"));
  assert.equal(window.document.querySelectorAll("[data-plugin]").length, 4);
  click($('[data-plugin="tides"]'));
  await waitFor(() => $('[data-tide="level"]'));
  const swipe = (from, to) => {
    for (const [type, x] of [["pointerdown", from], ["pointerup", to]])
      $("#info-view").dispatchEvent(new window.MouseEvent(type, { bubbles: true, clientX: x, clientY: 100 }));
  };
  swipe(400, 380); // a tap that slid a little
  assert.equal($("#sub-header span:last-child").textContent, "tides");
  swipe(500, 200);
  await waitFor(() => /broken couldn't be displayed/.test($("#info-body").textContent));
  assert.equal(window.document.querySelectorAll(".info-dot").length, 4);
  swipe(500, 200);
  await waitFor(() => /missing couldn't be loaded/.test($("#info-body").textContent));
  swipe(200, 500);
  swipe(200, 500);
  await waitFor(() => $('[data-tide="level"]'));
  window.close();
});

test("picker keeps to three rows as screens are added", async () => {
  for (const [count, columns] of [[4, 3], [9, 3], [10, 4], [12, 4], [13, 5]]) {
    const { window, $, click } = await boot(Array.from({ length: count }, (_, i) => plugin(`p${i}`)), {});
    click($("#info-btn"));
    assert.ok(count / columns <= 3);
    assert.ok($("#info-body").innerHTML.includes(`repeat(${columns},`), `${count} screens`);
    window.close();
  }
});


test("footer saves are serialized and failed saves do not lose hidden choices", async () => {
  const saves = [];
  let finish;
  const hook = () => new Promise((resolve) => { finish = resolve; });
  const { window, $, click } = await boot(footerSet(), {}, ["a", "b", "c", "d"], saves, hook);
  Object.defineProperty($("#footer-icons"), "clientWidth", { get: () => 160 }); // room for 3: "d" is hidden
  click($("#info-btn"));
  click($("#footer-edit-btn"));
  click($('[data-plugin="a"]'));
  assert.ok($('[data-plugin="b"]').disabled);
  click($('[data-plugin="b"]'));
  await waitFor(() => saves.length === 1);
  assert.deepEqual(saves[0], ["b", "c", "d"]);
  finish(false);
  await waitFor(() => /Not saved/.test($("#sub-header").textContent));
  assert.deepEqual(footerIds(window), ["a", "b", "c"]);
  click($('[data-plugin="a"]'));
  await waitFor(() => saves.length === 2);
  finish(true);
  await waitFor(() => !$('[data-plugin="a"]').disabled);
  assert.deepEqual(footerIds(window), ["b", "c", "d"]);
  window.close();
});

test("newer descriptor with failed data fetch never presents the stale brief", async () => {
  const list = footerSet();
  const results = { tides: fresh(tideData(), { fetched_at: "T1" }) };
  const { window, $ } = await boot(list, results, ["tides"]);
  await waitFor(() => $('[data-footer="tides"]').textContent === "0.5m");
  list[0].fetched_at = "T2";
  delete results.tides;
  await window.refreshAll();
  assert.equal($('[data-footer="tides"]').textContent, "–");
  window.close();
});


test("smaller available footer width reduces shown icons without changing saved choices", async () => {
  const { window, $, click } = await boot(footerSet(), {}, ["a", "b", "c", "d"]);
  click($("#unit-toggle"));
  let width = 100;
  Object.defineProperty($("#footer-icons"), "clientWidth", { get: () => width });
  await window.refreshAll();
  assert.deepEqual(footerIds(window), ["a", "b"]);
  width = 200;
  await window.refreshAll();
  assert.deepEqual(footerIds(window), ["a", "b", "c", "d"]);
  window.close();
});
