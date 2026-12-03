// The header API/version badge opens "What's new" (whats-new.js); build info moved to the ··· menu.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const HTML = fs.readFileSync(path.join(__dirname, "..", "frontend", "hvac-dashboard.html"), "utf8");

test("version badge is the What's new trigger", () => {
  const badge = HTML.match(/<span id="api-status"[^>]*>/)[0];
  assert.match(badge, /\bdata-whats-new\b/);
  assert.doesNotMatch(badge, /openBuildInfo/);
  assert.match(HTML, /<script src="whats-new\.js"/);
});

test("build info stays reachable from the menu", () => {
  assert.match(HTML, /id="menu-build-info" onclick="openBuildInfo\(\);closeMenu\(\)"/);
});
