"use strict";
/** plugins/uv/view.js: category, advice through the day, and forecast expiry. */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const fs = require("fs");
const { JSDOM } = require("jsdom");

const src = fs.readFileSync(path.join(__dirname, "..", "plugins", "uv", "view.js"), "utf8");
const H = 3600;
const midnight = Date.UTC(2026, 11, 25, 6) / 1000; // 00:00 at UTC-6

function draw(hour, peak = 11.4, extra) {
  const { window } = new JSDOM("<div id=el></div>", { runScripts: "outside-only" });
  let view;
  window.KioskPlugins = { register: (id, v) => (view = v) };
  window.eval(src);
  const el = window.document.getElementById("el");
  const uv = (h) => Math.max(0, peak * Math.sin((Math.PI * ((h % 24) - 6)) / 12));
  const data = {
    location: "San José <b>",
    override: false,
    utc_offset_secs: -21600,
    series: Array.from({ length: 48 }, (_, i) => [midnight + i * H, uv(i)]),
    ...extra,
  };
  view.render(el, data, {
    now: (midnight + hour * H) * 1000,
    esc: (s) => String(s).replace(/</g, "&lt;"),
    message: (m) => m,
  });
  return { el, get: (k) => el.querySelector(`[data-uv="${k}"]`)?.textContent.replace(/\s+/g, " ") };
}

test("advice follows the day", () => {
  assert.match(draw(5).get("advice"), /^Sun protection from 6:5\d AM$/);
  const noon = draw(12);
  assert.equal(noon.get("now"), "11");
  assert.equal(noon.get("level"), "Extreme");
  assert.match(noon.get("advice"), /^Sun protection until 5:\d\d PM$/);
  assert.match(draw(20).get("advice"), /rest of today/);
  assert.match(draw(36).get("advice"), /until/); // tomorrow's data after midnight
});

test("low UV needs no protection; polar night still draws", () => {
  assert.match(draw(12, 2.4).get("advice"), /No sun protection/);
  const dark = draw(12, 0);
  assert.equal(dark.get("level"), "Low");
  assert.ok(!/NaN|undefined/.test(dark.el.innerHTML));
});

test("rounded value and category agree at the edges", () => {
  const d = draw(12, 7.6);
  assert.equal(d.get("now"), "8");
  assert.equal(d.get("level"), "Very high");
});

test("escapes the name and marks a temporary location", () => {
  assert.equal(draw(12, 5, { override: true }).get("location"), "Temporary: San José <b>");
});

test("says so when the forecast has run out", () => {
  assert.match(draw(24 * 5).el.textContent, /run out/);
});
