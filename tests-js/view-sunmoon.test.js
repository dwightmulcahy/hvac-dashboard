"use strict";
/** plugins/sunmoon/view.js: today's events, countdown, phase names, missing events. */

process.env.TZ = "America/Costa_Rica";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const fs = require("fs");
const { JSDOM } = require("jsdom");

const src = fs.readFileSync(path.join(__dirname, "..", "plugins", "sunmoon", "view.js"), "utf8");
const MIDNIGHT = Date.UTC(2026, 11, 27, 6) / 1000;
const at = (h) => MIDNIGHT + h * 3600;
const daily = (up, down) =>
  [-24, 0, 24].flatMap((d) => [[at(d + up), true], [at(d + down), false]]).sort((a, b) => a[0] - b[0]);

function draw(hour, extra) {
  const { window } = new JSDOM("<div id=el></div>", { runScripts: "outside-only" });
  let view;
  window.KioskPlugins = { register: (id, v) => (view = v) };
  window.eval(src);
  const el = window.document.getElementById("el");
  const data = {
    location: "San José", south: false, sun: daily(6, 17.5), golden_low: daily(5.75, 17.75), golden_high: daily(6.5, 17),
    moon: [[at(-2), true], [at(9.5), false], [at(25), true]],
    sun_up: true, elongation: 225, illuminated: 0.85, next_new: at(280), next_full: at(630), ...extra,
  };
  view.render(el, data, { now: at(hour) * 1000, esc: (s) => String(s), message: (m) => m });
  assert.ok(!/NaN|undefined|null/.test(el.innerHTML));
  return { el, text: (k) => el.querySelector(`[data-sm="${k}"]`).textContent.replace(/\s+/g, " ").trim() };
}

test("today's sun times and countdown", () => {
  const v = draw(12);
  assert.match(v.text("sun"), /^SunSunset in 5h 30m/);
  assert.match(v.text("sun"), /Sunrise6:00 AMSunset5:30 PM/);
  assert.match(v.text("sun"), /morning5:45 AM – 6:30 AM.*evening5:00 PM – 5:45 PM/);
  assert.equal(v.text("daylight"), "11h 30m");
  assert.match(draw(20).text("sun"), /Sunrise in 10h 0m/);
});

test("a day without a moonrise shows a dash; nearest phase is listed first", () => {
  const moon = draw(12).text("moon");
  assert.match(moon, /Moonrise–Moonset9:30 AM/);
  assert.match(moon, /Next new moon.*Next full moon/);
});

test("polar day and night", () => {
  const none = { sun: [], golden_low: [], golden_high: [] };
  assert.match(draw(12, none).text("sun"), /Up all day/);
  assert.match(draw(12, { ...none, sun_up: false }).text("sun"), /Below the horizon all day/);
});

test("phase names all the way round", () => {
  const names = [0, 45, 90, 135, 180, 225, 270, 315, 358].map((e) => draw(12, { elongation: e }).text("phase"));
  assert.deepEqual(names, [
    "New moon", "Waxing crescent", "First quarter", "Waxing gibbous", "Full moon",
    "Waning gibbous", "Last quarter", "Waning crescent", "New moon",
  ]);
});
