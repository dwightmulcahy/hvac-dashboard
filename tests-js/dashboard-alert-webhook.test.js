"use strict";
/**
 * Settings → General → ALERT WEBHOOK URL: loaded from GET /settings, saved as
 * notification_webhook, and never overwritten when the saved value didn't load.
 */

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");
const fs = require("fs");
const { JSDOM } = require("jsdom");

const html = fs.readFileSync(path.join(__dirname, "..", "frontend", "hvac-dashboard.html"), "utf8");
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
// CI runners parse the 4k-line dashboard slowly — poll instead of fixed sleeps.
async function waitFor(fn, ms = 5000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    try {
      if (fn()) return;
    } catch {
      /* not ready */
    }
    await wait(20);
  }
  throw new Error("waitFor timed out");
}

function boot(saved) {
  const puts = [];
  const geocodeCalls = [];
  const ok = (body) => ({ ok: true, status: 200, json: async () => body });
  const mockFetch = async (url, opts) => {
    const u = String(url);
    const method = opts?.method || "GET";
    if (u.endsWith("/api/")) return ok({ status: "ok", version: "v1", git_sha: "x", build: "" });
    if (u.includes("/auth/me")) return ok({ role: "admin", username: "admin", must_change_password: false });
    if (u.includes("/weather/geocode")) {
      geocodeCalls.push(u);
      return ok({ results: [{ name: "Tamarindo, Guanacaste, Costa Rica", lat: 10.29944, lon: -85.83722 }] });
    }
    if (u.includes("/weather"))
      return ok({
        configured: saved.weather_lat != null,
        location_name: saved.weather_location_name || "",
        weather: saved.weather_lat != null
          ? { temp_c: 30.5, code: 2, is_day: true, fetched_at: "2026-11-18T16:00:00" }
          : null,
      });
    if (u.includes("/settings") && method === "PUT") {
      puts.push(JSON.parse(opts.body));
      return ok({ ok: true });
    }
    if (u.includes("/settings")) return ok(saved);
    if (u.includes("/devices")) return ok({ devices: [] });
    if (u.includes("/schedules")) return ok({ schedules: [] });
    if (u.includes("/logs")) return ok({ logs: [] });
    if (u.includes("/maintenance")) return ok({ maintenance: [] });
    if (u.includes("/usage")) return ok({ devices: [] });
    if (u.includes("/vacation")) return ok({ vacation_mode: false });
    return { ok: false, status: 404, json: async () => ({}) };
  };
  const dom = new JSDOM(html, {
    runScripts: "dangerously",
    // Keep jsdom offline so fonts and whats-new.js cannot delay dashboard startup.
    pretendToBeVisual: true,
    url: "http://localhost/hvac-dashboard.html",
    beforeParse(window) {
      window.fetch = mockFetch;
      window.confirm = () => true;
    },
  });
  return { window: dom.window, puts };
}

const click = (el, window) => el.dispatchEvent(new window.Event("click", { bubbles: true }));

async function openGeneral(window) {
  await waitFor(() => typeof window.openSettings === "function" && typeof window.toggleMenu === "function");
  window.document.querySelector("#gen-loc-status").textContent = "";
  click(window.document.querySelector("#menu-btn"), window);
  click(window.document.querySelector("#menu-settings"), window);
  await waitFor(() => window.document.querySelector("#gen-loc-status").textContent !== "");
}

test("alert webhook loads from the server and saves", async (t) => {
  const { window, puts } = boot({ weather_lat: 10.6, weather_lon: -85.4, notification_webhook: "https://old.example/hook" });
  t.after(() => window.close());
  await openGeneral(window);
  const el = window.document.querySelector("#gen-notify");
  assert.equal(el.value, "https://old.example/hook");
  assert.equal(el.disabled, false);
  el.value = " https://new.example/hook ";
  window.saveGeneralSettings();
  await waitFor(() => puts.length);
  assert.equal(puts.at(-1).notification_webhook, "https://new.example/hook");
});

test("saving before the webhook has loaded leaves it unchanged", async (t) => {
  const { window, puts } = boot({ weather_lat: 10.6, weather_lon: -85.4, notification_webhook: "https://old.example/hook" });
  t.after(() => window.close());
  await openGeneral(window);
  window.document.querySelector("#gen-notify").disabled = true;
  window.saveGeneralSettings();
  await waitFor(() => puts.length);
  assert.ok(!("notification_webhook" in puts.at(-1)));
});
