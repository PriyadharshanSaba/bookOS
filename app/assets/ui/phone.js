/* bookOS phone module: basic voice calls (outgoing + incoming).
 *
 * Separate and optional (remove its <script>/<link> lines from index.html).
 * Needs the Linux shell's /api/phone/* (bookos_phone.py + ModemManager); when
 * there's no modem it adds nothing. Plugs into the base page through the same
 * hooks as the field guide: #home-extras, bookosOnBack, bookos:home(-shown),
 * plus nav.js (bookosNavFocus) so one Power press answers / hangs up.
 *
 *   Home row "Phone"  ->  list: Keypad, first 3 contacts, All contacts,
 *   [slot: the messages, from messages.js]  ->  call screen. Other modules fill the slot on "bookos:phone-list"
 *   ({slot}) and can add a badge with "bookos:phone-badge" ({text}).
 *   Incoming call: the call screen opens over everything (and wakes the
 *   screen); Power = Answer, Back = Decline. In a call: Power / Back = Hang up.
 */
(() => {
  "use strict";

  const API = location.origin + "/api/phone/";
  const PHONE_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6.6 3.5l2.6 3.4-1.6 2.3a12 12 0 0 0 7.2 7.2l2.3-1.6 3.4 2.6-1.4 3.1C10.9 20.6 3.4 13.1 3.5 5z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg>';
  const PEOPLE_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="8" r="3.2" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M3 19c.6-3.3 3-5 6-5s5.4 1.7 6 5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/><path d="M16 5.2a3 3 0 0 1 0 5.6M18 14.3c1.6.7 2.6 2.3 3 4.7" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';
  const KEYPAD_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true">' + [5, 12, 19].flatMap((y) => [5, 12, 19].map((x) => `<circle cx="${x}" cy="${y - 1}" r="1.7" fill="currentColor"/>`)).join("") + '<circle cx="12" cy="23" r="1.7" fill="currentColor"/></svg>';
  const CHEV = '<svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>';

  let status = { available: false, calls: [] };
  let contacts = [];
  let list = null;      // the Phone list layer
  let all = null;       // the All contacts layer
  let badge = "";       // e.g. "1 new" from the messages module
  let pad = null;       // the keypad layer
  let callUI = null;    // the call screen layer
  let callStart = 0;    // when the current call became active (for the timer)

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const post = (action, body) => fetch(API + action, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }).then((r) => r.json()).catch(() => ({ ok: false }));
  const nameFor = (num) => { const c = contacts.find((x) => x.number.replace(/^\+91/, "") === String(num).replace(/^\+91/, "")); return c ? c.name : ""; };
  const liveCall = () => status.calls.find((c) => c.state !== "terminated") || null;
  // For idle.js: "ringing" (incoming, never dim) / "active" (dialing, talking:
  // the phone may be at an ear, so the call guard blanks it) / "none".
  window.bookosCallState = () => {
    const c = liveCall();
    if (!c) return "none";
    return c.state === "ringing-in" && c.direction === "incoming" ? "ringing" : "active";
  };

  function layer(cls) {
    const s = el("section", "ph " + cls);
    s.dataset.layer = "";
    document.body.appendChild(s);
    return s;
  }
  function bar(title, onBack) {
    const b = el("header", "ph-bar");
    const back = el("button", "ph-back", "‹");
    back.type = "button"; back.dataset.navSkip = ""; back.onclick = onBack;
    b.append(back, el("h2", "ph-title", title), el("span", "ph-sig"));
    return b;
  }
  function row(icon, label, meta, onClick, navId) {
    const r = el("button", "row");
    r.type = "button"; r.dataset.nav = ""; if (navId) r.dataset.navId = navId;
    r.innerHTML = `<span class="row-icon">${icon}</span>`;
    r.append(el("span", "row-label", label), el("span", "row-meta", meta || ""));
    r.insertAdjacentHTML("beforeend", CHEV);
    r.onclick = onClick;
    return r;
  }
  const sig = () => status.available ? `${status.operator || "No network"} · ${status.signal || 0}%` : "No modem";

  // ---------- home row ----------
  function homeRow() {
    const slot = document.getElementById("home-extras");
    if (!slot || !status.available) return;
    let r = slot.querySelector(".ph-home");
    if (!r) {
      r = row(PHONE_SVG, "Phone", "", openList, "home:phone");
      r.classList.add("ph-home");
      slot.insertBefore(r, slot.firstChild);
    }
    r.querySelector(".row-meta").textContent = sig() + (badge ? " · " + badge : "");
  }
  window.addEventListener("bookos:phone-badge", (e) => { badge = (e.detail && e.detail.text) || ""; homeRow(); });

  // ---------- list: keypad + contacts ----------
  const loadContacts = async () => { contacts = await fetch(API + "contacts", { cache: "no-store" }).then((r) => r.json()).catch(() => contacts); };

  async function openList() {
    await loadContacts();
    closeList();
    list = layer("ph-list-layer");
    const rows = el("div", "ph-body rows"); rows.dataset.scroll = "";
    rows.append(row(KEYPAD_SVG, "Keypad", "", openPad, "ph:keypad"));
    for (const c of contacts.slice(0, 3)) rows.append(contactRow(c));
    if (!contacts.length) rows.append(el("p", "ph-empty", "No contacts yet. Add them on the Mac: make phone-sync"));
    rows.append(row(PEOPLE_SVG, "All contacts", String(contacts.length), openAll, "ph:all"));
    const slot = el("div", "ph-extras");                 // the messages (messages.js)
    rows.append(slot);
    list.append(bar("Phone", closeList), rows);
    window.dispatchEvent(new CustomEvent("bookos:phone-list", { detail: { slot } }));
    list.querySelector(".ph-sig").textContent = sig();
  }
  function closeList() { if (!list) return false; list.remove(); list = null; return true; }
  const contactRow = (c) => row(PHONE_SVG, c.name, c.number, () => dial(c.number), "ph:c:" + c.number);

  // ---------- all contacts ----------
  function openAll() {
    closeAll();
    all = layer("ph-all-layer");
    const rows = el("div", "ph-body rows"); rows.dataset.scroll = "";
    for (const c of contacts) rows.append(contactRow(c));
    if (!contacts.length) rows.append(el("p", "ph-empty", "No contacts yet."));
    all.append(bar("All contacts", closeAll), rows);
    all.querySelector(".ph-sig").textContent = String(contacts.length);
  }
  function closeAll() { if (!all) return false; all.remove(); all = null; return true; }

  // ---------- keypad ----------
  function openPad() {
    closePad();
    pad = layer("ph-pad-layer");
    const shown = el("div", "ph-number", "");
    const keys = el("div", "ph-keys");
    const typed = () => shown.textContent;
    for (const k of ["1", "2", "3", "4", "5", "6", "7", "8", "9", "*", "0", "#"]) {
      const b = el("button", "ph-key", k);
      b.type = "button"; b.dataset.nav = ""; b.dataset.navId = "ph:k:" + k;
      b.onclick = () => { if (typed().length < 20) shown.textContent = typed() + k; };
      keys.append(b);
    }
    const del = el("button", "ph-key ph-del", "⌫");
    del.type = "button"; del.dataset.nav = ""; del.dataset.navId = "ph:k:del";
    del.onclick = () => { shown.textContent = typed().slice(0, -1); };
    const call = el("button", "ph-key ph-call", "Call");
    call.type = "button"; call.dataset.nav = ""; call.dataset.navId = "ph:k:call";
    call.onclick = () => { if (typed()) dial(typed()); };
    keys.append(del, call);
    pad.append(bar("Keypad", closePad), shown, keys);
  }
  function closePad() { if (!pad) return false; pad.remove(); pad = null; return true; }

  // ---------- calls ----------
  async function dial(number) {
    showCall({ path: "", number, state: "dialing", direction: "outgoing" });
    const res = await post("dial", { number });
    if (!res.ok) { setCallText("Call failed", res.error || ""); setTimeout(closeCall, 2500); }
  }

  function showCall(c) {
    if (document.getElementById("sleep") && window.bookosPower) window.bookosPower();   // wake for a call
    if (!callUI) {
      callUI = layer("ph-call-layer");
      callUI.append(el("p", "ph-call-state"), el("h1", "ph-call-name"), el("p", "ph-call-num"), el("div", "ph-call-actions"));
    }
    renderCall(c);
  }

  function setCallText(state, sub) {
    if (!callUI) return;
    callUI.querySelector(".ph-call-state").textContent = state;
    if (sub != null) callUI.querySelector(".ph-call-num").textContent = sub;
  }

  function renderCall(c) {
    const name = nameFor(c.number);
    callUI.querySelector(".ph-call-name").textContent = name || c.number || "Unknown";
    callUI.querySelector(".ph-call-num").textContent = name ? c.number : "";
    const incoming = c.direction === "incoming" && c.state === "ringing-in";
    const label = { dialing: "Calling…", "ringing-out": "Ringing…", "ringing-in": "Incoming call",
      active: "", held: "On hold", terminated: "Call ended" }[c.state] ?? c.state;
    if (c.state === "active" && !callStart) callStart = Date.now();
    callUI.querySelector(".ph-call-state").textContent = c.state === "active" ? timer() : label;

    const acts = callUI.querySelector(".ph-call-actions");
    const want = incoming ? "in" : c.state === "terminated" ? "end" : "out";
    if (acts.dataset.mode === want) return;
    acts.dataset.mode = want; acts.textContent = "";
    const btn = (cls, text, fn) => { const b = el("button", "ph-act " + cls, text); b.type = "button"; b.dataset.nav = ""; b.onclick = fn; acts.append(b); return b; };
    if (want === "in") {
      const a = btn("ph-answer", "Answer", () => post("answer", { path: c.path }));
      btn("ph-hang", "Decline", () => post("hangup", { path: c.path }));
      window.bookosNavFocus && window.bookosNavFocus(a);
    } else if (want === "out") {
      const h = btn("ph-hang", "Hang up", () => { const live = liveCall(); if (live) post("hangup", { path: live.path }); else closeCall(); });
      window.bookosNavFocus && window.bookosNavFocus(h);
    }
  }
  const timer = () => { const s = Math.floor((Date.now() - callStart) / 1000); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };

  function closeCall() { if (!callUI) return false; callUI.remove(); callUI = null; callStart = 0; return true; }

  // ---------- watching the modem ----------
  let endedAt = 0;
  async function poll() {
    try { status = await fetch(API + "status", { cache: "no-store" }).then((r) => r.json()); } catch { return; }
    homeRow();
    const c = liveCall();
    if (c) { endedAt = 0; showCall(c); return; }
    if (callUI) {                                  // the call just ended: show it briefly
      if (!endedAt) { endedAt = Date.now(); setCallText("Call ended"); callUI.querySelector(".ph-call-actions").textContent = ""; callUI.querySelector(".ph-call-actions").dataset.mode = "end"; }
      else if (Date.now() - endedAt > 1500) { closeCall(); endedAt = 0; }
    }
  }

  // ---------- wiring ----------
  if (typeof window.bookosOnBack === "function") {
    window.bookosOnBack(() => {
      if (callUI) {                                // Back = decline / hang up
        const c = liveCall();
        if (c) post("hangup", { path: c.path }); else closeCall();
        return true;
      }
      return closePad() || closeAll() || closeList();
    });
  }
  window.addEventListener("bookos:home", () => { closePad(); closeAll(); closeList(); });   // a call screen stays
  window.addEventListener("bookos:home-shown", homeRow);
  // No polling: bookos.py calls bookosPhoneChanged() after every modem change
  // (bookos_phone.py listens to ModemManager's D-Bus signals). A 1 s tick runs
  // only while the call screen is open (call timer, "Call ended"); a 60 s poll
  // is a safety net.
  window.bookosPhoneChanged = window.bookosPhoneChanged || (() => window.dispatchEvent(new Event("bookos:phone-changed")));
  let tick = 0;
  const pollAndTick = () => poll().then(() => {
    if (callUI && !tick) tick = setInterval(pollAndTick, 1000);
    else if (!callUI && tick) { clearInterval(tick); tick = 0; }
  });
  window.addEventListener("bookos:phone-changed", pollAndTick);
  loadContacts().then(pollAndTick);     // names for incoming calls, even before the list is opened
  setInterval(pollAndTick, 60000);
})();
