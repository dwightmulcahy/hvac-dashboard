"use strict";
/**
 * Settings → Info screens: forms generated from GET /plugins; the location box
 * takes a town (search + pick) or typed coordinates; secrets aren't re-sent.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const fs = require("fs");
const { JSDOM } = require("jsdom");

const html = fs.readFileSync(path.join(__dirname, "..", "frontend", "hvac-dashboard.html"), "utf8");
async function waitFor(fn, ms = 8000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    try {
      if (fn()) return;
    } catch {
      /* not ready */
    }
    await new Promise((r) => setTimeout(r, 20));
  }
  throw new Error("waitFor timed out");
}

const tides = {
  id: "tides",
  name: "Tides",
  description: "d",
  settings: [
    { key: "location", type: "location", label: "Coastal location", required: true },
    { key: "api_key", type: "secret", label: "API key" },
  ],
  config: { location: null, api_key: true },
  enabled: true,
  configured: false,
  fetched_at: null,
  error: null,
};

test("dashboard info-screen settings", async (t) => {
  const puts = [];
  const ok = (body) => ({ ok: true, status: 200, json: async () => body });
  const dom = new JSDOM(html, {
    runScripts: "dangerously",
    pretendToBeVisual: true,
    url: "http://localhost/hvac-dashboard.html",
    beforeParse(window) {
      window.fetch = async (url, opts) => {
        const u = String(url);
        if (u.includes("/plugins/tides")) {
          puts.push(JSON.parse(opts.body));
          return ok({ ...tides, configured: true });
        }
        if (u.endsWith("/plugins"))
          return ok({ plugins: [puts.length ? { ...tides, configured: true, error: "Data source timed out" } : tides] });
        if (u.includes("/weather/geocode"))
          return ok({ results: [{ name: "Tamarindo, Costa Rica", lat: 10.29944, lon: -85.83722 }] });
        if (u.includes("/auth/me")) return ok({ role: "admin", username: "admin" });
        if (u.includes("/devices")) return ok({ devices: [] });
        if (u.includes("/schedules")) return ok({ schedules: [] });
        if (u.includes("/logs")) return ok({ logs: [] });
        if (u.includes("/maintenance")) return ok({ maintenance: [] });
        return ok({});
      };
    },
  });
  const { window } = dom;
  t.after(() => window.close());
  await waitFor(() => typeof window.openSettings === "function" && typeof window.loadPluginsTab === "function");
  await window.loadPluginsTab();
  const card = window.document.querySelector('[data-plugin="tides"]');
  const input = card.querySelector('[aria-label="Coastal location"]');
  const button = (text) => [...card.querySelectorAll("button")].find((b) => b.textContent === text);
  const status = card.querySelector('[data-role="status"]');
  const type = (v) => {
    input.value = v;
    input.dispatchEvent(new window.Event("input"));
  };

  await t.test("parses coordinate formats", () => {
    const p = (s) => {
      const v = window.parseLatLon(s);
      return v && [v.lat, v.lon];
    };
    assert.deepEqual(p("10.3, -85.84"), [10.3, -85.84]);
    assert.deepEqual(p("10.3 -85.84"), [10.3, -85.84]);
    assert.deepEqual(p("(10.3° N, 85.84° W)"), [10.3, -85.84]);
    assert.equal(p("91, 0"), null);
    assert.equal(p("Tamarindo"), null);
  });

  await t.test("an unmatched town isn't saved", async () => {
    type("Tamarindo");
    button("Save").click();
    assert.match(status.textContent, /press Find/);
    assert.equal(puts.length, 0);
  });

  await t.test("town: find, pick, save", async () => {
    button("Find").click();
    await waitFor(() => button("Tamarindo, Costa Rica (10.2994, -85.8372)"));
    button("Tamarindo, Costa Rica (10.2994, -85.8372)").click();
    button("Save").click();
    await waitFor(() => puts.length === 1);
    assert.deepEqual(puts[0], {
      enabled: true,
      config: { location: { lat: 10.2994, lon: -85.8372, name: "Tamarindo, Costa Rica" } },
    });
  });

  await t.test("status follows the background fetch", async () => {
    await waitFor(() => /⚠ Data source timed out/.test(status.textContent));
  });

  await t.test("coordinates save without a search", async () => {
    type("9.4, -84.2");
    button("Save").click();
    await waitFor(() => puts.length === 2);
    assert.deepEqual(puts[1].config.location, { lat: 9.4, lon: -84.2, name: "" });
  });
});
