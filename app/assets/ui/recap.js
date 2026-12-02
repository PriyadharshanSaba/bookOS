/* bookOS Recap + Who's who: help with the book, never ahead of the reader.
 *
 * Two buttons in the reader's toolbar, both only on request:
 *   Recap       "Just before this" (the last few parts read) and
 *               "The story so far" (one line per finished chapter)
 *   Who's who   the people met so far, most recently seen first; Power opens
 *               a card: how they came in + the latest about them
 *
 * Everything comes from the book's pack (GET /api/pack/<id>, see linux/bookpack.py)
 * and passes through visible(): an item is shown only if its chapter is behind
 * the reader, or it is in this chapter at or before what has been on screen.
 * That one rule is the spoiler guarantee.
 *
 * Buttons only: Volume moves / scrolls, Power selects, Back closes.
 */
(() => {
  "use strict";

  // ---------------------------------------------------------------- pure (node tests)
  // pos: {book, href, spine: [href...], readTo} from bookos.js (window.bookosReaderPos)
  function where(item, pos) { return [pos.spine.indexOf(item.href), item.at]; }
  const before = (a, b) => a[0] - b[0] || a[1] - b[1];

  function visible(item, pos) {
    if (!pos || !item) return false;
    const i = pos.spine.indexOf(item.href), cur = pos.spine.indexOf(pos.href);
    if (i < 0 || cur < 0) return false;
    return i < cur || (i === cur && item.at <= pos.readTo + 1e-9);
  }

  function recapModel(pack, pos) {
    const recaps = [], lines = [];
    for (const ch of (pack && pack.chapters) || []) {
      for (const part of ch.parts || []) {
        for (const q of part.recap || []) {
          const it = { text: q.text, at: q.at, href: ch.href, title: ch.title };
          if (visible(it, pos)) recaps.push(it);
        }
      }
      if (ch.line) {
        const ln = { text: ch.line.text, at: ch.line.at, href: ch.href, title: ch.title };
        if (visible(ln, pos)) lines.push(ln);
      }
    }
    const sort = (xs) => xs.sort((a, b) => before(where(a, pos), where(b, pos)));
    return { justBefore: sort(recaps).slice(-3), storySoFar: sort(lines) };
  }

  function seenNotes(person, pos) {
    return (person.notes || []).filter((n) => visible(n, pos)).sort((a, b) => before(where(a, pos), where(b, pos)));
  }

  function peopleModel(pack, pos) {
    const out = [];
    for (const p of (pack && pack.people) || []) {
      const seen = seenNotes(p, pos);
      if (seen.length) out.push({ name: p.name, aliases: p.aliases || [], person: p, last: seen[seen.length - 1] });
    }
    return out.sort((a, b) => before(where(b.last, pos), where(a.last, pos)));
  }

  function card(person, pos) {
    const seen = seenNotes(person, pos);
    if (!seen.length) return [];
    const intro = seen.find((n) => n.kind === "intro") || seen[0];
    return [intro, ...seen.slice(-2).filter((n) => n !== intro)];
  }

  const sourceLabel = (pack) => (pack && pack.source === "phone" ? "Quoted from the book" : "");
  const emptyText = (pack) => (pack
    ? "Nothing yet. You're at the beginning of the book."
    : "This book is still being prepared. Try again in a minute.");

  if (typeof module !== "undefined") {   // node tests
    module.exports = { visible, recapModel, peopleModel, card, sourceLabel, emptyText };
    return;
  }

  // ---------------------------------------------------------------- browser
  const $ = (s) => document.querySelector(s);
  const btnRecap = $("#tb-recap"), btnPeople = $("#tb-people");
  if (!btnRecap || !btnPeople || !window.bookosReaderPos) return;
  btnRecap.hidden = false; btnPeople.hidden = false;

  const CHEV = '<svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  const PERSON = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="3.6" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M5 20c.8-3.6 3.6-5.6 7-5.6s6.2 2 7 5.6" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const layers = [];
  const cache = new Map();             // book id -> pack (only successes are kept)

  async function loadPack(id) {
    if (cache.has(id)) return cache.get(id);
    try {
      const r = await fetch(`${location.origin}/api/pack/${encodeURIComponent(id)}`, { cache: "no-store" });
      if (!r.ok) return null;
      const pack = await r.json();
      cache.set(id, pack);
      return pack;
    } catch { return null; }
  }

  function open(title, pack) {
    const s = el("section", "rc");
    s.dataset.layer = "";
    s.setAttribute("role", "dialog");
    s.setAttribute("aria-label", title);
    const bar = el("header", "rc-bar");
    const back = el("button", "rc-back", "‹");
    back.type = "button"; back.dataset.navSkip = ""; back.setAttribute("aria-label", "Back"); back.onclick = closeTop;
    bar.append(back, el("h2", "rc-title", title));
    const label = sourceLabel(pack);
    if (label) bar.append(el("span", "rc-source", label));
    const body = el("div", "rc-body"); body.dataset.scroll = "";
    s.append(bar, body);
    document.body.appendChild(s);
    layers.push(s);
    return body;
  }
  function closeTop() { const s = layers.pop(); if (!s) return false; s.remove(); return true; }
  function closeAll() { while (layers.length) layers.pop().remove(); }

  const quote = (n, showChapter) => {
    const f = el("figure", "rc-quote");
    f.append(el("blockquote", null, n.text));
    if (showChapter && n.title) f.append(el("figcaption", null, n.title));
    return f;
  };

  async function start(render) {
    const pos = window.bookosReaderPos();
    if (!pos) return;
    $("#toolbar").hidden = true;
    const pack = await loadPack(pos.book);
    render(pack, pos);
  }

  function showRecap(pack, pos) {
    const body = open("Recap", pack);
    const m = pack ? recapModel(pack, pos) : { justBefore: [], storySoFar: [] };
    if (!m.justBefore.length && !m.storySoFar.length) { body.append(el("p", "rc-empty", emptyText(pack))); return; }
    if (m.justBefore.length) {
      body.append(el("h3", "rc-head", "Just before this"));
      m.justBefore.forEach((n) => body.append(quote(n, false)));
    }
    if (m.storySoFar.length) {
      body.append(el("h3", "rc-head", "The story so far"));
      const ol = el("ol", "rc-chapters");
      for (const l of m.storySoFar) {
        const li = el("li");
        li.append(el("span", "rc-ch", l.title), el("span", "rc-line", l.text));
        ol.append(li);
      }
      body.append(ol);
    }
  }

  function showPeople(pack, pos) {
    const body = open("Who’s who", pack);
    const list = pack ? peopleModel(pack, pos) : [];
    if (!list.length) { body.append(el("p", "rc-empty", emptyText(pack))); return; }
    body.classList.add("rows");
    const titles = new Map(pack.chapters.map((c) => [c.href, c.title]));
    for (const p of list) {
      const r = el("button", "row");
      r.type = "button"; r.dataset.nav = ""; r.dataset.navId = "rc:" + p.name;
      r.innerHTML = `<span class="row-icon">${PERSON}</span>`;
      r.append(el("span", "row-label", p.name), el("span", "row-meta", titles.get(p.last.href) || ""));
      r.insertAdjacentHTML("beforeend", CHEV);
      r.onclick = () => showCard(p, pack, pos);
      body.append(r);
    }
  }

  function showCard(p, pack, pos) {
    const body = open(p.name, pack);
    const aka = p.aliases.filter((a) => a !== p.name);
    if (aka.length) body.append(el("p", "rc-aka", "Also: " + aka.join(", ")));
    const titles = new Map(((pack && pack.chapters) || []).map((c) => [c.href, c.title]));
    card(p.person, pos).forEach((n, i) => {
      if (i === 1) body.append(el("h3", "rc-head", "Lately"));
      body.append(quote({ ...n, title: titles.get(n.href) }, true));
    });
  }

  btnRecap.onclick = () => start(showRecap);
  btnPeople.onclick = () => start(showPeople);
  if (window.bookosOnBack) window.bookosOnBack(() => closeTop());
  window.addEventListener("bookos:home", closeAll);
})();
