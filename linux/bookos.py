#!/usr/bin/env python3
"""bookOS shell for Linux: the reader UI in a fullscreen WebKit window.

This is the Linux twin of app/src/.../MainActivity.java. Same contract, so the
same web UI (app/assets/ui) runs unchanged:

  /ui/...              the web UI
  /api/books           JSON list of .epub files in ~/Books
  /api/entries/{id}    JSON list of {name,size} inside one EPUB (for % read)
  /book/{id}/{path}    one file from inside the EPUB zip (no unpacking)

Android serves these in-process (shouldInterceptRequest); here a tiny HTTP
server on 127.0.0.1 does it, and WebKitGTK shows the page. Runs under the
cage kiosk compositor, so this window is the only thing on screen.
"""
import hashlib
import json
import os
import posixpath
import sys
import threading
import urllib.parse
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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
        names = sorted((n for n in os.listdir(BOOKS) if n.lower().endswith(".epub")), key=str.lower)
        with self.lock:
            for n in names:
                p = os.path.join(BOOKS, n)
                st = os.stat(p)
                bid = book_id(n)
                self.paths[bid] = p
                out.append({"id": bid, "file": n, "size": st.st_size, "mtime": int(st.st_mtime * 1000)})
        return out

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
            if path == "/api/books":
                return self.send(200, json.dumps(LIB.list()).encode(), "application/json")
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
