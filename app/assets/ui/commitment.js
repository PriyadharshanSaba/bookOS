/* bookOS commitment tile: "what am I committed to right now?"
 *
 * Separate and optional (remove its <script>/<link> lines from index.html).
 * A tile at the top of home (slot #home-top), same size as the other rows:
 *   your own commitment      NOW  · Deep work         since 4:12 PM
 *   else a calendar event    NOW  · Design review     → 5:30 PM
 *   else the next event      NEXT · Gym               7:00 PM
 *   else                     NOW  · Free
 * Selecting it opens an agenda: a commitment row (Set commitment, opening the
 * on-screen keyboard: 2 words; or Commitment done), then the events of today
 * and the next 3 days, one row each, so Volume scrolls through them.
 * Calendar: /api/calendar (bookos_calendar.py, Google via Apps Script). Your
 * commitment lives in localStorage (user data, backed up by phone-backup).
 */
(() => {
  "use strict";

  const KEY = "bookos:commitment";
  const API = location.origin + "/api/calendar";
  const DAYS = 3;
  let cal = { configured: false, events: [], fetched: null, error: "" };
  let agenda = null;

  const el = (tag, cls, t) => { const e = document.createElement(tag); if (cls) e.className = cls; if (t != null) e.textContent = t; return e; };
  const mine = () => { try { return JSON.parse(localStorage.getItem(KEY)); } catch { return null; } };
  const setMine = (v) => { try { v ? localStorage.setItem(KEY, JSON.stringify(v)) : localStorage.removeItem(KEY); } catch { /* full */ } };
  const hm = (d) => d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const dayStart = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const events = () => cal.events.map((e) => ({ title: e.title || "(no title)", start: new Date(e.start), end: new Date(e.end) }))
    .filter((e) => !isNaN(e.start) && !isNaN(e.end));

  function dayLabel(d) {
    const diff = Math.round((dayStart(d) - dayStart(new Date())) / 864e5);
    if (diff === 0) return "Today";
    if (diff === 1) return "Tomorrow";
    return d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
  }

  // What the tile says: [tag, text, meta]
  function now() {
    const c = mine();
    if (c && c.text) return ["Now", c.text, "since " + hm(new Date(c.since))];
    const t = new Date(), evs = events();
    const cur = evs.find((e) => e.start <= t && t < e.end);
    if (cur) return ["Now", cur.title, "→ " + hm(cur.end)];
    const horizon = new Date(dayStart(t).getTime() + (DAYS + 1) * 864e5);
    const next = evs.find((e) => e.start > t && e.start < horizon);
    if (next) return ["Next", next.title, (dayLabel(next.start) === "Today" ? "" : dayLabel(next.start) + " ") + hm(next.start)];
    return ["Now", "Free", ""];
  }

  // ---------- the tile ----------
  let tile = null;
  function paintTile() {
    const slot = document.getElementById("home-top");
    if (!slot) return;
    if (!tile) {
      tile = el("button", "row cm-tile");
      tile.type = "button"; tile.dataset.nav = ""; tile.dataset.navId = "home:commitment";
      tile.append(el("span", "cm-tag"), el("span", "row-label"), el("span", "row-meta"));
      tile.insertAdjacentHTML("beforeend", '<svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>');
      tile.onclick = openAgenda;
      slot.prepend(tile);
    }
    const [tag, text, meta] = now();
    tile.querySelector(".cm-tag").textContent = tag;
    tile.querySelector(".row-label").textContent = text;
    tile.querySelector(".row-meta").textContent = meta;
    tile.classList.toggle("mine", !!(mine() && mine().text));
  }

  // ---------- the agenda ----------
  function openAgenda() {
    closeAgenda();
    fetch(API + "/refresh", { method: "POST" }).catch(() => {});        // fresh data if online
    setTimeout(poll, 4000);
    agenda = el("section", "cm"); agenda.dataset.layer = "";
    const bar = el("header", "cm-bar");
    const back = el("button", "cm-back", "‹"); back.type = "button"; back.dataset.navSkip = ""; back.onclick = closeAgenda;
    bar.append(back, el("h2", "cm-title", "Commitments"));
    const body = el("div", "cm-body rows"); body.dataset.scroll = "";
    agenda.append(bar, body);
    document.body.appendChild(agenda);
    renderAgenda();
  }

  function renderAgenda() {
    if (!agenda) return;
    const body = agenda.querySelector(".cm-body");
    body.textContent = "";
    const c = mine();
    const action = el("button", "row cm-action");
    action.type = "button"; action.dataset.nav = ""; action.dataset.navId = "cm:action";
    if (c && c.text) {
      action.append(el("span", "cm-tag", "Now"), el("span", "row-label", c.text), el("span", "row-meta", "Done ✓"));
      action.onclick = () => { setMine(null); paintTile(); renderAgenda(); };
    } else {
      action.append(el("span", "cm-tag", "+"), el("span", "row-label", "Set commitment"), el("span", "row-meta", ""));
      action.onclick = () => window.bookosKeyboard && window.bookosKeyboard({
        title: "I'm committed to…", maxWords: 2, maxLength: 24,
        onDone: (text) => { setMine({ text, since: Date.now() }); paintTile(); renderAgenda(); },
      });
    }
    body.append(action);

    const t = new Date(), end = new Date(dayStart(t).getTime() + (DAYS + 1) * 864e5);
    const evs = events().filter((e) => e.end > t && e.start < end);
    let day = "";
    for (const e of evs) {
      const label = dayLabel(e.start < t ? t : e.start);
      if (label !== day) { day = label; body.append(el("p", "cm-day", label)); }
      const r = el("button", "row cm-event" + (e.start <= t ? " cm-current" : ""));
      r.type = "button"; r.dataset.nav = ""; r.dataset.navId = "cm:" + e.start.toISOString() + e.title;
      r.append(el("span", "row-label", e.title), el("span", "row-meta", `${hm(e.start)}–${hm(e.end)}`));
      body.append(r);
    }
    if (!evs.length) body.append(el("p", "cm-note", cal.configured ? "Nothing on your calendar for the next 3 days." : "Calendar not set up yet (make calendar-setup)."));
    if (cal.fetched) body.append(el("p", "cm-note", "Calendar updated " + hm(new Date(cal.fetched)) + (cal.error ? " · offline" : "")));
  }

  function closeAgenda() { if (!agenda) return false; agenda.remove(); agenda = null; return true; }

  // ---------- data ----------
  let sig = "";
  async function poll() {
    try { cal = await fetch(API, { cache: "no-store" }).then((r) => r.json()); } catch { /* not the Linux shell */ }
    paintTile();
    const s = JSON.stringify([cal.events, cal.fetched, cal.error]);
    if (s !== sig) { sig = s; renderAgenda(); }     // re-render only on change (keeps the Volume highlight)
  }

  if (typeof window.bookosOnBack === "function") window.bookosOnBack(closeAgenda);
  window.addEventListener("bookos:home", closeAgenda);
  window.addEventListener("bookos:home-shown", paintTile);
  poll();
  setInterval(poll, 60000);
  setInterval(paintTile, 30000);       // "since" / "→ 5:30" stay right as time passes
})();
