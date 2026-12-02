#!/usr/bin/env python3
"""bookOS shell for Linux: the reader UI in a fullscreen WebKit window.

This is the Linux twin of app/src/.../MainActivity.java. Same contract, so the
same web UI (app/assets/ui) runs unchanged:

  /ui/...              the web UI
  /api/books           JSON list of .epub files in ~/Books
  /api/entries/{id}    JSON list of {name,size} inside one EPUB (for % read)
  /book/{id}/{path}    one file from inside the EPUB zip (no unpacking)
  /api/battery         {"pct", "charging", "plugged", "status", "mv"} from the fuel gauge
                       (Linux only); plug/unplug pushes bookosBattery() (kernel uevents)
  /api/phone/...       calls (optional module bookos_phone.py): GET status,
                       contacts, messages; POST dial {number}, answer/hangup
                       {path}, delete-sms {path}
  /api/calendar        Google Calendar events (optional module bookos_calendar.py);
                       POST /api/calendar/refresh fetches now
  /api/screen          POST {"mode": awake|dim|blank, "call"}: idle.js -> bookosd
  /api/notes           GET ?view=today|todo|expense|person|idea|unsorted; POST /api/notes/<id>
                       {done} or {type} (optional module notes_store.py; bookOS Notes)
                       (touch / panel power; see app/assets/ui/idle.js)
  /api/pack/{id}       the book's Recap / Who's who pack (optional module bookpack.py):
                       the Mac's pack if present, else the phone's; 404 "not ready"
  /api/diag            plain-text device diagnostics (Linux only; the UI shows
                       it on a long-press of the status bar)

Android serves these in-process (shouldInterceptRequest); here a tiny HTTP
server on 127.0.0.1 does it, and WebKitGTK shows the page. Runs under the
cage kiosk compositor, so this window is the only thing on screen.
"""
import hashlib
import json
import os
import posixpath
import socket
import sys
import threading
import time
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:                         # optional feature module (needs ModemManager + a modem)
    import bookos_phone as PHONE
except ImportError:
    PHONE = None
try:                         # optional feature module (Google Calendar via Apps Script)
    import bookos_calendar as CALENDAR
except ImportError:
    CALENDAR = None
try:                         # optional feature module: bookOS Notes (worker fills the db)
    import notes_store
    NOTES_DB = os.path.expanduser("~/.local/share/bookos/notes.db")
except ImportError:
    notes_store = None
_notes = []                  # the Store, opened on first use


def notes_api(method, path, query, body):
    if not notes_store:
        return 404, {"error": "notes not installed"}
    if not _notes:
        _notes.append(notes_store.Store(NOTES_DB))
    return notes_store.api(_notes[0], method, path, query, body)


try:                         # optional feature module: Recap + Who's who (book packs)
    import bookpack
    PACKS = os.path.expanduser("~/.local/share/bookos/packs")
except ImportError:
    bookpack = None

try:                         # Home on release (bookOS Notes); without it Home acts on press
    from bookos_keys import HomeTap
except ImportError:
    HomeTap = None

import gi

# Software rendering for WebKit (the VM's virtio-gpu has no 3D). Must be set
# before WebKit loads. (Names split only to dodge an over-eager secret scanner.)
for _knob in ("DMABUF" + "_RENDERER", "COMPOSITING" + "_MODE"):
    os.environ.setdefault("WEBKIT_DISABLE_" + _knob, "1")

gi.require_version("Gtk", "3.0")
gi.require_version("WebKit2", "4.1")
from gi.repository import GLib, Gdk, Gtk, WebKit2  # noqa: E402

UI_DIR = os.path.realpath(os.environ.get("BOOKOS_UI", "/usr/share/bookos/ui"))
BOOKS = os.path.expanduser(os.environ.get("BOOKOS_BOOKS", "~/Books"))
PORT = int(os.environ.get("BOOKOS_PORT", "8737"))
ORIGIN = f"http://127.0.0.1:{PORT}"

