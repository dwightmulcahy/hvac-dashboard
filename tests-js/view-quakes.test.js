"use strict";
/** plugins/quakes/view.js: list, header, units, empty state. */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const fs = require("fs");
const { JSDOM } = require("jsdom");

const src = fs.readFileSync(path.join(__dirname, "..", "plugins", "quakes", "view.js"), "utf8");
const NOW = 1798200000;

function draw(quakes, imperial = false, capped = false) {
  const { window } = new JSDOM("<div id=el></div>", { runScripts: "outside-only" });
  let view;
  window.KioskPlugins = { register: (id, v) => (view = v) };
  window.eval(src);
  const el = window.document.getElementById("el");
  const data = { quakes, capped, min_magnitude: 3, radius_km: 300, days: 7, location: "San José" };
  view.render(el, data, { now: NOW * 1000, imperial, esc: (s) => String(s).replace(/</g, "&lt;"), message: (m) => m });
  return el;
}
const quake = (mag, hours, place = "Quepos") => ({ t: NOW - hours * 3600, mag, place, km: 100, depth_km: 20 });

test("newest five listed, strongest from the whole list", () => {
  const el = draw([1, 2, 3, 4, 5, 50].map((h) => quake(h === 50 ? 5.94 : 3.2, h)));
  assert.equal(el.querySelectorAll("[data-quake]").length, 5);
  assert.equal(el.querySelector('[data-quakes="count"]').textContent, "6 earthquakes");
  assert.equal(el.querySelector('[data-quakes="top"]').textContent, "strongest 5.9, 2d ago");
});

test("units and escaping", () => {
  const el = draw([quake(4, 0, "<img>")], true);
  assert.ok(el.textContent.includes("62 mi away · 12 mi deep"));
  assert.ok(el.textContent.includes("<img>"));
  assert.ok(el.textContent.includes("1 earthquake"));
});

test("aged-out quakes are dropped; none left says so", () => {
  assert.match(draw([quake(4, 24 * 8)]).textContent, /No earthquakes.*Magnitude 3\+ within 300 km/s);
});


test("a capped query distinguishes shown results from total", () => {
  const el = draw([quake(4, 0)], false, true);
  assert.equal(el.querySelector('[data-quakes="count"]').textContent, "Latest 1 earthquake");
  assert.match(el.querySelector('[data-quakes="top"]').textContent, /strongest shown/);
  assert.match(el.textContent, /Query limit reached/);
  assert.match(draw([], false, true).textContent, /No recent results shown/);
});
