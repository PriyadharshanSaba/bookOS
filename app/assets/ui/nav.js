/* bookOS button navigation: run the whole OS from the phone's buttons.
 *
 *   Volume Down / Up   move the highlight (black row) down / up
 *   Power, short       select the highlighted row
 *   Power, hold 0.5 s  lock (screen black); any Power press unlocks
 *   (Back / Home keys are handled by bookos.js)
 *
 * Generic: screens and overlays mark themselves [data-layer]; their menu items
 * [data-nav] (else every visible <button> not marked [data-nav-skip]). The
 * topmost visible layer (last in document order) gets the keys. A layer with
 * no items scrolls its [data-scroll] element instead, and Power closes it.
 * The reader (data-layer="reader") is special: Volume turns pages, Power
 * opens the toolbar. Touching the screen clears the highlight.
 *
 * Volume wraps around: Down on the last item goes to the first, Up on the
 * first to the last (nextIndex, tested with node: linux/tests/nav.test.js).
 *
 * Power timing lives here, not in the shell: bookos.py only reports
 * bookosPowerDown() / bookosPowerUp(). Long press (not double press) because
 * a double press would delay every single selection by the double-press window.
 */
(() => {
  "use strict";

  // Next highlighted index in a list of n, wrapping around; -1 = nothing yet -> the first.
  function nextIndex(at, n, dir) {
    if (at < 0) return 0;
    return (at + dir + n) % n;
  }
  if (typeof module !== "undefined") {   // node tests
    module.exports = { nextIndex };
    return;
  }

  const LONG_PRESS_MS = 500;
  let cur = null;        // highlighted element
  let curId = null;      // its data-nav-id, to find it again after a re-render

  const visible = (el) => !!el && el.getClientRects().length > 0 && !el.closest("[hidden]");
  const locked = () => !!document.getElementById("sleep");

  function topLayer() {
    if (locked()) return null;
    const layers = [...document.querySelectorAll("[data-layer]")].filter(visible);
    return layers[layers.length - 1] || null;
  }

  function items(layer) {
    const own = (el) => el.closest("[data-layer]") === layer && visible(el);
    let list = [...layer.querySelectorAll("[data-nav]")].filter(own);
    if (!list.length) list = [...layer.querySelectorAll("button:not([data-nav-skip])")].filter(own);
    return list;
  }

  function clear() {
    if (cur) cur.classList.remove("nav-focus");
    cur = null; curId = null;
  }

  function setCur(el) {
    if (cur) cur.classList.remove("nav-focus");
    cur = el; curId = (el && el.dataset.navId) || null;
    if (el) { el.classList.add("nav-focus"); el.scrollIntoView({ block: "nearest" }); }
  }

  function find(list) {
    if (list.includes(cur)) return cur;
    return (curId && list.find((e) => e.dataset.navId === curId)) || null;
  }

  function move(dir) {
    const layer = topLayer();
    if (!layer) return;
    if (layer.dataset.layer === "reader") { if (window.bookosPage) window.bookosPage(dir); return; }
    const list = items(layer);
    if (!list.length) {
      const s = layer.querySelector("[data-scroll]") || layer;
      s.scrollBy({ top: dir * s.clientHeight * 0.8 });
      return;
    }
    const at = list.indexOf(find(list));
    setCur(list[nextIndex(at, list.length, dir)]);
  }

  function select() {
    const layer = topLayer();
    if (!layer) return;
    if (layer.dataset.layer === "reader") { if (window.bookosToggleToolbar) window.bookosToggleToolbar(); return; }
    const list = items(layer);
    if (!list.length) { if (window.bookosBack) window.bookosBack(); return; }   // text sheet: close
    const el = find(list);
    if (!el) { setCur(list[0]); return; }                                        // nothing highlighted yet
    const keep = el.dataset.navId;
    el.click();
    // The screen may have changed. Keep the highlight only on the same logical
    // item (e.g. a filter row that cycles); otherwise start fresh.
    setTimeout(() => {
      const l2 = topLayer();
      const again = keep && l2 && items(l2).find((e) => e.dataset.navId === keep);
      if (again) setCur(again); else clear();
    }, 0);
  }

  // ---------- Power: short = select, hold = lock ----------
  let held = false, timer = 0, consumed = false;
  // hw = true: bookosd (hardware layer) owns the lock. It turns the panel off and
  // freezes this UI at the same 0.5 s; here a long press only means "not select".
  window.bookosPowerDown = (hw) => {
    if (held) return;                 // key repeat while holding
    held = true; consumed = false;
    if (locked()) { window.bookosPower(); consumed = true; return; }   // wake
    timer = setTimeout(() => { timer = 0; consumed = true; clear(); if (!hw) window.bookosPower(); }, LONG_PRESS_MS);
  };
  window.bookosPowerUp = () => {
    held = false;
    if (timer) { clearTimeout(timer); timer = 0; }
    if (!consumed) select();
    consumed = false;
  };

  // Let a module pre-highlight an item (e.g. "Answer" on an incoming call).
  window.bookosNavFocus = (el) => setCur(el);
  window.bookosKey = (k) => (k === "down" ? move(1) : k === "up" ? move(-1) : k === "select" ? select() : undefined);

  document.addEventListener("pointerdown", clear, true);
  // Desktop / QEMU testing with a keyboard: arrows + Enter outside the reader.
  document.addEventListener("keydown", (e) => {
    const layer = topLayer();
    if (!layer || layer.dataset.layer === "reader") return;
    if (e.key === "ArrowDown") { e.preventDefault(); move(1); }
    else if (e.key === "ArrowUp") { e.preventDefault(); move(-1); }
    else if (e.key === "Enter") { e.preventDefault(); select(); }
  });
})();
