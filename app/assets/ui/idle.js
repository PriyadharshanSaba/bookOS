/* bookOS idle: dim the screen when nobody is using it; guard calls.
 *
 *   always     a base dark layer: the AMOLED panel has no brightness control,
 *              so this is the normal brightness (dark pixels draw less)
 *   menus      dim further after 3 s without input (clearly "dimmed")
 *   reader     never dims further: reading stays at the base level
 *   ringing    never dims (an incoming call undims)
 *   in a call  blank after 3 s (screen + touch + touch keys off), so a cheek
 *              can't press anything; there's no proximity sensor on this kernel
 *
 * Dim = a darker layer + touch off. Any button wakes, and that press does
 * nothing else. Levels: #dim.base / .dim / .blank in bookos.css.
 * Touch can't wake: the touchscreen is off.
 *
 * Policy lives here (the UI knows menus vs reader vs a call); hardware lives in
 * bookosd (root). The UI asks it via POST /api/screen -> bookos.py -> bookosd's
 * socket. One one-shot timer, only while awake; none while dimmed or blank.
 *
 * Keys arrive through bookos.py, which asks bookosInput(kind) first and drops
 * the key if it returns true. Pure policy in createIdle() (tested with node:
 * linux/tests/idle.test.js); the browser wiring is at the bottom.
 */
(() => {
  "use strict";

  const MENU_MS = 3000, CALL_MS = 3000;
  const LATE_MS = 1000;      // a timer this late means the UI was frozen (bookosd lock)

  // env: context() -> {locked, view: "reader"|"menu", call: "none"|"ringing"|"active"},
  //      apply(mode, inCall), now(), setTimeout(fn, ms), clearTimeout(h)
  function createIdle(env) {
    let mode = "awake";
    let call = false;          // last call flag sent to bookosd
    let timer = null, due = 0;
    let swallowUp = false;     // the Power press that woke us: drop its release too

    function delay() {
      const c = env.context();
      if (c.locked || c.call === "ringing") return null;
      if (c.call === "active") return CALL_MS;
      return c.view === "reader" ? null : MENU_MS;
    }
    function set(m) {
      const inCall = env.context().call !== "none";
      if (m === mode && inCall === call) return;
      mode = m; call = inCall;
      env.apply(mode, call);
    }
    function disarm() { if (timer) { env.clearTimeout(timer); timer = null; } }
    function arm() {
      disarm();
      const ms = delay();
      if (ms == null) return;
      due = env.now() + ms;
      timer = env.setTimeout(fire, ms);
    }
    function fire() {
      timer = null;
      if (env.now() - due > LATE_MS) { arm(); return; }   // thawed after a lock: start over
      set(env.context().call === "active" ? "blank" : "dim");
    }

    return {
      get mode() { return mode; },
      // A key, before it acts. true = it only woke the screen: drop it.
      input(kind) {
        if (swallowUp && kind === "power-up") { swallowUp = false; return true; }
        if (swallowUp && kind === "power-down") return true;     // key repeat while still held
        if (mode !== "awake") {
          set("awake"); arm();
          swallowUp = kind === "power-down";
          return true;
        }
        arm();
        return false;
      },
      touch() { if (mode === "awake") arm(); },
      // Call state or screen changed (phone module, view switch).
      changed() {
        const c = env.context();
        if (c.call === "ringing" || (c.call === "none" && mode === "blank")) set("awake");
        else set(mode);        // sends the call flag when only that changed
        if (mode === "awake") arm(); else disarm();
      },
    };
  }

  if (typeof module !== "undefined") {   // node tests
    module.exports = { createIdle, MENU_MS, CALL_MS };
    return;
  }

  // ---------- browser wiring ----------
  const visible = (el) => !!el && el.getClientRects().length > 0 && !el.closest("[hidden]");
  function context() {
    const layers = [...document.querySelectorAll("[data-layer]")].filter(visible);
    const top = layers[layers.length - 1];
    return {
      locked: !!document.getElementById("sleep"),
      view: top && top.dataset.layer === "reader" ? "reader" : "menu",
      call: window.bookosCallState ? window.bookosCallState() : "none",
    };
  }
  // One layer, always there: .base lets touches through (pointer-events: none);
  // .dim / .blank catch them (backup for the touchscreen being off).
  let shade = null;
  const eat = (e) => { if (shade && shade.className !== "base") { e.preventDefault(); e.stopPropagation(); } };
  function apply(mode, inCall) {
    if (!shade) {
      shade = document.createElement("div");
      shade.id = "dim";
      for (const ev of ["pointerdown", "pointerup", "click", "touchstart", "touchmove", "touchend"]) {
        shade.addEventListener(ev, eat, { passive: false });
      }
      document.body.appendChild(shade);
    }
    shade.className = mode === "awake" ? "base" : mode;
    post({ mode, call: inCall });
  }
  const post = (body) => fetch("/api/screen", { method: "POST", body: JSON.stringify(body) })
    .then((r) => (r.ok ? r.json() : { ok: false })).catch(() => ({ ok: false }));

  // Only where bookosd answers (the phone). Elsewhere (Android app, QEMU) keys
  // don't pass through bookosInput, so a dimmed screen could never wake.
  post({ mode: "awake", call: false }).then((res) => {
    if (!res.ok) return;
    const idle = createIdle({ context, apply, now: () => Date.now(), setTimeout: (f, ms) => setTimeout(f, ms), clearTimeout: (h) => clearTimeout(h) });
    apply("awake", false);               // the base level from the start
    window.bookosInput = (kind) => idle.input(kind);
    document.addEventListener("pointerdown", () => idle.touch(), true);
    window.addEventListener("bookos:phone-changed", () => setTimeout(() => idle.changed(), 0));   // after phone.js updated
    window.addEventListener("bookos:home-shown", () => idle.changed());
    idle.input("start");
  });
})();