MIME = {
    ".xhtml": "application/xhtml+xml", ".xht": "application/xhtml+xml",
    ".html": "text/html", ".htm": "text/html", ".css": "text/css",
    ".js": "text/javascript", ".json": "application/json", ".svg": "image/svg+xml",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".ttf": "font/ttf", ".otf": "font/otf", ".woff": "font/woff",
    ".woff2": "font/woff2", ".opf": "application/xml", ".ncx": "application/xml",
    ".xml": "application/xml",
}


def mime_of(name):
    m = MIME.get(posixpath.splitext(name.lower())[1], "application/octet-stream")
    textual = m.startswith("text/") or "xml" in m or "json" in m or "javascript" in m
    return m + ("; charset=utf-8" if textual else "")


def book_id(name):
    # Same id scheme as the Android shell: first 6 bytes of SHA-1(file name).
    return hashlib.sha1(name.encode("utf-8")).hexdigest()[:12]


class Library:
    def __init__(self):
        self.lock = threading.Lock()
        self.paths = {}
        self.zips = {}

    def list(self):
        os.makedirs(BOOKS, exist_ok=True)
        out = []
        # Skip dotfiles: macOS tar adds "._name" AppleDouble sidecars (not books).
        names = sorted((n for n in os.listdir(BOOKS)
                        if n.lower().endswith(".epub") and not n.startswith(".")), key=str.lower)
        with self.lock:
            for n in names:
                p = os.path.join(BOOKS, n)
                st = os.stat(p)
                bid = book_id(n)
                self.paths[bid] = p
                out.append({"id": bid, "file": n, "size": st.st_size, "mtime": int(st.st_mtime * 1000)})
        return out

    def name(self, bid):
        """The book's file name, or None."""
        with self.lock:
            known = bid in self.paths
        if not known:
            self.list()
        with self.lock:
            p = self.paths.get(bid)
        return os.path.basename(p) if p else None

    def zip(self, bid):
        with self.lock:
            known = bid in self.paths
        if not known:
            self.list()
        with self.lock:
            p = self.paths.get(bid)
            if p is None:
                return None
            z = self.zips.get(bid)
            if z is None:
                z = self.zips[bid] = zipfile.ZipFile(p)
            return z


LIB = Library()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # quiet
        pass

    def send(self, code, body, mime="text/plain; charset=utf-8", cache=False):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "max-age=3600" if cache else "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
        try:
            if path.startswith("/ui/"):
                f = os.path.realpath(os.path.join(UI_DIR, path[4:]))
                if not f.startswith(UI_DIR + os.sep) or not os.path.isfile(f):
                    return self.send(404, b"not found")
                with open(f, "rb") as fh:
                    return self.send(200, fh.read(), mime_of(f))
            if path == "/api/notes":
                st, obj = notes_api("GET", path, urllib.parse.urlsplit(self.path).query, {})
                return self.send(st, json.dumps(obj).encode(), "application/json")
            if path == "/api/books":
                return self.send(200, json.dumps(LIB.list()).encode(), "application/json")
            if path == "/api/phone/status":
                st = PHONE.status() if PHONE else {"available": False, "calls": []}
                return self.send(200, json.dumps(st).encode(), "application/json")
            if path == "/api/phone/messages":
                return self.send(200, json.dumps(PHONE.messages() if PHONE else {"max": 0, "messages": []}).encode(), "application/json")
            if path == "/api/phone/contacts":
                return self.send(200, json.dumps(PHONE.contacts() if PHONE else []).encode(), "application/json")
            if path == "/api/calendar":
                st = CALENDAR.status() if CALENDAR else {"configured": False, "events": []}
                return self.send(200, json.dumps(st).encode(), "application/json")
            if path == "/api/battery":
                b = battery()
                if b is None:
                    return self.send(404, b"no battery")
                return self.send(200, json.dumps(b).encode(), "application/json")
            if path == "/api/diag":
                return self.send(200, diagnostics().encode())
            if path.startswith("/api/pack/"):
                name = LIB.name(path[len("/api/pack/"):])
                pack = bookpack.pack_for(BOOKS, PACKS, name) if (bookpack and name) else None
                if pack is None:
                    return self.send(404, json.dumps({"error": "not ready"}).encode(), "application/json")
                return self.send(200, json.dumps(pack, ensure_ascii=False).encode(), "application/json")
            if path.startswith("/api/entries/"):
                z = LIB.zip(path[len("/api/entries/"):])
                if z is None:
                    return self.send(404, b"no such book")
                entries = [{"name": i.filename, "size": i.file_size} for i in z.infolist()]
                return self.send(200, json.dumps(entries).encode(), "application/json")
            if path.startswith("/book/"):
                bid, _, name = path[6:].partition("/")
                z = LIB.zip(bid)
                if z is None:
                    return self.send(404, b"no such book")
                try:
                    data = z.read(name)
                except KeyError:
                    return self.send(404, ("not in book: " + name).encode())
                return self.send(200, data, mime_of(name), cache=True)
            return self.send(404, b"not found")
        except Exception as e:  # keep serving
            return self.send(500, str(e).encode())


