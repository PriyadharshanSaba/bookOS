/* bookOS on-screen keyboard: a reusable component (the phone has no other).
 *
 *   bookosKeyboard({ title, value, maxWords, maxLength, onDone(text), onCancel() })
 *
 * QWERTY + backspace + space + Done, as a full-screen layer ([data-layer], so
 * nav.js drives it: Volume moves key by key, Power presses; touch is the fast
 * path). Back cancels. Load it after the modules that open it: Back hooks run
 * newest-first, so the keyboard closes before the screen beneath it.
 */
(() => {
  "use strict";

  const ROWS = ["qwertyuiop", "asdfghjkl", "zxcvbnm"];
  let kb = null, opts = null, text = "";

  const el = (tag, cls, t) => { const e = document.createElement(tag); if (cls) e.className = cls; if (t != null) e.textContent = t; return e; };
  const words = (s) => s.trim().split(/\s+/).filter(Boolean).length;
  const tidy = (s) => { const t = s.trim().replace(/\s+/g, " "); return t ? t[0].toUpperCase() + t.slice(1) : ""; };

  function paint() {
    kb.querySelector(".kb-text").textContent = tidy(text) || "";
    const sp = kb.querySelector(".kb-space");
    sp.disabled = !text.trim() || text.endsWith(" ") || (opts.maxWords && words(text) >= opts.maxWords);
    kb.querySelector(".kb-done").disabled = !text.trim();
  }

  function press(k) {
    if (k === "⌫") text = text.slice(0, -1);
    else if (k === " ") { if (!kb.querySelector(".kb-space").disabled) text += " "; }
    else if (text.length < (opts.maxLength || 24)) text += k;
    paint();
  }

  function key(label, cls, value) {
    const b = el("button", "kb-key " + (cls || ""), label);
    b.type = "button"; b.dataset.nav = ""; b.dataset.navId = "kb:" + (value ?? label);
    b.onclick = () => (value === "done" ? done() : press(value ?? label));
    return b;
  }

  function open(o) {
    close();
    opts = o || {}; text = (opts.value || "").toLowerCase();
    kb = el("section", "kb"); kb.dataset.layer = "";
    const bar = el("header", "kb-bar");
    const back = el("button", "kb-back", "‹"); back.type = "button"; back.dataset.navSkip = ""; back.onclick = cancel;
    bar.append(back, el("h2", "kb-title", opts.title || "Type"));
    const field = el("div", "kb-field"); field.append(el("span", "kb-text"), el("span", "kb-caret"));
    const keys = el("div", "kb-keys");
    for (const r of ROWS) { const row = el("div", "kb-row"); for (const ch of r) row.append(key(ch)); keys.append(row); }
    keys.lastChild.append(key("⌫", "kb-del"));
    const last = el("div", "kb-row");
    last.append(key("space", "kb-space", " "), key("Done", "kb-done", "done"));
    keys.append(last);
    kb.append(bar, field, el("p", "kb-hint", opts.maxWords ? `Up to ${opts.maxWords} word${opts.maxWords > 1 ? "s" : ""}` : ""), keys);
    document.body.appendChild(kb);
    paint();
  }

  function done() { const t = tidy(text); const cb = opts.onDone; close(); if (t && cb) cb(t); }
  function cancel() { const cb = opts && opts.onCancel; close(); if (cb) cb(); }
  function close() { if (!kb) return false; kb.remove(); kb = null; return true; }

  window.bookosKeyboard = open;
  if (typeof window.bookosOnBack === "function") window.bookosOnBack(() => (kb ? (cancel(), true) : false));
})();
