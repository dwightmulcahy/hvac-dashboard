"use strict";
/** The short footer value each plugin's view.js offers: brief(data, ctx). */

process.env.TZ = "America/Costa_Rica";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const fs = require("fs");
const vm = require("node:vm");

const NOW = 1798200000;
function brief(id, data, ctx) {
  let view;
  const window = { KioskPlugins: { register: (_, v) => (view = v) } };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "..", "plugins", id, "view.js"), "utf8"), { window });
  return view.brief(data, { now: NOW * 1000, imperial: false, ...ctx });
}

// vm objects have another realm's prototypes; compare plain copies
const pick = (b, ...keys) => (b === null ? null : keys.map((k) => b[k] ?? null));

test("tides: level, and an arrow for the way it's going", () => {
  const d = (level, type) => ({ series: [[NOW - 60, level], [NOW + 60, level]], extremes: [{ t: NOW + 9, type }] });
  const b = (...a) => pick(brief("tides", ...a), "text", "trend");
  assert.deepEqual(b(d(1.24, "high")), ["1.2m", "up"]);
  assert.deepEqual(b(d(-0.4, "low")), ["−0.4m", "down"]);
  assert.deepEqual(b(d(-0.01, "low")), ["0.0m", "down"]);
  assert.deepEqual(b(d(1, "high"), { imperial: true }), ["3.3ft", "up"]);
  assert.equal(b({ series: [[1, 1], [2, 1]], extremes: [] }), null);
});

test("uv: category color by day, moon by night", () => {
  const b = (v) => pick(brief("uv", { series: [[NOW - 1800, v], [NOW + 1800, v]] }), "text", "icon", "label");
  assert.deepEqual(b(7.6), ["8", null, "Very high"]);
  assert.deepEqual(b(0.2), ["0", null, "Low"]);
  assert.deepEqual(b(0), ["0", "moon", null]);
  assert.notEqual(brief("uv", { series: [[0, 3], [NOW * 2, 3]] }).color, brief("uv", { series: [[0, 9], [NOW * 2, 9]] }).color);
  assert.equal(brief("uv", { series: [[1, 6], [2, 9]] }), null);
});

test("btc: arrow follows the last 24 hours", () => {
  const b = (price, from = price) => pick(brief("btc", { price, ranges: { "24h": [[0, from]] } }), "text", "trend", "trendColor");
  assert.deepEqual([88240, 99960, 123456, 1050000].map((p) => b(p)[0]), ["$88k", "$100k", "$123k", "$1.05M"]);
  assert.deepEqual(b(88000, 90000), ["$88k", "down", "var(--err)"]);
  assert.deepEqual(b(88000, 85000), ["$88k", "up", "var(--ok)"]);
  assert.equal(b(88000, 88010)[1], null);
});

test("stocks: the chart icon points the way the price went", () => {
  const b = (price, previous) => pick(brief("stocks", { quotes: [{ symbol: "SPY", price, previous }] }), "text", "icon", "label");
  assert.deepEqual(b(101, 100), ["1.0%", "chart-line", "SPY up"]);
  assert.deepEqual(b(98.76, 100), ["1.2%", "chart-line-down", "SPY down"]);
  assert.deepEqual(b(100.01, 100), ["0.0%", "chart-line-flat", "SPY unchanged"]);
  assert.equal(b(5, null), null);
  assert.equal(brief("stocks", { quotes: [{ error: "No data" }] }), null);
});

test("energy", () => {
  const rooms = (kwh) => ({ rooms: [{ today: { kwh } }, { today: { kwh } }], usd_per_kwh: 0.15, crc_per_usd: 500 });
  assert.equal(brief("energy", rooms(10)).text, "$3.00");
  assert.equal(brief("energy", rooms(41)).text, "$12.3");
  assert.equal(brief("energy", rooms(500)).text, "$150");
});

test("quakes: strongest one's color, flat trace when quiet", () => {
  const q = (...list) => ({ days: 7, quakes: list.map(([mag, days]) => ({ mag, t: NOW - days * 86400 })) });
  assert.deepEqual(pick(brief("quakes", q([3.1, 1], [4.6, 2], [6, 8])), "text", "color"), ["M4.6", "#eab308"]);
  assert.deepEqual(pick(brief("quakes", q()), "text", "icon"), ["None", "seismic-flat"]);
});

test("surf: arrow when it's building or easing", () => {
  const b = (then, ctx) => {
    const hours = Array.from({ length: 9 }, (_, i) => ({ t: NOW - 5400 + i * 3600, wave: i === 1 ? 1.44 : then }));
    return pick(brief("surf", { hours }, ctx), "text", "trend");
  };
  assert.deepEqual(b(1.7), ["1.4m", "up"]);
  assert.deepEqual(b(1.2), ["1.4m", "down"]);
  assert.deepEqual(b(1.5, { imperial: true }), ["4.7ft", null]);
  assert.deepEqual(pick(brief("surf", { hours: [{ t: NOW, wave: 1 }] }), "text", "trend"), ["1.0m", null]);
});

test("air: the band's color, for the current hour", () => {
  const hours = [NOW - 5400, NOW - 1800].map((t, i) => ({ t, us: i * 120 + 1, eu: 5 }));
  assert.deepEqual(pick(brief("air", { hours }), "text", "color", "label"), ["121", "#f97316", "Unhealthy for sensitive groups"]);
  assert.equal(brief("air", { hours: [] }), null);
});

test("sunmoon: sunrise or sunset icon for the next event", () => {
  // NOW is 6:00 AM in Costa Rica
  const b = (sun) => pick(brief("sunmoon", { sun }), "text", "icon");
  assert.deepEqual(b([[NOW - 9, true], [NOW + 41040, false]]), ["5:24", "sunset"]);
  assert.deepEqual(b([[NOW + 60, true]]), ["6:01", "sunrise"]);
  assert.equal(b([]), null);
});

test("fx: arrow since the previous published rate", () => {
  const b = (...rates) => pick(brief("fx", { rates: [{ currency: "USD", points: rates.map((r) => ["d", r]) }] }), "text", "trend");
  assert.deepEqual(b(509, 510.4), ["₡510", "up"]);
  assert.deepEqual(b(3.5, 3.456), ["₡3.46", "down"]);
  assert.deepEqual(b(500, 500), ["₡500", null]);
});

test("every icon a view can ask for exists in the kiosk", () => {
  const kiosk = fs.readFileSync(path.join(__dirname, "..", "frontend", "kiosk.html"), "utf8");
  for (const name of ["moon", "chart-line", "chart-line-down", "chart-line-flat", "seismic-flat", "sunrise", "sunset"])
    assert.ok(kiosk.includes(`  '${name}':'<`), name);
});