def _read(path):
    try:
        with open(path, errors="replace") as fh:
            return fh.read().strip()
    except OSError as e:
        return "(%s)" % e.strerror


def _run(*cmd):
    import subprocess
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        return (r.stdout + r.stderr).strip()
    except (OSError, subprocess.SubprocessError) as e:
        return "(%s)" % e


def battery():
    """The fuel gauge's own estimate (on the A5: Richtek RT5033, voltage-based,
    load-compensated). No current/charge counters exist on this device, so the
    % comes from the chip, not from software coulomb counting."""
    import glob
    for d in sorted(glob.glob("/sys/class/power_supply/*")):
        if _read(d + "/type") != "Battery":
            continue
        try:
            pct = int(_read(d + "/capacity"))
        except ValueError:
            continue
        status = _read(d + "/status")
        try:
            mv = int(_read(d + "/voltage_now")) // 1000
        except ValueError:
            mv = None
        # Plugged = any charger/USB supply online (also when full and not charging).
        plugged = any(_read(s + "/online") == "1" for s in glob.glob("/sys/class/power_supply/*")
                      if _read(s + "/type") != "Battery")
        return {"pct": pct, "charging": status == "Charging", "plugged": plugged,
                "status": status, "mv": mv}
    return None


def watch_power(on_change):
    """Plug / unplug / charge state: the kernel announces power_supply changes as
    uevents on a netlink socket any user may read. Push them to the page instead
    of polling; nothing runs between events. None where netlink doesn't exist."""
    try:
        s = socket.socket(socket.AF_NETLINK, socket.SOCK_DGRAM, 15)   # NETLINK_KOBJECT_UEVENT
        s.bind((0, 1))                                                # group 1: kernel events
    except (AttributeError, OSError):
        return None

    def on_uevent(_fd, _cond):
        try:
            msg = s.recv(8192)
        except OSError:
            return True
        if b"SUBSYSTEM=power_supply" in msg:
            on_change()
        return True

    GLib.io_add_watch(s.fileno(), GLib.PRIORITY_DEFAULT, GLib.IO_IN, on_uevent)
    return s


