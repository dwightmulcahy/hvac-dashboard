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

test("tides", () => {
  const d = (level, type) => ({ series: [[NOW - 60, level], [NOW + 60, level]], extremes: [{ t: NOW + 9, type }] });
  assert.equal(brief("tides", d(1.24, "high")), "▲1.2m");
  assert.equal(brief("tides", d(-0.4, "low")), "▼−0.4m");
  assert.equal(brief("tides", d(-0.01, "low")), "▼0.0m");
  assert.equal(brief("tides", d(1, "high"), { imperial: true }), "▲3.3ft");
  assert.equal(brief("tides", { series: [[1, 1], [2, 1]], extremes: [] }), null);
});

test("uv", () => {
  assert.equal(brief("uv", { series: [[NOW - 1800, 6], [NOW + 1800, 9]] }), "8");
  assert.equal(brief("uv", { series: [[1, 6], [2, 9]] }), null);
});

test("btc", () => {
  const p = (price) => brief("btc", { price });
  assert.deepEqual([88240, 99960, 123456, 1050000].map(p), ["$88.2k", "$100k", "$123k", "$1.05M"]);
});

test("stocks", () => {
  const q = (price, previous) => brief("stocks", { quotes: [{ price, previous }] });
  assert.deepEqual([q(101, 100), q(98.76, 100), q(100, 100), q(5, null)], ["+1.0%", "−1.2%", "0.0%", null]);
  assert.equal(brief("stocks", { quotes: [{ error: "No data" }] }), null);
});

test("energy", () => {
  const rooms = (kwh) => ({ rooms: [{ today: { kwh } }, { today: { kwh } }], usd_per_kwh: 0.15, crc_per_usd: 500 });
  assert.equal(brief("energy", rooms(10)), "$3.00");
  assert.equal(brief("energy", rooms(500)), "$150");
});

test("quakes", () => {
  const q = (...list) => ({ days: 7, quakes: list.map(([mag, days]) => ({ mag, t: NOW - days * 86400 })) });
  assert.equal(brief("quakes", q([3.1, 1], [4.6, 2], [6, 8])), "M4.6");
  assert.equal(brief("quakes", q()), "None");
  assert.equal(brief("quakes", { ...q([4, 1]), capped: true }), "~M4.0");
  assert.equal(brief("quakes", { ...q(), capped: true }), null);
});

test("surf and air use the current hour", () => {
  const hours = [NOW - 5400, NOW - 1800, NOW + 1800].map((t, i) => ({ t, wave: i + 0.44, us: i * 10 + 1, eu: 5 }));
  assert.equal(brief("surf", { hours }), "1.4m");
  assert.equal(brief("surf", { hours }, { imperial: true }), "4.7ft");
  assert.equal(brief("air", { hours }), "11");
  assert.equal(brief("air", { hours: [] }), null);
});

test("sunmoon shows the next event", () => {
  // NOW is 6:00 AM in Costa Rica
  assert.equal(brief("sunmoon", { sun: [[NOW - 9, true], [NOW + 41040, false]] }), "↓5:24");
  assert.equal(brief("sunmoon", { sun: [[NOW + 60, true]] }), "↑6:01");
  assert.equal(brief("sunmoon", { sun: [] }), null);
});

test("fx", () => {
  assert.equal(brief("fx", { rates: [{ points: [["d", 1], ["d", 510.4]] }] }), "₡510");
  assert.equal(brief("fx", { rates: [{ points: [["d", 3.456]] }] }), "₡3.46");
});
