"use strict";
/** plugins/surf/view.js: current conditions, units, missing values, expiry. */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const fs = require("fs");
const { JSDOM } = require("jsdom");

const src = fs.readFileSync(path.join(__dirname, "..", "plugins", "surf", "view.js"), "utf8");
const T0 = 1798178400;

function draw({ hour = 5.5, imperial = false, extra = {} } = {}) {
  const { window } = new JSDOM("<div id=el></div>", { runScripts: "outside-only" });
  let view;
  window.KioskPlugins = { register: (id, v) => (view = v) };
  window.eval(src);
  const el = window.document.getElementById("el");
  const hours = Array.from({ length: 96 }, (_, i) => ({
    t: T0 + i * 3600, wave: 1 + i / 100, period: 8.6, swell: 1, swell_period: 14, swell_from: 214,
    water_c: 28.7, wind_kmh: 20, wind_from: 359, ...extra,
  }));
  view.render(el, { location: "Tamarindo", utc_offset_secs: -21600, hours }, {
    now: (T0 + hour * 3600) * 1000, imperial, esc: (s) => String(s), message: (m) => m,
  });
  assert.ok(!/NaN|undefined|null/.test(el.innerHTML));
  const text = (k) => el.querySelector(`[data-surf="${k}"]`).textContent.replace(/\s+/g, " ").trim();
  return { el, text };
}

test("uses the current hour, metric", () => {
  const v = draw();
  assert.equal(v.text("wave"), "1.1 m");
  assert.equal(v.text("cells"), "Swell1.0 m14 s from SW Wind20 km/hfrom N Water28.7°Csea surface");
  assert.match(v.el.textContent, /Peak 1\.8 m/); // within 3 days, not the full 4
});

test("imperial", () => {
  const v = draw({ imperial: true });
  assert.equal(v.text("wave"), "3.4 ft");
  assert.match(v.text("cells"), /3\.3 ft.*12 mph.*84°F/);
});

test("missing values show a dash", () => {
  const v = draw({ extra: { wind_kmh: null, wind_from: null, swell: null, swell_from: null, water_c: null, period: null } });
  assert.match(v.text("cells"), /Swell–.*from –.*Wind–.*Water–/);
});

test("expired forecast", () => {
  assert.match(draw({ hour: 200, extra: {} }).el.textContent, /run out/);
});
