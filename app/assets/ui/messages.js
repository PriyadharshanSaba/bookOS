/* bookOS messages module: read and delete SMS (5 slots, FIFO).
 *
 * Separate and optional (remove its <script>/<link> lines from index.html).
 * Needs the Linux shell's /api/phone/messages (bookos_phone.py): the modem
 * keeps at most 5 received messages; when a 6th arrives the oldest is deleted
 * there. Messages stay on the modem/SIM: nothing is copied to userdata or git.
 * Read/unread is remembered on the phone (localStorage), keyed by sender+time
 * because the modem's message ids change after a reboot.
 *
 *   The messages are rows in the Phone screen itself, below the contacts
 *   (phone.js slot, "bookos:phone-list"): sender, time, unread dot. "1 new"
 *   also shows on the home Phone row ("bookos:phone-badge"). Select -> message.
 *   Delete: press once ("Press again to delete"), press again to delete.
 */
(() => {
  "use strict";

  const API = location.origin + "/api/phone/";
  const READ_KEY = "bookos:messages:read";
  const MSG_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 5h16v11H9l-5 4z" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg>';
  const CHEV = '<svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>';

  let data = { max: 5, messages: [] };
  let contacts = [];                     // to show "Amma" instead of a number
  const tail = (n) => String(n || "").replace(/\D/g, "").slice(-10);
  const who = (from) => { const c = tail(from).length >= 7 && contacts.find((x) => tail(x.number) === tail(from)); return c ? c.name : (from || "Unknown"); };
  let available = false;
  let detail = null;
  const read = new Set(load());

  function load() { try { return JSON.parse(localStorage.getItem(READ_KEY)) || []; } catch { return []; } }
  function save() {
    // Forget keys of messages that no longer exist (FIFO / deleted).
    const live = new Set(data.messages.map(key));
    for (const k of [...read]) if (!live.has(k)) read.delete(k);
    try { localStorage.setItem(READ_KEY, JSON.stringify([...read])); } catch { /* full */ }
  }
  const key = (m) => m.from + "|" + m.time;
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const unread = () => data.messages.filter((m) => !read.has(key(m))).length;

  function when(iso) {
    const d = new Date(iso);
    if (isNaN(d)) return "";
    const today = new Date().toDateString() === d.toDateString();
    return today ? d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
      : d.toLocaleDateString([], { day: "numeric", month: "short" }) + ", " + d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  }

  function layer(cls) {
    const s = el("section", "ph " + cls);
    s.dataset.layer = "";
    document.body.appendChild(s);
    return s;
  }
  function bar(title, onBack, meta) {
    const b = el("header", "ph-bar");
    const back = el("button", "ph-back", "‹");
    back.type = "button"; back.dataset.navSkip = ""; back.onclick = onBack;
    b.append(back, el("h2", "ph-title", title), el("span", "ph-sig", meta || ""));
    return b;
  }

  // ---------- rows in the Phone screen + badge on the home Phone row ----------
  let slot = null;                       // phone.js's slot while the Phone screen is open
  function badge() {
    const u = unread();
    window.dispatchEvent(new CustomEvent("bookos:phone-badge", { detail: { text: u ? `${u} new` : "" } }));
  }
  function renderRows() {
    badge();
    if (!slot || !slot.isConnected) { slot = null; return; }
    slot.textContent = "";
    for (const m of data.messages) {
      const r = el("button", "row msg-row" + (read.has(key(m)) ? "" : " unread"));
      r.type = "button"; r.dataset.nav = ""; r.dataset.navId = "msg:" + key(m);
      r.innerHTML = `<span class="row-icon">${MSG_SVG}</span>`;
      r.append(el("span", "row-label", who(m.from)), el("span", "row-meta", when(m.time)));
      r.insertAdjacentHTML("beforeend", CHEV);
      r.onclick = () => openDetail(m);
      slot.append(r);
    }
  }
  window.addEventListener("bookos:phone-list", (e) => { slot = e.detail.slot; renderRows(); });

  // ---------- one message ----------
  function openDetail(m) {
    closeDetail();
    read.add(key(m)); save(); renderRows();
    detail = layer("msg-detail-layer");
    const body = el("div", "ph-body msg-body"); body.dataset.scroll = "";
    body.append(el("p", "msg-when", when(m.time)), el("p", "msg-text", m.text));
    const foot = el("div", "msg-foot");
    const del = el("button", "ph-act msg-del", "Delete");
    del.type = "button"; del.dataset.nav = ""; del.dataset.navId = "msg:delete";
    let armed = false;
    del.onclick = async () => {
      if (!armed) { armed = true; del.textContent = "Press again to delete"; return; }
      del.disabled = true; del.textContent = "Deleting…";
      const res = await fetch(API + "delete-sms", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: m.path }) }).then((r) => r.json()).catch(() => ({ ok: false }));
      if (res.ok) {
        data.messages = data.messages.filter((x) => x.path !== m.path);
        save(); closeDetail(); renderRows();
      } else { del.disabled = false; armed = false; del.textContent = "Couldn't delete. Try again"; }
    };
    foot.append(del);
    detail.append(bar(who(m.from), closeDetail), body, foot);
  }
  function closeDetail() { if (!detail) return false; detail.remove(); detail = null; return true; }

  // ---------- watching ----------
  let sig = "";
  async function poll() {
    let next;
    try {
      const st = await fetch(API + "status", { cache: "no-store" }).then((r) => r.json());
      available = !!st.available;
      if (!available) return;
      next = await fetch(API + "messages", { cache: "no-store" }).then((r) => r.json());
      if (!contacts.length) contacts = await fetch(API + "contacts", { cache: "no-store" }).then((r) => r.json()).catch(() => []);
    } catch { return; }
    // Re-render only on change: a re-render would drop the Volume-key highlight.
    const nsig = JSON.stringify(next.messages.map(key));
    if (nsig === sig) return;
    sig = nsig; data = next;
    renderRows();
  }

  if (typeof window.bookosOnBack === "function") window.bookosOnBack(() => closeDetail());
  window.addEventListener("bookos:home", () => { closeDetail(); });
  // Pushed, not polled: see phone.js (bookosPhoneChanged). 60 s safety net.
  window.bookosPhoneChanged = window.bookosPhoneChanged || (() => window.dispatchEvent(new Event("bookos:phone-changed")));
  window.addEventListener("bookos:phone-changed", poll);
  poll();
  setInterval(poll, 60000);
})();
