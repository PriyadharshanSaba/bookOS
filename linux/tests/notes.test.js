// Tests for app/assets/ui/notes.js (pure parts: morning screen + row labels). Run: node --test linux/tests/
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { dayKey, shouldOpenToday, noteMeta, VIEWS } = require("../../app/assets/ui/notes.js");

const at = (d, h, m = 0) => new Date(2026, 11, d, h, m);   // December 2026 (month 11)

test("a bookOS day starts at 04:00", () => {
  assert.strictEqual(dayKey(at(1, 3, 59)), "2026-11-30");
  assert.strictEqual(dayKey(at(1, 4, 0)), "2026-12-01");
});

test("the first look after 04:00 opens Today, once per day", () => {
  assert.strictEqual(shouldOpenToday(at(1, 7), null), true);
  assert.strictEqual(shouldOpenToday(at(1, 8), "2026-12-01"), false);       // already shown today
  assert.strictEqual(shouldOpenToday(at(2, 2), "2026-12-01"), false);       // 2 am still counts as yesterday
  assert.strictEqual(shouldOpenToday(at(2, 4), "2026-12-01"), true);
});

test("the lists, Today first", () => {
  assert.deepStrictEqual(VIEWS.map((v) => v.id), ["today", "todo", "expense", "person", "idea", "unsorted"]);
});

test("row labels: due dates, amounts, unknown time", () => {
  const now = at(1, 9);
  const base = { clock_ok: true, done: false, created_at: at(1, 8).getTime() / 1000 };
  assert.strictEqual(noteMeta({ ...base, type: "todo", due: "2026-12-01" }, now), "today");
  assert.strictEqual(noteMeta({ ...base, type: "todo", due: "2026-12-02" }, now), "tomorrow");
  assert.strictEqual(noteMeta({ ...base, type: "todo", due: "2026-11-28" }, now), "overdue");
  assert.strictEqual(noteMeta({ ...base, type: "todo", due: "2026-12-03" }, now), "Thu 3 Dec");
  assert.strictEqual(noteMeta({ ...base, type: "todo", due: null }, now), "");
  assert.strictEqual(noteMeta({ ...base, type: "expense", amount: 200 }, now), "₹200");
  assert.strictEqual(noteMeta({ ...base, type: "expense", amount: 120000 }, now), "₹1,20,000");
  assert.strictEqual(noteMeta({ ...base, type: "idea", clock_ok: false }, now), "time unknown");   // AC13 mark
});
