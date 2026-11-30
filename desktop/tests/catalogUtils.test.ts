import assert from "node:assert/strict";
import test from "node:test";

import {
  extractHost,
  filterFacetList,
  folderBasename,
  formatDimensions,
  isTallCapture,
  normalizeUrl,
  stepSelection,
} from "../src/catalogUtils.ts";

test("normalizeUrl adds https when omitted and rejects non-http schemes", () => {
  assert.equal(normalizeUrl("linear.app/pricing"), "https://linear.app/pricing");
  assert.equal(normalizeUrl("http://127.0.0.1:8765"), "http://127.0.0.1:8765/");
  assert.equal(normalizeUrl("javascript:alert(1)"), null);
  assert.equal(normalizeUrl("   "), null);
});

test("extractHost strips www and handles invalid URLs", () => {
  assert.equal(extractHost("https://www.raycast.com/pro"), "raycast.com");
  assert.equal(extractHost("https://linear.app/"), "linear.app");
  assert.equal(extractHost("not-a-url"), null);
  assert.equal(extractHost(null), null);
});

test("folderBasename extracts the final directory name", () => {
  assert.equal(folderBasename("/Users/abelmora/Documents/Temp/"), "Temp");
  assert.equal(folderBasename("C:\\Screens\\RefLib"), "RefLib");
  assert.equal(folderBasename(null), "No library");
});

test("formatDimensions and isTallCapture distinguish viewport vs full-page captures", () => {
  assert.equal(formatDimensions(3360, 1764), "3360×1764");
  assert.equal(formatDimensions(null, 600), "—");
  assert.equal(isTallCapture(3360, 1764), false);
  assert.equal(isTallCapture(1680, 6133), true);
});

test("filterFacetList matches case-insensitively", () => {
  const apps = ["Linear", "OpenCode", "Supabase Studio"];
  assert.deepEqual(filterFacetList(apps, "code"), ["OpenCode"]);
  assert.deepEqual(filterFacetList(apps, ""), apps);
});

test("stepSelection navigates cleanly within bounds", () => {
  assert.equal(stepSelection([10, 20, 30], 10, 1), 20);
  assert.equal(stepSelection([10, 20, 30], 10, -1), 10);
  assert.equal(stepSelection([10, 20, 30], 30, 1), 30);
  assert.equal(stepSelection([10, 20, 30], null, 1), 10);
  assert.equal(stepSelection([], null, 1), null);
});