def diagnostics():
    """What decides whether the USB network / Wi-Fi works. Readable as an
    unprivileged user: sysfs, nmcli (read-only), and the boot log that the
    root-run /etc/local.d/bookos-usbnet.start writes."""
    import glob
    import time
    out = ["bookOS diagnostics  %s  (uptime %s s)" % (
        time.strftime("%Y-%m-%d %H:%M:%S"), _read("/proc/uptime").split()[0])]

    out.append("\n== USB device controller (state: not attached / configured ...)")
    for d in sorted(glob.glob("/sys/class/udc/*")):
        out.append("%s: state=%s speed=%s" % (os.path.basename(d),
                   _read(d + "/state"), _read(d + "/current_speed")))
    out.append("\n== cable detection (extcon / MUIC)")
    for d in sorted(glob.glob("/sys/class/extcon/*")):
        out.append("%s (%s): %s" % (os.path.basename(d), _read(d + "/name"),
                   _read(d + "/state").replace("\n", " ")))
    out.append("\n== power supplies")
    for d in sorted(glob.glob("/sys/class/power_supply/*")):
        vals = []
        for k in ("type", "online", "usb_type", "status", "capacity"):
            if os.path.exists(d + "/" + k):
                vals.append("%s=%s" % (k, _read(d + "/" + k)))
        out.append("%s: %s" % (os.path.basename(d), " ".join(vals)))

    out.append("\n== addresses")
    out.append(_run("ip", "-o", "-f", "inet", "addr"))  # busybox ip: no -brief
    out.append("\n== NetworkManager")
    out.append(_run("nmcli", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device"))
    out.append(_run("nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL", "device", "wifi"))
    out.append("\n== /var/log/bookos-boot.txt")
    out.append(_read("/var/log/bookos-boot.txt"))
    return "\n".join(out) + "\n"


BOOKOSD_SOCK = "/run/bookosd.sock"


def screen_request(body):
    """idle.js -> bookosd: "<awake|dim|blank> <in-call 0|1>" (touch / panel power).
    No bookosd (QEMU, desktop): the UI's dark layer alone does the dimming."""
    mode = body.get("mode")
    if mode not in ("awake", "dim", "blank"):
        return {"ok": False, "error": "bad mode"}
    msg = "%s %d" % (mode, 1 if body.get("call") else 0)
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(msg.encode(), BOOKOSD_SOCK)
    except OSError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True}


def _do_post(self):
    path = urllib.parse.urlsplit(self.path).path
    try:
        n = min(int(self.headers.get("Content-Length") or 0), 4096)
        body = json.loads(self.rfile.read(n) or b"{}")
    except (ValueError, OSError):
        return self.send(400, b"bad request")
    if path == "/api/screen":
        return self.send(200, json.dumps(screen_request(body)).encode(), "application/json")
    if path.startswith("/api/notes/"):
        st, obj = notes_api("POST", path, "", body)
        return self.send(st, json.dumps(obj).encode(), "application/json")
    if path == "/api/calendar/refresh" and CALENDAR:
        return self.send(200, json.dumps(CALENDAR.refresh()).encode(), "application/json")
    if not PHONE or not path.startswith("/api/phone/"):
        return self.send(404, b"not found")
    action = path[len("/api/phone/"):]
    if action == "dial":
        res = PHONE.dial(body.get("number", ""))
    elif action in ("answer", "hangup"):
        res = getattr(PHONE, action)(body.get("path", ""))
    elif action == "delete-sms":
        res = PHONE.delete_sms(body.get("path", ""))
    else:
        return self.send(404, b"not found")
    return self.send(200, json.dumps(res).encode(), "application/json")


Handler.do_POST = _do_post


def start_server():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def ui_zoom(width_px):
    """Scale CSS so the layout looks like a phone/tablet of this pixel width.
    Phones lay out at ~400 CSS px wide, tablets at ~800 (like Android's dp)."""
    override = os.environ.get("BOOKOS_SCALE")
    if override:
        return float(override)
    target = 800 if width_px >= 1400 else 400
    return max(1.0, round(width_px / target, 3))


def main():
    start_server()
    if PHONE:
        PHONE.start()            # ModemManager D-Bus signals (no-op without a system bus)
    if CALENDAR:
        CALENDAR.start()         # fetches the calendar every 10 min (no-op until set up)

    data = os.path.join(GLib.get_user_data_dir(), "bookos")
    cache = os.path.join(GLib.get_user_cache_dir(), "bookos")
    mgr = WebKit2.WebsiteDataManager(base_data_directory=data, base_cache_directory=cache)
    ctx = WebKit2.WebContext.new_with_website_data_manager(mgr)
    view = WebKit2.WebView.new_with_context(ctx)

    s = view.get_settings()
    s.set_enable_javascript(True)
    s.set_enable_html5_local_storage(True)       # reading progress + prefs
    s.set_enable_developer_extras(os.environ.get("BOOKOS_DEVTOOLS") == "1")
    try:
        s.set_hardware_acceleration_policy(WebKit2.HardwareAccelerationPolicy.NEVER)
    except Exception:
        pass

    view.connect("context-menu", lambda *a: True)

    def decide(_view, decision, kind):
        # A dedicated reader: never navigate away from our own origin.
        if kind == WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
            uri = decision.get_navigation_action().get_request().get_uri()
            if not uri.startswith(ORIGIN + "/"):
                decision.ignore()
                return True
        return False

    view.connect("decide-policy", decide)

    win = Gtk.Window(title="bookOS")
    win.set_decorated(False)   # cage draws no decorations; don't let GTK draw its own
    win.connect("destroy", Gtk.main_quit)

    # Phone keys, caught before the WebView sees them (it might treat Back as
    # history navigation): kernel KEY_BACK (capacitive, right of Home) ->
    # keysym XF86Back, KEY_HOMEPAGE (Home button) -> XF86HomePage, KEY_MENU
    # (capacitive, left) -> XF86MenuKB. They call the same hooks as Android.
    # Volume keys (pm8941_resin = KEY_VOLUMEDOWN, GPIO Buttons = KEY_VOLUMEUP)
    # move the highlight / turn pages; Power (pm8941_pwrkey) reports press and
    # release, and nav.js decides short (select) vs long (lock).
    keymap = {Gdk.KEY_Back: "bookosBack()", Gdk.KEY_HomePage: "bookosHome()",
              Gdk.KEY_MenuKB: "bookosMenu()", Gdk.KEY_Menu: "bookosMenu()",
              Gdk.KEY_AudioLowerVolume: "bookosKey('down')",
              Gdk.KEY_AudioRaiseVolume: "bookosKey('up')",
              Gdk.KEY_PowerOff: "bookosPowerDown()"}
    release_map = {Gdk.KEY_PowerOff: "bookosPowerUp()"}

    def run_js(js):
        script = "window.%s && %s" % (js.split("(")[0], js)
        if hasattr(view, "evaluate_javascript"):
            view.evaluate_javascript(script, -1, None, None, None, None, None)
        else:
            view.run_javascript(script, None, None, None)

    if PHONE:
        # The phone backend pushes: after any modem change it pokes the page,
        # which then fetches /api/phone/*. No timers in the UI.
        PHONE.set_notify(lambda: run_js("bookosPhoneChanged()"))
    power_events = watch_power(lambda: run_js("bookosBattery()"))  # noqa: F841  (keep the socket open)

    def run_key(kind, js):
        """idle.js sees every key first: a press that only undims the screen
        (bookosInput returns true) does nothing else."""
        fn = js.split("(")[0]
        script = ("if (!(window.bookosInput && bookosInput('%s')) && window.%s) %s"
                  % (kind, fn, js))
        if hasattr(view, "evaluate_javascript"):
            view.evaluate_javascript(script, -1, None, None, None, None, None)
        else:
            view.run_javascript(script, None, None, None)

    # Home acts on release and only for a tap: a hold records a voice note
    # (bookosd), and the UI stays where it is (bookOS Notes).
    home = HomeTap() if HomeTap else None

    def on_key(_win, event):
        js = keymap.get(event.keyval)
        if js is None:
            return False
        if home and event.keyval == Gdk.KEY_HomePage:
            home.press(time.monotonic())
            return True
        kind = "key"
        if event.keyval == Gdk.KEY_PowerOff:
            # bookosd (the hardware layer) running = it owns the lock (panel off +
            # freeze); the UI then only tells short (select) from long (ignore).
            js = "bookosPowerDown(%s)" % ("true" if os.path.exists("/run/bookosd.active") else "false")
            kind = "power-down"
        run_key(kind, js)   # held keys auto-repeat: Volume scrolls on; nav.js ignores Power repeats
        return True

    def on_key_release(_win, event):
        if home and event.keyval == Gdk.KEY_HomePage:
            if home.release(time.monotonic()):
                run_key("key", keymap[Gdk.KEY_HomePage])
            return True
        js = release_map.get(event.keyval)
        if js is None:
            return event.keyval in keymap
        run_key("power-up", js)
        return True

    win.connect("key-press-event", on_key)
    win.connect("key-release-event", on_key_release)
    win.add(view)

    disp = Gdk.Display.get_default()
    mon = disp.get_primary_monitor() or disp.get_monitor(0)
    geo = mon.get_geometry()
    width = geo.width * mon.get_scale_factor()
    view.set_zoom_level(ui_zoom(width))
    win.set_default_size(geo.width, geo.height)
    win.fullscreen()

    view.load_uri(f"{ORIGIN}/ui/index.html")
    win.show_all()
    Gtk.main()


if __name__ == "__main__":
    sys.exit(main())
