"use strict";
/** plugins/air/view.js: bands on both scales, the scale buttons, missing values, expiry. */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const fs = require("fs");
const { JSDOM } = require("jsdom");

const src = fs.readFileSync(path.join(__dirname, "..", "plugins", "air", "view.js"), "utf8");
const T0 = 1798178400;

function setup(us, eu, { hour = 0.5, dust = 3.21 } = {}) {
  const { window } = new JSDOM("<div id=el></div>", { runScripts: "outside-only" });
  let view;
  window.KioskPlugins = { register: (id, v) => (view = v) };
  window.eval(src);
  const el = window.document.getElementById("el");
  const hours = Array.from({ length: 72 }, (_, i) => ({ t: T0 + i * 3600, us, eu, pm25: 14.4, pm10: 27, dust }));
  const draw = () => {
    view.render(el, { location: "San José", utc_offset_secs: -21600, hours }, {
      now: (T0 + hour * 3600) * 1000, esc: (s) => String(s), message: (m) => m,
    });
    assert.ok(!/NaN|undefined|null|Infinity/.test(el.innerHTML));
  };
  draw();
  const text = (k) => el.querySelector(`[data-air="${k}"]`).textContent.trim();
  return { el, draw, text, tap: (s) => el.querySelector(`[data-scale="${s}"]`).click() };
}

test("scale button switches value and band, and holds across refreshes", () => {
  const v = setup(120, 45);
  assert.deepEqual([v.text("value"), v.text("band")], ["120", "Unhealthy for sensitive groups"]);
  v.tap("eu");
  v.draw();
  assert.deepEqual([v.text("value"), v.text("band")], ["45", "Moderate"]);
});

test("band edges, including off the top of the scale", () => {
  const us = (n) => setup(n, 0).text("band");
  assert.deepEqual([0, 50, 51, 200, 301, 600].map(us), ["Good", "Good", "Moderate", "Unhealthy", "Hazardous", "Hazardous"]);
});

test("missing pollutant shows a dash", () => {
  assert.match(setup(10, 10, { dust: null }).el.textContent, /Saharan dust\s*–/);
});

test("expired forecast", () => {
  assert.match(setup(10, 10, { hour: 200 }).el.textContent, /run out/);
});
