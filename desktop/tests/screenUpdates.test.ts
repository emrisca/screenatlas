import assert from "node:assert/strict";
import test from "node:test";

import { withPendingRemovals } from "../src/screenUpdates.ts";

const page = { screens: [{ id: 1 }, { id: 2 }, { id: 3 }], total: 3 };

test("a concurrent refresh keeps optimistically removed rows hidden", () => {
  assert.deepEqual(withPendingRemovals(page, new Set([2])), {
    screens: [{ id: 1 }, { id: 3 }],
    total: 2,
  });
});

test("repeated refreshes with the same pending set stay stable", () => {
  const pending = new Set([2]);
  const first = withPendingRemovals(page, pending);
  assert.deepEqual(withPendingRemovals({ screens: first.screens, total: first.total }, pending), first);
});

test("a page without pending removals is returned untouched", () => {
  assert.equal(withPendingRemovals(page, new Set()), page);
});

test("the total never drops below zero", () => {
  assert.equal(withPendingRemovals({ screens: [], total: 0 }, new Set([9])).total, 0);
});
