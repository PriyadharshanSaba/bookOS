/* bookOS Notes: the voice notes you made by holding Home, filed and listed.
 *
 * Separate and optional (remove its <script>/<link> lines from index.html).
 * Needs the Linux shell's /api/notes (bookos.py + notes_store.py); the worker
 * service (notes_worker.py) fills the database from your recordings.
 *
 *   Home row "Notes" (n for today)  ->  Today: open to-dos (due today, overdue
 *   or undated), yesterday's ideas and expenses, then one row per list.
 *   Select a note -> Done (to-dos), Clear (delete) or "File as ..." (a
 *   correction: the sorter learns from it).
 *   Morning: the first time the UI runs after 04:00 each day it opens Today.
 *   One timer aimed at the next 04:00; while the phone is locked the UI is
 *   frozen, and the late timer fires as soon as it wakes: that is "the first
 *   look of the day". No polling.
 *
 * Pure parts (dayKey, shouldOpenToday, noteMeta, VIEWS) are tested with node:
 * linux/tests/notes.test.js; the browser wiring is below them.
 */
(() => {
  "use strict";

  const DAY_START_H = 4;
  const VIEWS = [
    { id: "today", label: "Today" },
    { id: "todo", label: "To-do" },
    { id: "expense", label: "Expenses" },
    { id: "person", label: "People" },
    { id: "idea", label: "Ideas" },
    { id: "unsorted", label: "Unsorted" },
  ];
  const TYPES = ["todo", "expense", "person", "idea"];
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

  const pad = (n) => String(n).padStart(2, "0");
  const ymd = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

  // A bookOS day runs 04:00 -> 04:00: a note at 1 am belongs to the evening before.
  function dayKey(date) {
    return ymd(new Date(date.getTime() - DAY_START_H * 3600e3));
  }
  function shouldOpenToday(now, lastKey) {
    return dayKey(now) !== lastKey;
  }

  // ₹1,20,000: Indian digit grouping.
  function rupees(n) {
    const s = String(Math.round(n));
    if (s.length <= 3) return "₹" + s;
    const head = s.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",");
    return "₹" + head + "," + s.slice(-3);
  }

  function dueLabel(iso, now) {
    const [y, m, d] = iso.split("-").map(Number);
    const due = new Date(y, m - 1, d);
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    const days = Math.round((due - today) / 864e5);
    if (days < 0) return "overdue";
    if (days === 0) return "today";
    if (days === 1) return "tomorrow";
    return `${WEEKDAYS[due.getDay()]} ${due.getDate()} ${MONTHS[due.getMonth()]}`;
  }

  function noteMeta(note, now) {
    if (note.type === "todo" && note.due) return dueLabel(note.due, now);
    if (note.type === "expense" && note.amount != null) return rupees(note.amount);
    if (!note.clock_ok) return "time unknown";
    return "";
  }

  if (typeof module !== "undefined") {   // node tests
    module.exports = { dayKey, shouldOpenToday, noteMeta, VIEWS, rupees };
    return;
  }

  // ---------------------------------------------------------------- browser
  const API = location.origin + "/api/notes";
  const LAST_KEY = "bookos:notes:morning";
  const NOTE_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3" fill="none" stroke="currentColor" stroke-width="1.8"/><path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';
  const DOT_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="3" fill="currentColor"/></svg>';
  const CHEV = '<svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  const LABEL = { todo: "To-do", expense: "Expense", person: "Person", idea: "Idea" };

  let available = false;
  const layers = [];                       // open screens, top last
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };

  const get = (view) => fetch(`${API}?view=${view}`, { cache: "no-store" })
    .then((r) => (r.ok ? r.json() : Promise.reject(r.status))).then((j) => j.notes);
  const post = (id, body) => fetch(`${API}/${id}`, { method: "POST", body: JSON.stringify(body) })
    .then((r) => r.json());

  function row(icon, label, meta, onClick, navId) {
    const r = el("button", "row");
    r.type = "button"; r.dataset.nav = ""; if (navId) r.dataset.navId = navId;
    r.innerHTML = `<span class="row-icon">${icon}</span>`;
    r.append(el("span", "row-label", label), el("span", "row-meta", meta || ""));
    r.insertAdjacentHTML("beforeend", CHEV);
    r.onclick = onClick;
    return r;
  }
  function open(title) {
    const s = el("section", "nt");
    s.dataset.layer = "";
    const b = el("header", "nt-bar");
    const back = el("button", "nt-back", "‹");
    back.type = "button"; back.dataset.navSkip = ""; back.onclick = closeTop;
    b.append(back, el("h2", "nt-title", title));
    const body = el("div", "nt-body rows"); body.dataset.scroll = "";
    s.append(b, body);
    document.body.appendChild(s);
    layers.push(s);
    return body;
  }
  function closeTop() { const s = layers.pop(); if (!s) return false; s.remove(); refreshTop(); return true; }
  function closeAll() { while (layers.length) layers.pop().remove(); }
  function refreshTop() { const s = layers[layers.length - 1]; if (s && s.refresh) s.refresh(); }

  const noteRow = (n) => row(DOT_SVG, n.text, noteMeta(n, new Date()), () => openNote(n), "nt:" + n.id);

  // ---------- Today ----------
  async function openToday() {
    const body = open("Today");
    const screen = body.parentNode;
    screen.refresh = async () => {
      let notes = [];
      try { notes = await get("today"); } catch { /* keep empty */ }
      body.textContent = "";
      const todos = notes.filter((n) => n.type === "todo");
      const yday = notes.filter((n) => n.type !== "todo");
      body.append(el("h3", "nt-head", "To-do"));
      if (todos.length) todos.forEach((n) => body.append(noteRow(n)));
      else body.append(el("p", "nt-empty", "Nothing due. Hold Home to add a note."));
      if (yday.length) {
        body.append(el("h3", "nt-head", "Yesterday"));
        yday.forEach((n) => body.append(noteRow(n)));
      }
      body.append(el("h3", "nt-head", "Lists"));
      for (const v of VIEWS.slice(1)) body.append(row(NOTE_SVG, v.label, "", () => openList(v), "nt:list:" + v.id));
    };
    await screen.refresh();
  }

  // ---------- one list ----------
  async function openList(v) {
    const body = open(v.label);
    const screen = body.parentNode;
    screen.refresh = async () => {
      let notes = [];
      try { notes = await get(v.id); } catch { /* keep empty */ }
      body.textContent = "";
      notes.forEach((n) => body.append(noteRow(n)));
      if (!notes.length) body.append(el("p", "nt-empty", "No notes here yet."));
    };
    await screen.refresh();
  }

  // ---------- one note: done / file as ----------
  function openNote(n) {
    const body = open(n.type ? LABEL[n.type] : "Unsorted");
    const when = n.clock_ok ? new Date(n.created_at * 1000).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }) : "time unknown";
    body.append(el("p", "nt-text", n.text), el("p", "nt-when", [when, noteMeta(n, new Date())].filter(Boolean).join(" · ")));
    const act = async (payload) => { await post(n.id, payload).catch(() => null); closeTop(); };
    if (n.type === "todo" && !n.done) body.append(row(DOT_SVG, "Mark done", "", () => act({ done: true }), "nt:done"));
    body.append(row(DOT_SVG, "Clear", "deletes it", () => act({ clear: true }), "nt:clear"));
    for (const t of TYPES) {
      if (t !== n.type) body.append(row(DOT_SVG, "File as " + LABEL[t], "", () => act({ type: t }), "nt:as:" + t));
    }
  }

  // ---------- home row + morning ----------
  async function homeRow() {
    const slot = document.getElementById("home-extras");
    if (!slot) return;
    let today;
    try { today = await get("today"); available = true; } catch { return; }   // no notes backend here
    let r = slot.querySelector(".nt-home");
    if (!r) {
      r = row(NOTE_SVG, "Notes", "", openToday, "home:notes");
      r.classList.add("nt-home");
      slot.appendChild(r);
    }
    const open_ = today.filter((n) => n.type === "todo").length;
    r.querySelector(".row-meta").textContent = open_ ? `${open_} to do` : "";
  }

  function lastKey() { try { return localStorage.getItem(LAST_KEY); } catch { return null; } }
  function morning() {
    const now = new Date();
    if (available && shouldOpenToday(now, lastKey())) {
      try { localStorage.setItem(LAST_KEY, dayKey(now)); } catch { /* private */ }
      closeAll();
      openToday();
    }
    // One timer to the next 04:00 (fires late, right after a wake, if the UI was frozen).
    const next = new Date(now); next.setHours(DAY_START_H, 0, 5, 0);
    if (next <= now) next.setDate(next.getDate() + 1);
    clearTimeout(morning.t);
    morning.t = setTimeout(morning, next - now);
  }

  if (window.bookosOnBack) window.bookosOnBack(() => closeTop());
  window.addEventListener("bookos:home", closeAll);
  window.addEventListener("bookos:home-shown", () => homeRow().then(() => { if (!morning.t) morning(); }));
})();
