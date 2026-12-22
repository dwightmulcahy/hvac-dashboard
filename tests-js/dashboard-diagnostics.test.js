const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { JSDOM } = require("jsdom");

test("diagnostics shows last known versions, outages and trends without polling devices", async (t) => {
  const html = fs.readFileSync(
    path.join(__dirname, "../frontend/hvac-dashboard.html"),
    "utf8",
  );
  const calls = [];
  const data = {
    metrics: ["wifi_signal", "free_heap", "loop_time"],
    devices: [
      {
        host: "192.168.27.204",
        name: "Blue BR",
        since: Date.now() / 1000 - 120,
        failure: "timeout",
        latest: {
          firmware_version: "1.1.3",
          esphome_version: "2026.12.0 (build)",
          reset_reason: "<img src=x>",
          uptime_days: 1,
        },
        slow: true,
        alerts: { weak_wifi: { at: 400, text: "weak Wi-Fi (-84 dBm)" } },
        samples: [
          [100, -52, null, 55],
          [400, -60, 43000, 892],
        ],
        events: [
          { kind: "recovered", at: 400, seconds: 300 },
          { kind: "offline", at: 100, cause: "timeout" },
        ],
      },
      { host: "ac.local", name: "Legacy" },
    ],
  };
  const { window } = new JSDOM(html, {
    runScripts: "dangerously",
    pretendToBeVisual: true,
    url: "http://localhost/",
    beforeParse(w) {
      w.fetch = async (url) => {
        calls.push(String(url));
        return {
          ok: true,
          status: 200,
          json: async () =>
            String(url).endsWith("/diagnostics")
              ? data
              : { devices: [], role: "admin", username: "admin" },
        };
      };
    },
  });
  t.after(() => window.close());
  const doc = window.document;
  doc.querySelector("#stab-diagnostics").click();
  await window.loadDiagnostics();
  const root = doc.querySelector("#diag-rooms");
  assert.equal(root.querySelectorAll("details").length, 2);
  assert.match(root.textContent, /Offline · timeout/);
  assert.match(root.textContent, /Firmware 1.1.3 · ESPHome 2026.12.0/);
  assert.match(root.textContent, /recovered · after 5m 0s/);
  assert.match(root.textContent, /⚠ weak Wi-Fi \(-84 dBm\) · since/);
  assert.match(root.textContent, /Awaiting poll/);
  assert.equal(root.querySelectorAll("svg").length, 3);
  assert.equal(root.querySelector("img"), null);
  root.querySelector("details").open = true;
  await window.loadDiagnostics();
  assert.ok(root.querySelector("details").open);
  assert.ok(!calls.some((url) => url.endsWith("/poll")));
  window.switchTab("devices");
  assert.equal(
    doc.querySelector("#stab-content-diagnostics").style.display,
    "none",
  );
});
