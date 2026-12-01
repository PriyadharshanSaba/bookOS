// Tests for app/assets/ui/idle.js (pure policy, fake clock). Run: node --test linux/tests/
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { createIdle, MENU_MS, CALL_MS } = require("../../app/assets/ui/idle.js");

function rig(ctx = {}) {
  const c = Object.assign({ locked: false, view: "menu", call: "none" }, ctx);
  const sent = [];
  let t = 0, timer = null;
  const idle = createIdle({
    context: () => c,
    apply: (mode, call) => sent.push([mode, call]),
    now: () => t,
    setTimeout: (fn, ms) => { timer = { fn, at: t + ms }; return timer; },
    clearTimeout: (h) => { if (timer === h) timer = null; },
  });
  // advance the clock; fire the pending timer if due. late = the UI was frozen past it.
  const advance = (ms, late = 0) => { t += ms; if (timer && t >= timer.at) { const f = timer.fn; timer = null; t += late; f(); } };
  return { c, sent, idle, advance, pending: () => timer && timer.at - t };
}

test("menus dim after 3 s of no input", () => {
  const r = rig();
  r.idle.input("key");
  r.advance(MENU_MS - 1);
  assert.strictEqual(r.idle.mode, "awake");
  r.advance(1);
  assert.strictEqual(r.idle.mode, "dim");
  assert.deepStrictEqual(r.sent, [["dim", false]]);
});

test("the reader never dims further (it stays at the base level)", () => {
  const r = rig({ view: "reader" });
  r.idle.input("key");
  assert.strictEqual(r.pending(), null);
  r.advance(600000);
  assert.strictEqual(r.idle.mode, "awake");
  assert.deepStrictEqual(r.sent, []);
});

test("leaving the reader for a menu arms the 3 s dim again", () => {
  const r = rig({ view: "reader" });
  r.idle.input("key");
  r.c.view = "menu";
  r.idle.input("key");                 // Back key: the library shows
  r.advance(MENU_MS);
  assert.strictEqual(r.idle.mode, "dim");
});

test("input re-arms the timer", () => {
  const r = rig();
  r.idle.input("key");
  r.advance(2000);
  r.idle.touch();
  r.advance(2000);
  assert.strictEqual(r.idle.mode, "awake");
  r.advance(1000);
  assert.strictEqual(r.idle.mode, "dim");
});

test("first key while dim only wakes, and is swallowed", () => {
  const r = rig();
  r.idle.input("key");
  r.advance(MENU_MS);
  assert.strictEqual(r.idle.input("key"), true);
  assert.strictEqual(r.idle.mode, "awake");
  assert.strictEqual(r.idle.input("key"), false);   // the next one acts
  assert.deepStrictEqual(r.sent, [["dim", false], ["awake", false]]);
});

test("a swallowed Power press also swallows its release (no select)", () => {
  const r = rig();
  r.idle.input("key");
  r.advance(MENU_MS);
  assert.strictEqual(r.idle.input("power-down"), true);
  assert.strictEqual(r.idle.input("power-up"), true);
  assert.strictEqual(r.idle.input("power-down"), false);
  assert.strictEqual(r.idle.input("power-up"), false);
});

test("active call: blank after 3 s, a key brings the call screen back", () => {
  const r = rig({ call: "active" });
  r.idle.changed();
  r.advance(CALL_MS);
  assert.strictEqual(r.idle.mode, "blank");
  assert.deepStrictEqual(r.sent, [["awake", true], ["blank", true]]);
  assert.strictEqual(r.idle.input("key"), true);
  assert.strictEqual(r.idle.mode, "awake");
  r.advance(CALL_MS);
  assert.strictEqual(r.idle.mode, "blank");        // and guards again
});

test("ringing: never dims, and an incoming call undims", () => {
  const r = rig();
  r.idle.input("key");
  r.advance(MENU_MS);
  assert.strictEqual(r.idle.mode, "dim");
  r.c.call = "ringing";
  r.idle.changed();
  assert.strictEqual(r.idle.mode, "awake");
  assert.strictEqual(r.pending(), null);
});

test("call ends while blank: screen comes back", () => {
  const r = rig({ call: "active" });
  r.idle.changed();
  r.advance(CALL_MS);
  r.c.call = "none";
  r.idle.changed();
  assert.strictEqual(r.idle.mode, "awake");
  assert.deepStrictEqual(r.sent.at(-1), ["awake", false]);
  r.advance(MENU_MS);
  assert.strictEqual(r.idle.mode, "dim");
});

test("locked (no bookosd: black layer): no timer", () => {
  const r = rig({ locked: true });
  r.idle.input("key");
  assert.strictEqual(r.pending(), null);
});

test("timer firing late = the UI was frozen (lock): re-arm, don't dim on wake", () => {
  const r = rig();
  r.idle.input("key");
  r.advance(MENU_MS, 60000);
  assert.strictEqual(r.idle.mode, "awake");
  assert.strictEqual(r.pending(), MENU_MS);
});

test("auto-repeat of the waking Power press is swallowed too (nav.js never sees half a press)", () => {
  const r = rig();
  r.idle.input("key");
  r.advance(MENU_MS);
  assert.strictEqual(r.idle.input("power-down"), true);
  assert.strictEqual(r.idle.input("power-down"), true);   // GTK key repeat while held
  assert.strictEqual(r.idle.input("power-up"), true);
  assert.strictEqual(r.idle.input("power-down"), false);
});
