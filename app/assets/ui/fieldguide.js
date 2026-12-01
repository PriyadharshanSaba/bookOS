/* bookOS field guide module: "Animals of India", a collectible, offline guide.
 *
 * Separate and optional (remove its <script> and <link> lines from index.html
 * to turn it off). It plugs into the base page only through:
 *   #home-extras            slot for its home button
 *   window.bookosOnBack(fn) Back key: close detail, then the guide
 *   "bookos:home" event     Home key: close the guide
 *   "bookos:home-shown"     refresh the "seen" count
 * Data: fieldguide/animals.json, built on the Mac by scripts/fieldguide-data.py
 * (Wikipedia text CC BY-SA 4.0, Wikidata facts CC0). "Seen" marks live in
 * localStorage. No search box: the device has no on-screen keyboard, so the
 * guide is one list of rows with a "Show: ..." row that cycles the filter
 * (class, seen, not seen); it works with touch and with the Volume/Power keys
 * (nav.js: every screen is a [data-layer], every row [data-nav]).
 */
(() => {
  "use strict";

  const SEEN_KEY = "bookos:fieldguide:seen";
  const CLASSES = [
    ["Mammal", "Mammals", "🐾"], ["Bird", "Birds", "🪶"], ["Reptile", "Reptiles", "🦎"],
    ["Amphibian", "Amphibians", "🐸"], ["Fish", "Fish", "🐟"], ["Invertebrate", "Invertebrates", "🦋"],
  ];
  const ICON = Object.fromEntries(CLASSES.map(([c, , i]) => [c, i]));
  const IUCN = {
    LC: "Least concern", NT: "Near threatened", VU: "Vulnerable", EN: "Endangered",
    CR: "Critically endangered", EW: "Extinct in the wild", EX: "Extinct", DD: "Data deficient",
  };

  let data = null;            // {title, license, animals: [...]}
  const FILTERS = [["All", "All"], ...CLASSES.map(([c, label]) => [c, label]), ["seen", "Seen"], ["unseen", "Not seen"]];
  let filter = "All";         // "All" | class | "seen" | "unseen"
  let overlay = null;         // the guide (grid + detail), or null when closed
  const seen = new Set(load());

  function load() { try { return JSON.parse(localStorage.getItem(SEEN_KEY)) || []; } catch { return []; } }
  function save() { try { localStorage.setItem(SEEN_KEY, JSON.stringify([...seen])); } catch { /* full */ } }
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const num = (n) => "#" + String(n).padStart(3, "0");

  async function ensureData() {
    if (data) return data;
    const r = await fetch("fieldguide/animals.json", { cache: "no-store" });
    data = await r.json();
    return data;
  }

  // ---------- home row ----------
  function homeButton() {
    const slot = document.getElementById("home-extras");
    if (!slot) return null;
    let b = slot.querySelector(".fg-home");
    if (!b) {
      b = el("button", "row fg-home");
      b.type = "button"; b.dataset.nav = ""; b.dataset.navId = "home:fieldguide";
      b.innerHTML = '<span class="row-icon" aria-hidden="true">🐾</span>' +
        '<span class="row-label">Field guide</span><span class="row-meta fg-home-count"></span>' +
        '<svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>';
      b.onclick = open;
      slot.appendChild(b);
    }
    return b;
  }
  async function refreshHome() {
    const b = homeButton();
    if (!b) return;
    try {
      const d = await ensureData();
      b.querySelector(".fg-home-count").textContent = `${seen.size} / ${d.animals.length} seen`;
    } catch { b.hidden = true; }   // no data shipped: no button
  }

  // ---------- the guide ----------
  async function open() {
    const d = await ensureData();
    close();
    overlay = el("section", "fg");
    overlay.dataset.layer = "";
    const bar = el("header", "fg-bar");
    const back = el("button", "fg-back", "‹");
    back.type = "button"; back.dataset.navSkip = "";
    back.onclick = () => closeSheet() || closeDetail() || close();
    bar.append(back, el("h2", "fg-title", d.title), el("span", "fg-count"));
    const list = el("div", "fg-list rows");
    list.dataset.scroll = "";
    overlay.append(bar, list);
    document.body.appendChild(overlay);
    renderList();
  }

  function renderList() {
    if (!overlay) return;
    const shown = data.animals.filter((a) =>
      filter === "All" ? true : filter === "seen" ? seen.has(a.n) : filter === "unseen" ? !seen.has(a.n) : a.cls === filter);
    overlay.querySelector(".fg-count").textContent = `${seen.size} / ${data.animals.length}`;
    const list = overlay.querySelector(".fg-list");
    list.textContent = "";

    // "Show: All ›": select (tap or Power) cycles the filter.
    const f = el("button", "row fg-filter");
    f.type = "button"; f.dataset.nav = ""; f.dataset.navId = "fg:filter";
    const label = FILTERS.find(([v]) => v === filter)[1];
    f.append(el("span", "row-icon", "☰"), el("span", "row-label", "Show"), el("span", "row-meta", `${label} · ${shown.length}`));
    f.onclick = () => {
      const i = FILTERS.findIndex(([v]) => v === filter);
      filter = FILTERS[(i + 1) % FILTERS.length][0];
      renderList();
    };
    list.append(f);

    for (const a of shown) {
      const r = el("button", "row fg-row" + (seen.has(a.n) ? " seen" : ""));
      r.type = "button"; r.dataset.nav = ""; r.dataset.navId = "fg:" + a.n;
      r.append(el("span", "fg-num", num(a.n)), el("span", "row-icon", ICON[a.cls] || "•"),
        el("span", "row-label", a.name), el("span", "row-meta", seen.has(a.n) ? "✓" : ""));
      r.onclick = () => openDetail(a);
      list.append(r);
    }
    if (!shown.length) list.append(el("p", "fg-empty", filter === "seen" ? "Nothing marked as seen yet." : "Nothing here."));
  }

  // Detail: scrolling body + a footer that always shows the Seen button.
  // The full Wikipedia text opens in a "Read more" sheet.
  function openDetail(a) {
    closeDetail();
    const d = el("article", "fg-detail");
    d.dataset.layer = "";
    const body = el("div", "fg-d-body");
    body.dataset.scroll = "";
    const head = el("div", "fg-d-head");
    head.append(el("span", "fg-num", num(a.n)), el("span", "fg-d-icon", ICON[a.cls] || "•"));
    body.append(head, el("h1", "fg-d-name", a.name));
    if (a.sci) body.append(el("p", "fg-d-sci", a.sci));
    const tags = el("p", "fg-d-tags");
    tags.append(el("span", "fg-tag", a.cls));
    if (a.iucn) tags.append(el("span", "fg-tag iucn iucn-" + a.iucn, IUCN[a.iucn] || a.iucn));
    body.append(tags);

    // Pokédex-style quick stats: glyph, value, label.
    const stats = el("dl", "fg-stats");
    for (const [glyph, value, label] of [["⚖️", a.weight, "Weight"], ["🌿", a.habitat, "Habitat"], ["⏳", a.life, "Lifespan"]]) {
      const t = el("div", "fg-stat");
      t.append(el("span", "fg-stat-glyph", glyph), el("dd", "fg-stat-val", value || "—"), el("dt", "fg-stat-label", label));
      stats.append(t);
    }
    body.append(stats);

    if (a.desc) body.append(el("p", "fg-d-desc", a.desc));
    const paras = (a.text || "").split(/\n+/).filter(Boolean);
    if (paras.length) {
      body.append(el("p", "fg-d-teaser", paras[0]));
      const more = el("button", "fg-more", "Read more ›");
      more.type = "button"; more.dataset.nav = "";
      more.onclick = () => openSheet(a, paras);
      body.append(more);
    }

    const foot = el("div", "fg-d-foot");
    const toggle = el("button", "fg-seen");
    toggle.type = "button"; toggle.dataset.nav = ""; toggle.dataset.navId = "fg:seen";
    const paint = () => { const s = seen.has(a.n); toggle.textContent = s ? "✓ Seen" : "Mark as seen"; toggle.classList.toggle("on", s); };
    toggle.onclick = () => { seen.has(a.n) ? seen.delete(a.n) : seen.add(a.n); save(); paint(); };
    paint();
    foot.append(toggle);

    d.append(body, foot);
    overlay.appendChild(d);
    overlay.querySelector(".fg-title").textContent = a.name;
  }

  function openSheet(a, paras) {
    closeSheet();
    const scrim = el("div", "fg-scrim");
    scrim.dataset.layer = "";       // no menu items: Volume scrolls the text, Power closes
    const sheet = el("div", "fg-sheet");
    const top = el("div", "fg-sheet-top");
    const x = el("button", "fg-sheet-close", "✕");
    x.type = "button"; x.dataset.navSkip = ""; x.onclick = closeSheet;
    top.append(el("h3", "fg-sheet-title", a.name), x);
    const text = el("div", "fg-sheet-text");
    text.dataset.scroll = "";
    for (const p of paras) text.append(el("p", "fg-d-text", p));
    text.append(el("p", "fg-d-credit", `From Wikipedia: “${a.wiki}”, CC BY-SA 4.0. Facts: Wikidata. ` + (data.stats_note || "")));
    sheet.append(top, text);
    scrim.onclick = (e) => { if (e.target === scrim) closeSheet(); };
    scrim.append(sheet);
    overlay.appendChild(scrim);
  }

  function closeSheet() {
    const s = overlay && overlay.querySelector(".fg-scrim");
    if (!s) return false;
    s.remove();
    return true;
  }

  function closeDetail() {
    const d = overlay && overlay.querySelector(".fg-detail");
    if (!d) return false;
    d.remove();
    overlay.querySelector(".fg-title").textContent = data.title;
    renderList();               // the seen tick may have changed
    return true;
  }

  function close() {
    if (!overlay) return false;
    overlay.remove(); overlay = null;
    refreshHome();
    return true;
  }

  // ---------- wiring into the base page ----------
  if (typeof window.bookosOnBack === "function") window.bookosOnBack(() => closeSheet() || closeDetail() || close());
  window.addEventListener("bookos:home", close);
  window.addEventListener("bookos:home-shown", refreshHome);
  refreshHome();
})();
