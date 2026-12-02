// Tests for app/assets/ui/recap.js (pure parts: spoiler cut-off, Recap, Who's who). Run: node --test linux/tests/
"use strict";
const test = require("node:test");
const assert = require("node:assert");
const { visible, recapModel, peopleModel, card, sourceLabel, emptyText } = require("../../app/assets/ui/recap.js");

const SPINE = ["front.xhtml", "c1.xhtml", "c2.xhtml", "c3.xhtml"];
const pos = (href, readTo) => ({ book: "b", href, spine: SPINE, readTo });

const PACK = {
  version: 1, source: "phone", book: { file: "t.epub", size: 1 },
  chapters: [
    { href: "c1.xhtml", title: "I", line: { text: "C1 line", at: 1 }, parts: [
      { start: 0, end: 0.5, recap: [{ text: "c1 a", at: 0.2 }, { text: "c1 b", at: 0.45 }] },
      { start: 0.5, end: 1, recap: [{ text: "c1 c", at: 0.9 }] }] },
    { href: "c2.xhtml", title: "II", line: { text: "C2 line", at: 1 }, parts: [
      { start: 0, end: 1, recap: [{ text: "c2 a", at: 0.3 }, { text: "c2 b", at: 0.8 }] }] },
    { href: "c3.xhtml", title: "III", line: { text: "C3 line", at: 1 }, parts: [
      { start: 0, end: 1, recap: [{ text: "c3 a", at: 0.5 }] }] },
  ],
  people: [
    { name: "Elizabeth", aliases: ["Lizzy"], notes: [
      { href: "c1.xhtml", at: 0.1, text: "E intro", kind: "intro" },
      { href: "c1.xhtml", at: 0.6, text: "E m1", kind: "mention" },
      { href: "c2.xhtml", at: 0.2, text: "E m2", kind: "mention" },
      { href: "c3.xhtml", at: 0.9, text: "E m3", kind: "mention" }] },
    { name: "Mr. Darcy", aliases: ["Darcy"], notes: [
      { href: "c1.xhtml", at: 0.4, text: "D intro", kind: "intro" },
      { href: "c2.xhtml", at: 0.5, text: "D m1", kind: "mention" }] },
    { name: "Mr. Wickham", aliases: [], notes: [
      { href: "c3.xhtml", at: 0.2, text: "W intro", kind: "intro" }] },
  ],
};

test("AC11 visible: earlier chapters, or earlier in this one; unknown chapters never", () => {
  const p = pos("c2.xhtml", 0.5);
  assert.strictEqual(visible({ href: "c1.xhtml", at: 1 }, p), true);
  assert.strictEqual(visible({ href: "c2.xhtml", at: 0.5 }, p), true);
  assert.strictEqual(visible({ href: "c2.xhtml", at: 0.51 }, p), false);
  assert.strictEqual(visible({ href: "c3.xhtml", at: 0 }, p), false);
  assert.strictEqual(visible({ href: "nowhere.xhtml", at: 0 }, p), false);
  assert.strictEqual(visible({ href: "c1.xhtml", at: 0 }, null), false);
});

test("AC12 recapModel: last 3 part recaps + finished chapter lines", () => {
  const m = recapModel(PACK, pos("c2.xhtml", 0.5));
  assert.deepStrictEqual(m.justBefore.map((q) => q.text), ["c1 b", "c1 c", "c2 a"]);
  assert.deepStrictEqual(m.storySoFar.map((l) => l.text), ["C1 line"]);
  assert.deepStrictEqual(m.storySoFar.map((l) => l.title), ["I"]);
});

test("AC12 recapModel: empty at the start of the book", () => {
  for (const p of [pos("front.xhtml", 1), pos("c1.xhtml", 0.1)]) {
    const m = recapModel(PACK, p);
    assert.deepStrictEqual([m.justBefore, m.storySoFar], [[], []]);
  }
});

test("AC13 peopleModel: met so far, most recently seen first", () => {
  assert.deepStrictEqual(peopleModel(PACK, pos("c2.xhtml", 0.3)).map((p) => p.name), ["Elizabeth", "Mr. Darcy"]);
  assert.deepStrictEqual(peopleModel(PACK, pos("c2.xhtml", 0.6)).map((p) => p.name), ["Mr. Darcy", "Elizabeth"]);
  assert.deepStrictEqual(peopleModel(PACK, pos("c1.xhtml", 0.05)), []);
});

test("AC13 card: intro + last 2 visible notes, nothing after the position", () => {
  const eliz = PACK.people[0];
  assert.deepStrictEqual(card(eliz, pos("c2.xhtml", 0.5)).map((n) => n.text), ["E intro", "E m1", "E m2"]);
  assert.deepStrictEqual(card(eliz, pos("c1.xhtml", 0.7)).map((n) => n.text), ["E intro", "E m1"]);   // no duplicate intro
  assert.deepStrictEqual(card(eliz, pos("c1.xhtml", 0.2)).map((n) => n.text), ["E intro"]);
  const darcy = PACK.people[1];
  assert.deepStrictEqual(card(darcy, pos("c3.xhtml", 1)).map((n) => n.text), ["D intro", "D m1"]);
});

test("AC14 labels: phone packs say they quote the book; no pack says it's being prepared", () => {
  assert.strictEqual(sourceLabel(PACK), "Quoted from the book");
  assert.strictEqual(sourceLabel({ ...PACK, source: "mac" }), "");
  assert.match(emptyText(null), /prepar/i);
  assert.match(emptyText(PACK), /nothing yet|beginning/i);
});
