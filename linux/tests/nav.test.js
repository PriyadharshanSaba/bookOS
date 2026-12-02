// Tests for app/assets/ui/nav.js: Volume wraps around the list (AC16). Run: node --test linux/tests/
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { nextIndex } = require("../../app/assets/ui/nav.js");

test("down from the last item goes to the first", () => {
  assert.strictEqual(nextIndex(4, 5, 1), 0);
});

test("up from the first item goes to the last", () => {
  assert.strictEqual(nextIndex(0, 5, -1), 4);
});

test("normal moves in between", () => {
  assert.strictEqual(nextIndex(1, 5, 1), 2);
  assert.strictEqual(nextIndex(3, 5, -1), 2);
});

test("nothing highlighted yet: the first press highlights the first item", () => {
  assert.strictEqual(nextIndex(-1, 5, 1), 0);
  assert.strictEqual(nextIndex(-1, 5, -1), 0);
});

test("a single item stays put", () => {
  assert.strictEqual(nextIndex(0, 1, 1), 0);
  assert.strictEqual(nextIndex(0, 1, -1), 0);
});
