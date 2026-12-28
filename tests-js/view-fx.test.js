"use strict";
/** plugins/fx/view.js: change over the range, range and currency buttons. */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const fs = require("fs");
const { JSDOM } = require("jsdom");

const src = fs.readFileSync(path.join(__dirname, "..", "plugins", "fx", "view.js"), "utf8");
const END = Date.UTC(2026, 11, 24);
const series = (currency, at) => ({
  currency,
  points: Array.from({ length: 366 }, (_, i) => [new Date(END - (365 - i) * 86400000).toISOString().slice(0, 10), at(365 - i)]),
});

function setup(rates) {
  const { window } = new JSDOM("<div id=el></div>", { runScripts: "outside-only" });
  let view;
  window.KioskPlugins = { register: (id, v) => (view = v) };
  window.eval(src);
  const el = window.document.getElementById("el");
  const draw = () => {
    view.render(el, { rates }, { now: END, esc: (s) => String(s), message: (m) => m });
    assert.ok(!/NaN|undefined|Infinity/.test(el.innerHTML));
  };
  draw();
  return { el, draw, text: (k) => el.querySelector(`[data-fx="${k}"]`).textContent, tap: (s) => el.querySelector(s).click() };
}

test("range and currency hold across refreshes", () => {
  const v = setup([series("USD", (ago) => 500 + ago), series("EUR", (ago) => 600 - ago)]);
  assert.equal(v.text("rate"), "₡500.00");
  assert.equal(v.text("change"), "▼ −₡30.00 (5.66%)");
  v.tap('[data-range="1y"]');
  v.tap('[data-currency="EUR"]');
  v.draw();
  assert.equal(v.text("rate"), "₡600.00");
  assert.equal(v.text("change"), "▲ +₡365.00 (155.32%)");
});

test("flat line, single currency", () => {
  const v = setup([series("USD", () => 500)]);
  assert.equal(v.text("change"), "no change");
  assert.equal(v.el.querySelector("[data-currency]"), null);
});

test("sparse data still draws", () => {
  const v = setup([{ currency: "USD", points: [["2026-01-01", 500], ["2026-12-24", 505]] }]);
  assert.equal(v.text("change"), "▲ +₡5.00 (1.00%)");
});
