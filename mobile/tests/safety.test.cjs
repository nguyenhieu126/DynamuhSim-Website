const { test } = require("node:test");
const assert = require("node:assert/strict");
const load = require("./load.cjs")();
const { validateSettings, validBackendUrl } = load("services/settings");
const { defaultSettings } = load("data/settings");
const { liveSnapshot } = load("services/providers");

test("only backend live telemetry is displayed", () => {
  const live = { source: "live", status: { state: "STOPPED" }, telemetry: null };
  assert.equal(liveSnapshot(live), live);
  assert.equal(liveSnapshot({ ...live, source: "demo" }), null);
  assert.equal(liveSnapshot({ ...live, source: "unavailable" }), null);
  assert.equal(liveSnapshot({ source: "live" }), null);
  assert.equal(liveSnapshot(null), null);
});

test("settings validate URL, numeric ranges and watchdog ordering", () => {
  assert.equal(validateSettings(defaultSettings), null);
  assert.ok(validateSettings({ ...defaultSettings, robotName: " " }));
  assert.ok(validateSettings({ ...defaultSettings, maxSpeed: NaN }));
  assert.ok(
    validateSettings({
      ...defaultSettings,
      commandTimeout: 1,
      watchdogTimeout: 0.5,
    }),
  );
  assert.equal(validBackendUrl("http://localhost:8000"), false);
  assert.equal(validBackendUrl("https://operator:secret@robot.example"), false);
  assert.equal(validBackendUrl("https://robot.example"), true);
});
