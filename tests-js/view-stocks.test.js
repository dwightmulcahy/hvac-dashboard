"use strict";
/** plugins/stocks/view.js: change text, bad symbols, and layout by count. */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const fs = require("fs");
const { JSDOM } = require("jsdom");

const src = fs.readFileSync(path.join(__dirname, "..", "plugins", "stocks", "view.js"), "utf8");
const quote = (symbol, price, previous) => ({
  symbol,
  price,
  previous,
  series: [
    [1798122900, 100],
    [1798123200, price],
  ],
});

function draw(quotes) {
  const { window } = new JSDOM("<div id=el></div>", { runScripts: "outside-only" });
  let view;
  window.KioskPlugins = { register: (id, v) => (view = v) };
  window.eval(src);
  const el = window.document.getElementById("el");
  view.render(el, { quotes }, { now: Date.now(), esc: (s) => String(s).replace(/</g, "&lt;"), message: (m) => m });
  assert.ok(!/NaN|undefined|Infinity/.test(el.innerHTML));
  return el;
}

test("up, down, flat and unknown change", () => {
  const el = draw([quote("UP", 1103, 1000), quote("DN", 95, 100), quote("EQ", 100, 100), quote("IPO", 50, null)]);
  assert.deepEqual(
    [...el.querySelectorAll("[data-change]")].map((e) => e.textContent),
    ["▲ +103.00 (10.30%)", "▼ −5.00 (5.00%)", "0.00 (0.00%)", ""],
  );
  assert.ok(el.textContent.includes("1,103.00"));
});

test("a bad symbol shows its error beside the others", () => {
  const el = draw([quote("SPY", 101, 100), { symbol: "<X>", error: "Not available" }]);
  assert.equal(el.querySelectorAll("[data-stock]").length, 2);
  assert.ok(el.textContent.includes("<X>Not available"));
});

test("all symbols bad still draws, without a time", () => {
  const el = draw([{ symbol: "X", error: "No data" }]);
  assert.equal(el.querySelector('[data-stocks="asof"]').textContent, "");
});

test("two columns past four symbols", () => {
  assert.match(draw(Array(4).fill(quote("A", 1, 1))).innerHTML, /repeat\(1,/);
  assert.match(draw(Array(5).fill(quote("A", 1, 1))).innerHTML, /repeat\(2,/);
});
