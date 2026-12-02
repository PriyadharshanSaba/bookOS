/* bookOS: home, library and a paginated EPUB reader.
 *
 * EPUB in one paragraph: a zip holding META-INF/container.xml, which points to
 * an OPF package file. The OPF lists metadata (title, author), a manifest
 * (every file + media type) and a spine (reading order). The table of
 * contents is a toc.ncx (EPUB 2) or a nav document (EPUB 3).
 *
 * The native shell serves files out of the zip at /book/{id}/{path}, on the
 * same origin as this page, so a chapter loads in an iframe and we can reach
 * into it to style and paginate it.
 *
 * Pagination: the chapter's <body> gets a fixed height and CSS columns exactly
 * one screen wide. Overflowing text flows into more columns to the right, and
 * "turning a page" shifts the body left by one screen width.
 */
(() => {
  "use strict";

  const $ = (sel) => document.querySelector(sel);
  const ORIGIN = location.origin;
  const SIZES = [15, 17, 19, 21, 24, 27, 31];  // px, the Aa steps
  const MARGINS = { narrow: 0.04, normal: 0.07, wide: 0.11 };

  // ---------- persistence (localStorage on the https://bookos.local origin) ----------
  const store = {
    get(k, d) { try { const v = localStorage.getItem("bookos:" + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem("bookos:" + k, JSON.stringify(v)); } catch { /* full or blocked */ } },
  };
  const prefs = Object.assign({ size: 2, font: "serif", margin: "normal", theme: "paper" }, store.get("prefs", {}));
  const savePrefs = () => store.set("prefs", prefs);

  // ---------- native hooks ----------
  window.bookosInsets = (t, r, b, l) => {
    const s = document.documentElement.style;
    s.setProperty("--safe-t", t + "px"); s.setProperty("--safe-r", r + "px");
    s.setProperty("--safe-b", b + "px"); s.setProperty("--safe-l", l + "px");
    if (state.view === "reader") relayoutSoon();
  };
  window.bookosResume = () => {
    if (state.view === "home") renderHome();
    else if (state.view === "library") renderLibrary();
  };
  window.bookosBack = () => {
    if (asleep()) return true;
    if ($("#diag")) { $("#diag").remove(); return true; }
    // Newest hook first (a stack): a module that opens on top of another closes first.
    for (const fn of [...backHooks].reverse()) { try { if (fn()) return true; } catch { /* module error: ignore */ } }
    if (!$("#sheet-aa").hidden || !$("#sheet-toc").hidden) { closeSheets(); return true; }
    if (!$("#toolbar").hidden) { $("#toolbar").hidden = true; return true; }
    if (state.view === "reader") { show("library"); return true; }
    if (state.view === "library") { show("home"); return true; }
    return false;
  };
  // Power key: screen "off". cage 0.3.0 has no output power management (DPMS),
  // so this is a black layer: on AMOLED, black pixels emit no light. It eats
  // every touch (no page turns in a pocket); only Power again wakes it.
  const asleep = () => !!$("#sleep");
  window.bookosPower = () => {
    if (asleep()) { $("#sleep").remove(); tickClock(); return; }
    const s = document.createElement("div");
    s.id = "sleep"; s.className = "sleep";
    for (const ev of ["pointerdown", "pointerup", "click", "touchstart", "touchmove", "touchend"]) {
      s.addEventListener(ev, (e) => { e.preventDefault(); e.stopPropagation(); }, { passive: false });
    }
    document.body.appendChild(s);
  };
  // Hooks for feature modules: take part in Back (return true = handled), and
  // events "bookos:home" (Home pressed: close yourself) / "bookos:home-shown".
  const backHooks = [];
  window.bookosOnBack = (fn) => backHooks.push(fn);
  // Hardware Home / Menu keys (the Linux shell maps them; Android has its own HOME).
  window.bookosHome = () => {
    if (asleep()) return;
    window.dispatchEvent(new Event("bookos:home"));
    if ($("#diag")) $("#diag").remove();
    closeSheets(); $("#toolbar").hidden = true;
    show("home");
  };
  // For nav.js: in the reader, Volume turns pages and Power opens the toolbar.
  window.bookosPage = (dir) => (dir > 0 ? next() : prev());
  window.bookosToggleToolbar = () => toggleToolbar();
  window.bookosMenu = () => { if (!asleep() && state.view === "reader") toggleToolbar(); };
  // For recap.js (Recap, Who's who): where the reader is. Chapters by their path
  // inside the EPUB; readTo = how far into this chapter has been on screen.
  window.bookosReaderPos = () => {
    const b = state.book;
    if (state.view !== "reader" || !b) return null;
    return {
      book: b.id, href: pathOf(b.spine[state.spine], b.id),
      spine: b.spine.map((u) => pathOf(u, b.id)),
      readTo: Math.min(1, (state.page + 1) / state.pages),
    };
  };

  // ---------- state ----------
  const state = {
    view: "home",
    books: [],                  // [{id, file, meta}]
    book: null,                 // open book: {id, meta, spine, toc, sizes, total, cum}
    spine: 0, page: 0, pages: 1,
    loadToken: 0,
  };

  // ---------- helpers ----------
  async function fetchText(url) {
    const r = await fetch(url);
    if (!r.ok) throw new Error(r.status + " " + url);
    return r.text();
  }
  const parseXML = (s) => new DOMParser().parseFromString(s, "application/xml");
  const byLocal = (root, name) => Array.from(root.getElementsByTagNameNS("*", name));
  const firstText = (root, name) => { const e = byLocal(root, name)[0]; return e ? e.textContent.trim() : ""; };
  const stripHash = (u) => u.split("#")[0];
  const pathOf = (url, id) => decodeURIComponent(new URL(url).pathname.replace(`/book/${id}/`, ""));
  const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  let toastTimer;
  function toast(msg) {
    const t = $("#toast"); t.textContent = msg; t.hidden = false;
    clearTimeout(toastTimer); toastTimer = setTimeout(() => (t.hidden = true), 1800);
  }
  const loading = (on) => ($("#loading").hidden = !on);

  // ---------- EPUB metadata ----------
  const metaCache = new Map();
  async function loadMeta(book) {
    if (metaCache.has(book.id)) return metaCache.get(book.id);
    const base = `${ORIGIN}/book/${book.id}/`;
    const container = parseXML(await fetchText(base + "META-INF/container.xml"));
    const rootfile = byLocal(container, "rootfile")[0];
    if (!rootfile) throw new Error("no rootfile in " + book.file);
    const opfUrl = new URL(rootfile.getAttribute("full-path"), base).href;
    const opf = parseXML(await fetchText(opfUrl));

    const manifest = new Map();
    for (const it of byLocal(opf, "item")) {
      manifest.set(it.getAttribute("id"), {
        url: new URL(it.getAttribute("href"), opfUrl).href,
        type: it.getAttribute("media-type") || "",
        props: it.getAttribute("properties") || "",
      });
    }
    const spine = byLocal(opf, "itemref")
      .map((r) => manifest.get(r.getAttribute("idref")))
      .filter((it) => it && /html|xml/.test(it.type))
      .map((it) => it.url);

    // cover: EPUB 3 "cover-image" property, else EPUB 2 <meta name="cover">
    let cover = "";
    for (const it of manifest.values()) if (/\bcover-image\b/.test(it.props)) cover = it.url;
    if (!cover) {
      const m = byLocal(opf, "meta").find((e) => e.getAttribute("name") === "cover");
      const it = m && manifest.get(m.getAttribute("content"));
      if (it && it.type.startsWith("image/")) cover = it.url;
    }
    if (!cover) for (const [id, it] of manifest) if (it.type.startsWith("image/") && /cover/i.test(id + it.url)) { cover = it.url; break; }

    const navItem = [...manifest.values()].find((it) => /\bnav\b/.test(it.props));
    const spineEl = byLocal(opf, "spine")[0];
    const ncxItem = manifest.get(spineEl && spineEl.getAttribute("toc"))
      || [...manifest.values()].find((it) => it.type === "application/x-dtbncx+xml");

    const meta = {
      title: firstText(opf, "title") || book.file.replace(/\.epub$/i, ""),
      author: byLocal(opf, "creator").map((e) => e.textContent.trim()).filter(Boolean).join(", "),
      cover, spine, navUrl: navItem && navItem.url, ncxUrl: ncxItem && ncxItem.url,
    };
    metaCache.set(book.id, meta);
    return meta;
  }

  async function loadToc(meta) {
    const out = [];
    try {
      if (meta.navUrl) {
        const doc = parseXML(await fetchText(meta.navUrl));
        const nav = byLocal(doc, "nav").find((n) => /toc/.test(n.getAttribute("epub:type") || n.getAttributeNS("http://www.idpf.org/2007/ops", "type") || "")) || byLocal(doc, "nav")[0];
        const walk = (ol, depth) => {
          for (const li of Array.from(ol.children).filter((c) => c.localName === "li")) {
            const a = Array.from(li.children).find((c) => c.localName === "a" || c.localName === "span");
            if (a && a.getAttribute("href")) out.push({ label: a.textContent.trim().replace(/\s+/g, " "), url: new URL(a.getAttribute("href"), meta.navUrl).href, depth });
            const sub = Array.from(li.children).find((c) => c.localName === "ol");
            if (sub) walk(sub, depth + 1);
          }
        };
        const ol = nav && byLocal(nav, "ol")[0];
        if (ol) walk(ol, 0);
      }
      if (!out.length && meta.ncxUrl) {
        const doc = parseXML(await fetchText(meta.ncxUrl));
        const walk = (parent, depth) => {
          for (const np of Array.from(parent.children).filter((c) => c.localName === "navPoint")) {
            const label = firstText(np, "text"), content = byLocal(np, "content")[0];
            if (content) out.push({ label: label.replace(/\s+/g, " "), url: new URL(content.getAttribute("src"), meta.ncxUrl).href, depth });
            walk(np, depth + 1);
          }
        };
        const map = byLocal(doc, "navMap")[0];
        if (map) walk(map, 0);
      }
    } catch (e) { console.warn("toc", e); }
    return out;
  }

  // ---------- views ----------
  function show(view) {
    state.view = view;
    store.set("view", { view, book: view === "reader" && state.book ? state.book.id : null });
    for (const v of ["home", "library", "reader"]) $("#" + v).hidden = v !== view;
    $("#toolbar").hidden = true; closeSheets();
    if (view === "home") renderHome();
    if (view === "library") renderLibrary();
  }

  async function refreshBooks() {
    const list = await (await fetch(`${ORIGIN}/api/books`, { cache: "no-store" })).json();
    const books = [];
    for (const b of list) {
      try { books.push(Object.assign(b, { meta: await loadMeta(b) })); }
      catch (e) { console.warn("skip", b.file, e); }
    }
    state.books = books;
    return books;
  }

  const progressOf = (id) => store.get("progress:" + id, null);

  function coverHTML(book) {
    const m = book.meta;
    return m.cover
      ? `<img src="${esc(m.cover)}" alt="" loading="lazy" decoding="async">`
      : `<span class="cover-fallback"><b>${esc(m.title)}</b><i>${esc(m.author)}</i></span>`;
  }

  // The greeting is a slot: a feature module (greeting.js) may provide it via
  // window.bookosGreeting(date); otherwise the plain "Good ..." below.
  function greeting() {
    if (typeof window.bookosGreeting === "function") {
      try { return window.bookosGreeting(new Date()); } catch { /* fall back */ }
    }
    const h = new Date().getHours();
    return h < 5 ? "Good night" : h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : h < 22 ? "Good evening" : "Good night";
  }

  async function renderHome() {
    $("#greeting-title").textContent = greeting();
    $("#greeting-day").textContent = new Date().toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" });
    let books = state.books;
    try { books = await refreshBooks(); } catch (e) { console.warn(e); }
    $("#book-count").textContent = books.length === 1 ? "1 book" : books.length + " books";
    window.dispatchEvent(new Event("bookos:home-shown"));

    const last = store.get("last", null);
    const book = books.find((b) => b.id === last) || null;
    $("#continue-card").hidden = !book;
    if (book) {
      $("#continue-title").textContent = book.meta.title;
      $("#continue-card").onclick = () => openBook(book);
    }
  }

  async function renderLibrary() {
    loading(true);
    let books = state.books;
    try { books = await refreshBooks(); } catch (e) { toast("Couldn't read the library"); }
    loading(false);
    $("#library-count").textContent = books.length === 1 ? "1 book" : books.length + " books";
    $("#empty").hidden = books.length > 0;
    const grid = $("#grid");
    grid.innerHTML = "";
    for (const b of books) {
      const p = progressOf(b.id);
      const pct = p ? Math.round(p.pct) : 0;
      const row = document.createElement("button");
      row.type = "button"; row.className = "row book";
      row.dataset.nav = ""; row.dataset.navId = "book:" + b.id;
      row.innerHTML = `<span class="row-icon"><svg viewBox="0 0 48 48" aria-hidden="true"><path d="M24 12c-4.5-3.2-10-4-16-3.4v27c6-.6 11.5.2 16 3.4 4.5-3.2 10-4 16-3.4v-27c-6-.6-11.5.2-16 3.4z" fill="none" stroke="currentColor" stroke-width="3" stroke-linejoin="round"/><path d="M24 12v27" stroke="currentColor" stroke-width="3"/></svg></span>
        <span class="row-label">${esc(b.meta.title)}</span>
        <span class="row-meta">${p ? pct + "%" : "New"}</span><svg class="chev" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
      row.onclick = () => openBook(b);
      grid.appendChild(row);
    }
  }

  // ---------- reader ----------
  async function openBook(b) {
    loading(true);
    try {
      const meta = b.meta || (await loadMeta(b));
      const [entries, toc] = await Promise.all([
        fetch(`${ORIGIN}/api/entries/${b.id}`).then((r) => r.json()),
        loadToc(meta),
      ]);
      const sizeOf = new Map(entries.map((e) => [e.name, e.size]));
      const sizes = meta.spine.map((u) => Math.max(1, sizeOf.get(pathOf(u, b.id)) || 1));
      const cum = []; let total = 0;
      for (const s of sizes) { cum.push(total); total += s; }
      state.book = { id: b.id, meta, spine: meta.spine, toc, sizes, cum, total };
      store.set("last", b.id);

      $("#reader-title").textContent = meta.title;
      $("#tb-title").textContent = meta.title;
      show("reader");
      buildToc();
      const p = progressOf(b.id);
      await loadChapter(p ? Math.min(p.spine, meta.spine.length - 1) : 0, p ? { frac: p.frac } : { page: 0 });
    } catch (e) {
      console.error(e); toast("Couldn't open this book");
      show("library");
    } finally { loading(false); }
  }

  function pageGeometry() {
    const page = $("#page");
    const W = Math.floor(page.clientWidth), H = Math.floor(page.clientHeight);
    let m = Math.max(14, Math.round(W * MARGINS[prefs.margin]));
    const spread = W >= 760 && W / H > 1.15;   // landscape tablet: two columns per screen
    const k = spread ? 2 : 1;
    // Keep lines readable (~60-75 characters): on wide single-column screens,
    // grow the margins instead of the line length.
    const maxCol = SIZES[prefs.size] * 32;
    if (k === 1 && W - 2 * m > maxCol) m = Math.floor((W - maxCol) / 2);
    const gap = 2 * m;
    const colW = Math.floor(W / k - gap);
    return { W, H, m, gap, colW };
  }

  function themeColors() {
    const cs = getComputedStyle(document.documentElement);
    return { ink: cs.getPropertyValue("--ink").trim(), ink2: cs.getPropertyValue("--ink-2").trim() };
  }

  // Style + paginate the chapter document inside the iframe.
  function styleChapter(doc) {
    const g = pageGeometry();
    const c = themeColors();
    const fam = prefs.font === "sans"
      ? 'system-ui, Roboto, "Noto Sans", sans-serif'
      : '"Noto Serif", Georgia, serif';
    let st = doc.getElementById("bookos-style");
    if (!st) {
      st = doc.createElementNS("http://www.w3.org/1999/xhtml", "style");
      st.id = "bookos-style";
      (doc.head || doc.documentElement).appendChild(st);
    }
    st.textContent = `
      html { margin:0 !important; padding:0 !important; height:${g.H}px !important; overflow:hidden !important;
             background:transparent !important; -webkit-text-size-adjust:100%; }
      body { margin:0 ${g.m}px !important; padding:0 !important; box-sizing:border-box !important;
             width:${g.W - 2 * g.m}px !important; height:${g.H}px !important;
             column-width:${g.colW}px !important; column-gap:${g.gap}px !important; column-fill:auto !important;
             overflow:visible !important; background:transparent !important;
             font-family:${fam} !important; font-size:${SIZES[prefs.size]}px !important; line-height:1.55 !important;
             color:${c.ink} !important; text-align:justify; -webkit-hyphens:auto; hyphens:auto;
             widows:2; orphans:2; word-wrap:break-word; transform:translateX(0); }
      body * { max-width:100% !important; box-sizing:border-box; }
      p, div, span, li, blockquote, dd, dt, td, th, em, i, b, strong, small, sup, sub, cite, q {
             font-family:inherit !important; color:inherit !important; }
      p { line-height:inherit !important; }
      h1, h2, h3, h4, h5, h6 { font-family:inherit !important; color:inherit !important; text-align:center;
             -webkit-hyphens:manual; hyphens:manual; line-height:1.25 !important; break-after:avoid; }
      a { color:inherit !important; text-decoration:none !important; }
      img, svg, image, video { max-width:100% !important; max-height:${g.H - 8}px !important; height:auto;
             object-fit:contain; break-inside:avoid; }
      table, pre { break-inside:avoid; }
      hr { border:0; border-top:1px solid ${c.ink2}; opacity:.4; }
    `;
    return g;
  }

  function measure(doc, g) {
    const sw = doc.body.scrollWidth;
    return Math.max(1, Math.ceil((sw + g.gap) / g.W - 0.02));
  }

  function setPage(n) {
    const doc = $("#frame").contentDocument;
    if (!doc || !doc.body) return;
    const g = pageGeometry();
    state.page = Math.max(0, Math.min(n, state.pages - 1));
    doc.body.style.transform = `translateX(${-state.page * g.W}px)`;
    updateFooter();
    saveProgress();
  }

  function waitForLayout(doc) {
    const imgs = Array.from(doc.images || []).map((im) => (im.complete ? null : new Promise((r) => { im.onload = im.onerror = r; })));
    const fonts = doc.fonts && doc.fonts.ready ? doc.fonts.ready : Promise.resolve();
    return Promise.race([
      Promise.all([fonts, ...imgs.filter(Boolean)]),
      new Promise((r) => setTimeout(r, 1500)),
    ]).then(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r))));
  }

  // where: {page} | {frac} | {end:true} | {hash}
  function loadChapter(i, where) {
    const b = state.book;
    const token = ++state.loadToken;
    state.spine = i;
    const frame = $("#frame");
    return new Promise((resolve) => {
      frame.onload = async () => {
        if (token !== state.loadToken) return resolve();
        const doc = frame.contentDocument;
        if (!doc || !doc.body) { toast("Couldn't render this chapter"); return resolve(); }
        const g = styleChapter(doc);
        await waitForLayout(doc);
        if (token !== state.loadToken) return resolve();
        state.pages = measure(doc, g);
        let p = 0;
        if (where.end) p = state.pages - 1;
        else if (where.frac != null) p = Math.round(where.frac * state.pages);
        else if (where.page != null) p = where.page;
        else if (where.hash) {
          const el = doc.getElementById(where.hash) || doc.getElementsByName(where.hash)[0];
          if (el) p = Math.floor((el.getBoundingClientRect().left + g.m) / g.W);
        }
        setPage(p);
        resolve();
      };
      frame.src = b.spine[i];
    });
  }

  async function relayout() {
    const doc = $("#frame").contentDocument;
    if (state.view !== "reader" || !doc || !doc.body) return;
    const frac = state.pages > 1 ? state.page / state.pages : 0;
    const g = styleChapter(doc);
    await waitForLayout(doc);
    state.pages = measure(doc, g);
    setPage(Math.round(frac * state.pages));
  }
  let relayoutTimer;
  const relayoutSoon = () => { clearTimeout(relayoutTimer); relayoutTimer = setTimeout(relayout, 120); };

  async function next() {
    if (state.page < state.pages - 1) return setPage(state.page + 1);
    if (state.spine < state.book.spine.length - 1) return loadChapter(state.spine + 1, { page: 0 });
    toast("End of book");
  }
  async function prev() {
    if (state.page > 0) return setPage(state.page - 1);
    if (state.spine > 0) return loadChapter(state.spine - 1, { end: true });
    toast("Beginning of book");
  }

  function bookPct() {
    const b = state.book;
    if (!b) return 0;
    const within = state.pages > 1 ? state.page / (state.pages - 1) : 1;
    const atEnd = state.spine === b.spine.length - 1 && state.page === state.pages - 1;
    return atEnd ? 100 : Math.min(99.9, ((b.cum[state.spine] + b.sizes[state.spine] * within) / b.total) * 100);
  }

  function currentTocLabel() {
    const b = state.book; if (!b) return "";
    let label = "";
    for (const t of b.toc) {
      const idx = b.spine.indexOf(stripHash(t.url));
      if (idx !== -1 && idx <= state.spine) label = t.label;
    }
    return label;
  }

  function updateFooter() {
    const left = state.pages - 1 - state.page;
    $("#foot-left").textContent = left === 0 ? "Last page in chapter" : left === 1 ? "1 page left in chapter" : `${left} pages left in chapter`;
    const pct = bookPct();
    $("#foot-right").textContent = Math.floor(pct) + "%";
    if (!$("#toolbar").hidden) syncSeek();
  }

  function saveProgress() {
    const b = state.book; if (!b) return;
    store.set("progress:" + b.id, {
      spine: state.spine, frac: state.pages > 1 ? state.page / state.pages : 0, pct: bookPct(), at: Date.now(),
    });
  }

  // ---------- toolbar, seek, sheets ----------
  function syncSeek() {
    const pct = bookPct();
    $("#seek").value = Math.round(pct * 10);
    $("#seek-pct").textContent = Math.floor(pct) + "%";
    $("#seek-chapter").textContent = currentTocLabel();
  }
  function toggleToolbar() {
    const tb = $("#toolbar");
    tb.hidden = !tb.hidden;
    closeSheets();
    if (!tb.hidden) syncSeek();
  }
  function closeSheets() { $("#sheet-aa").hidden = true; $("#sheet-toc").hidden = true; }

  function seekTo(pct) {
    const b = state.book;
    const target = (pct / 100) * b.total;
    let i = 0;
    while (i < b.spine.length - 1 && b.cum[i + 1] <= target) i++;
    const frac = Math.min(0.999, Math.max(0, (target - b.cum[i]) / b.sizes[i]));
    return loadChapter(i, { frac });
  }

  function buildToc() {
    const ol = $("#toc"); ol.innerHTML = "";
    const b = state.book;
    if (!b.toc.length) { ol.innerHTML = `<li><button type="button" disabled>No table of contents</button></li>`; return; }
    b.toc.forEach((t) => {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.style.paddingLeft = t.depth * 16 + "px";
      btn.textContent = t.label;
      btn.onclick = async () => {
        const idx = b.spine.indexOf(stripHash(t.url));
        if (idx === -1) return toast("Not in the reading order");
        $("#toolbar").hidden = true; closeSheets();
        const hash = t.url.includes("#") ? decodeURIComponent(t.url.split("#")[1]) : "";
        await loadChapter(idx, hash ? { hash } : { page: 0 });
      };
      li.appendChild(btn); ol.appendChild(li);
    });
  }
  function markCurrentToc() {
    const label = currentTocLabel();
    let cur = null;
    for (const btn of $("#toc").querySelectorAll("button")) {
      const on = btn.textContent === label;
      btn.classList.toggle("current", on);
      if (on) cur = btn;
    }
    if (cur) cur.scrollIntoView({ block: "center" });
  }

  function renderPrefs() {
    document.documentElement.dataset.theme = prefs.theme;
    const dots = $("#size-dots"); dots.innerHTML = "";
    SIZES.forEach((_, i) => { const d = document.createElement("i"); if (i <= prefs.size) d.className = "on"; dots.appendChild(d); });
    for (const seg of document.querySelectorAll(".seg")) {
      for (const btn of seg.querySelectorAll("button")) btn.classList.toggle("on", prefs[seg.dataset.pref] === btn.dataset.val);
    }
  }
  function setPref(k, v) {
    prefs[k] = v; savePrefs(); renderPrefs();
    if (state.view === "reader") relayout();
  }

  // ---------- input ----------
  function wireReaderInput() {
    const zone = $("#tapzone");
    // Swipes come from pointer events; taps from `click`, which fires last.
    // (Acting on pointerup let the follow-up click land on the toolbar that
    // had just opened under the finger, closing it again.)
    // Touch arrives as TouchEvents in WebKitGTK (pointer events there are mouse
    // only; a finger drag never produced pointerup), so swipes are read from
    // touch events, and from pointer events only for a mouse or pen.
    let sx = 0, sy = 0, st = 0, moved = false, lastSwipe = 0;
    const begin = (x, y) => { sx = x; sy = y; st = Date.now(); moved = false; };
    const track = (x, y) => { if (Math.abs(x - sx) > 10 || Math.abs(y - sy) > 10) moved = true; };
    const end = (x, y) => {
      const dx = x - sx, dy = y - sy;
      if (moved && Math.abs(dx) > 40 && Math.abs(dx) > Math.abs(dy) && Date.now() - st < 800) {
        lastSwipe = Date.now();
        dx < 0 ? next() : prev();                    // swipe
      }
    };
    zone.addEventListener("touchstart", (e) => {
      inputLog("touchstart", e.touches[0]);
      if (e.touches.length === 1) begin(e.touches[0].clientX, e.touches[0].clientY);
    }, { passive: true });
    zone.addEventListener("touchmove", (e) => {
      inputLog("touchmove", e.touches[0]);
      track(e.touches[0].clientX, e.touches[0].clientY);
      if (e.cancelable) e.preventDefault();          // ours, not a scroll/pan
    }, { passive: false });
    zone.addEventListener("touchend", (e) => {
      const t = e.changedTouches[0];
      inputLog("touchend", t);
      end(t.clientX, t.clientY);
    });
    zone.addEventListener("touchcancel", (e) => inputLog("touchcancel", e.changedTouches[0]));
    const isMouse = (e) => e.pointerType !== "touch";
    zone.addEventListener("pointerdown", (e) => { inputLog("pointerdown/" + e.pointerType, e); if (isMouse(e)) begin(e.clientX, e.clientY); });
    zone.addEventListener("pointermove", (e) => { if (isMouse(e) && e.buttons) track(e.clientX, e.clientY); });
    zone.addEventListener("pointerup", (e) => { inputLog("pointerup/" + e.pointerType, e); if (isMouse(e)) end(e.clientX, e.clientY); });
    zone.addEventListener("pointercancel", (e) => inputLog("pointercancel/" + e.pointerType, e));
    zone.addEventListener("click", (e) => {
      inputLog("click", e);
      if (moved || Date.now() - lastSwipe < 400) return;   // the tail of a swipe, not a tap
      const r = zone.getBoundingClientRect();
      const x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;
      if (y < 0.12) return toggleToolbar();          // top band: menu (like a Kindle)
      if (x < 0.3) return prev();                    // left third: back
      return next();                                 // the rest: forward
    });

    $("#tb-scrim").onclick = () => { $("#toolbar").hidden = true; closeSheets(); };
    $("#tb-library").onclick = () => show("library");
    $("#tb-aa").onclick = () => { $("#sheet-toc").hidden = true; $("#sheet-aa").hidden = !$("#sheet-aa").hidden; };
    $("#tb-contents").onclick = () => { $("#sheet-aa").hidden = true; const s = $("#sheet-toc"); s.hidden = !s.hidden; if (!s.hidden) markCurrentToc(); };
    const seek = $("#seek");
    seek.oninput = () => { $("#seek-pct").textContent = Math.floor(seek.value / 10) + "%"; };
    seek.onchange = () => seekTo(seek.value / 10).then(syncSeek);

    $("#size-down").onclick = () => prefs.size > 0 && setPref("size", prefs.size - 1);
    $("#size-up").onclick = () => prefs.size < SIZES.length - 1 && setPref("size", prefs.size + 1);
    for (const seg of document.querySelectorAll(".seg")) {
      seg.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) setPref(seg.dataset.pref, b.dataset.val); });
    }

    document.addEventListener("keydown", (e) => {
      if (state.view !== "reader") return;
      if (["ArrowRight", "PageDown", " "].includes(e.key)) { e.preventDefault(); next(); }
      else if (["ArrowLeft", "PageUp"].includes(e.key)) { e.preventDefault(); prev(); }
      else if (e.key === "Escape") window.bookosBack();
    });
    window.addEventListener("resize", () => { if (state.view === "reader") relayoutSoon(); });
  }

  // ---------- status bar ----------
  function tickClock() {
    const t = new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    for (const el of document.querySelectorAll("[data-clock]")) el.textContent = t;
    // The date line and greeting share the tick: right after midnight / at 12:00 etc.
    if (state.view === "home") {
      $("#greeting-day").textContent = new Date().toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" });
      $("#greeting-title").textContent = greeting();
    }
  }
  // Battery: shown while plugged in (% + bolt) and when low (outline symbol + %;
  // appears below 15 %, disappears again only above 17 %: no flicker at the
  // edge). The % is the fuel gauge's own estimate (Linux: RT5033 via
  // GET /api/battery; Android/Chrome: navigator.getBattery).
  const BATT_SVG = '<svg class="batt-icon" viewBox="0 0 24 12" aria-hidden="true">' +
    '<rect x=".75" y=".75" width="19.5" height="10.5" rx="2" fill="none" stroke="currentColor" stroke-width="1.5"/>' +
    '<rect x="21" y="3.5" width="2.25" height="5" rx="1" fill="currentColor"/>' +
    '<rect x="2.5" y="2.5" width="3" height="7" rx=".8" fill="currentColor"/></svg>';
  let battLow = false;
  function paintBattery(pct, plugged) {
    if (typeof pct !== "number") return;
    battLow = battLow ? pct <= 17 : pct < 15;
    const html = plugged ? `<span>${pct}% ⚡</span>`
      : battLow ? `${BATT_SVG}<span>${pct}%</span>` : "";
    for (const el of document.querySelectorAll("[data-battery]")) el.innerHTML = html;
  }
  async function battery() {
    try {
      if (navigator.getBattery) {
        const b = await navigator.getBattery();
        const p = () => paintBattery(Math.round(b.level * 100), b.charging);   // charging = plugged here
        p(); b.onlevelchange = b.onchargingchange = p;
        return;
      }
    } catch { /* fall through to the Linux shell's endpoint */ }
    const poll = async () => {
      try {
        const r = await fetch(`${ORIGIN}/api/battery`, { cache: "no-store" });
        if (r.ok) { const j = await r.json(); paintBattery(j.pct, j.plugged ?? j.charging); }
      } catch { /* no battery info: show nothing */ }
    };
    // Plug / unplug arrives at once (bookos.py pushes kernel uevents); the
    // 60 s poll only moves the % along.
    window.bookosBattery = poll;
    poll(); setInterval(poll, 60000);
  }

  // Last input events in the reader (type, position), shown on the diagnostics page.
  const inputEvents = [];
  function inputLog(type, p) {
    const xy = p ? ` ${Math.round(p.clientX)},${Math.round(p.clientY)}` : "";
    inputEvents.push(`${new Date().toTimeString().slice(0, 8)} ${type}${xy}`);
    if (inputEvents.length > 40) inputEvents.shift();
  }

  // ---------- diagnostics: long-press the date/greeting on home (0.8 s) ----------
  // The Linux shell serves /api/diag (USB controller + cable detection, network,
  // NetworkManager, boot log). The Android shell has no such endpoint: nothing opens.
  async function openDiag() {
    let text;
    try {
      const r = await fetch(`${ORIGIN}/api/diag`, { cache: "no-store" });
      if (!r.ok) return;
      text = await r.text();
    } catch { return; }
    let box = $("#diag");
    if (!box) {
      box = document.createElement("div");
      box.id = "diag"; box.className = "diag"; box.dataset.layer = "";
      box.innerHTML = '<div class="diag-bar"><span>Diagnostics</span>' +
        '<button type="button" data-diag="refresh" data-nav-skip>Refresh</button>' +
        '<button type="button" data-diag="close" data-nav-skip>Close</button></div><pre data-scroll></pre>';
      box.addEventListener("click", (e) => {
        const b = e.target.closest("[data-diag]");
        if (!b) return;
        if (b.dataset.diag === "close") box.remove(); else openDiag();
      });
      document.body.appendChild(box);
    }
    box.querySelector("pre").textContent = text +
      "\n== reader input events (last 40; newest last)\n" + (inputEvents.join("\n") || "(none yet: open a book and tap/swipe)");
  }
  for (const bar of document.querySelectorAll(".greeting")) {
    let timer = 0;
    const cancel = () => { clearTimeout(timer); timer = 0; };
    bar.addEventListener("pointerdown", () => { cancel(); timer = setTimeout(() => { timer = 0; openDiag(); }, 800); });
    for (const ev of ["pointerup", "pointerleave", "pointercancel"]) bar.addEventListener(ev, cancel);
  }

  // ---------- boot ----------
  document.querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => show(b.dataset.go)));
  $("#open-library").onclick = () => show("library");
  wireReaderInput();
  renderPrefs();
  tickClock(); setInterval(tickClock, 15000);
  battery();
  (async () => {
    const saved = new URLSearchParams(location.search).has("restore") ? store.get("view", null) : null;
    if (saved && saved.view === "reader" && saved.book) {
      const books = await refreshBooks().catch(() => []);
      const b = books.find((x) => x.id === saved.book);
      if (b) return openBook(b);
    }
    show(saved && saved.view === "library" ? "library" : "home");
  })();
})();
