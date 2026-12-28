"use strict";
/** plugins/energy/view.js: house totals, tapping a room, currency buttons. */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const fs = require("fs");
const { JSDOM } = require("jsdom");

const src = fs.readFileSync(path.join(__dirname, "..", "plugins", "energy", "view.js"), "utf8");
const dates = Array.from({ length: 30 }, (_, i) => new Date(Date.UTC(2026, 10, 28 + i)).toISOString().slice(0, 10));
const room = (name, today, month, id = name) => ({
  id,
  name,
  today: { kwh: today, hours: 2 },
  month: { kwh: month, hours: 40 },
  daily: dates.map((_, i) => (i === 29 ? today : 1)),
});

function setup(rooms) {
  const { window } = new JSDOM("<div id=el></div>", { runScripts: "outside-only" });
  let view;
  window.KioskPlugins = { register: (id, v) => (view = v) };
  window.eval(src);
  const el = window.document.getElementById("el");
  const data = { dates, rooms, usd_per_kwh: 0.15, crc_per_usd: 500 };
  const draw = () => {
    view.render(el, data, { now: Date.now(), esc: (s) => String(s).replace(/"/g, "&quot;").replace(/</g, "&lt;"), message: (m) => m });
    assert.ok(!/NaN|undefined|Infinity/.test(el.innerHTML));
  };
  draw();
  const text = (k) => el.querySelector(`[data-energy="${k}"]`).textContent.replace(/\s+/g, " ").trim();
  return { el, draw, text, rooms: () => [...el.querySelectorAll("[data-room]")] };
}

test("house total first, then the tapped room, kept across refreshes", () => {
  const v = setup([room("Master BR", 4, 100), room('Kid "A" <b>', 2, 20)]);
  assert.equal(v.text("name"), "All rooms");
  assert.match(v.text("totals"), /Today \$0\.90 6\.0 kWh · 4\.0 h on.*This month \$18\.00 120 kWh · 80 h on/);
  v.rooms()[2].click();
  v.draw();
  assert.equal(v.text("name"), 'Kid "A" <b>');
  assert.match(v.text("totals"), /\$0\.30 2\.0 kWh/);
  v.rooms()[0].click();
  assert.equal(v.text("name"), "All rooms");
});

test("CRC button converts costs and the rate", () => {
  const v = setup([room("A", 4, 100)]);
  v.el.querySelector('[data-crc="1"]').click();
  assert.match(v.text("totals"), /₡300 .*₡7,500 /);
  assert.ok(v.el.textContent.includes("₡75 per kWh"));
});

test("a room with no use draws; no rooms shows a message", () => {
  setup([{ ...room("A", 0, 0), daily: dates.map(() => 0) }]);
  assert.match(setup([]).el.textContent, /No usage/);
});


test("duplicate room names select the correct distinct room", () => {
  const v = setup([room("Same", 4, 100, "a"), room("Same", 2, 20, "b")]);
  v.rooms()[2].click();
  v.draw();
  assert.equal(v.text("name"), "Same");
  assert.match(v.text("totals"), /\$0\.30 2\.0 kWh/);
});
