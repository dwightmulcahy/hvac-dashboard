"use strict";
/** plugins/btc/view.js: USD first, currency and range buttons, change maths. */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const fs = require("fs");
const { JSDOM } = require("jsdom");

const src = fs.readFileSync(path.join(__dirname, "..", "plugins", "btc", "view.js"), "utf8");

function setup(local = { currency: "CRC", rate: 500 }, start = 80000) {
  const { window } = new JSDOM("<div id=el></div>", { runScripts: "outside-only" });
  let view;
  window.KioskPlugins = { register: (id, v) => (view = v) };
  window.eval(src);
  const el = window.document.getElementById("el");
  const now = 1798200000;
  const series = (from, span) => [
    [now - span, from],
    [now - span / 2, 90000],
    [now, 88000],
  ];
  const data = {
    price: 88000,
    ranges: { "24h": series(start, 86400), "7d": series(100000, 7 * 86400), "30d": series(88000, 30 * 86400) },
    local,
  };
  const draw = () => view.render(el, data, { now: now * 1000, esc: (s) => String(s), message: (m) => m });
  draw();
  const text = (k) => el.querySelector(`[data-btc="${k}"]`).textContent;
  return { el, draw, text, tap: (sel) => el.querySelector(sel).click() };
}

test("starts in USD with the 24h change", () => {
  const v = setup();
  assert.equal(v.text("price"), "$88,000");
  assert.equal(v.text("change"), "▲ +$8,000 (10.00%)");
});

test("local currency and range hold across refreshes", () => {
  const v = setup();
  v.tap('[data-local="1"]');
  v.tap('[data-range="7d"]');
  v.draw();
  assert.match(v.text("price"), /₡\s?44,000,000/);
  assert.match(v.text("change"), /^▼ −₡\s?6,000,000 \(12\.00%\)$/);
  assert.equal(v.el.querySelector('[data-range="7d"]').getAttribute("aria-pressed"), "true");
  v.tap('[data-local=""]');
  assert.equal(v.text("price"), "$88,000");
});

test("no change has no arrow", () => {
  const v = setup();
  v.tap('[data-range="30d"]');
  assert.equal(v.text("change"), "$0 (0.00%)");
});

test("a missing rate disables the local button; USD as local hides both", () => {
  assert.equal(setup({ currency: "CRC", rate: null }).el.querySelector('[data-local="1"]').disabled, true);
  assert.equal(setup({ currency: "USD", rate: 1 }).el.querySelector("[data-local]"), null);
});
