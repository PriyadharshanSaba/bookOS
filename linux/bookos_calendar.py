"""bookOS calendar backend: Google Calendar via an Apps Script web app.

Optional module: bookos.py imports it if present. Reads the link from
~/.config/bookos/calendar.env (CALENDAR_URL=, CALENDAR_KEY=; pushed by
make phone-sync, mode 600), fetches events (12 h back .. 96 h ahead, repeating
events already expanded by Google) every 10 minutes and on demand, and caches
them in ~/.cache/bookos/calendar.json so the tile works offline with the last
known schedule. Both files are user data: never in the OS image or in git.

  status()     {"configured", "events": [{title, start, end}], "fetched", "error"}
  refresh()    fetch now, in the background
"""
import json
import os
import threading
import time
import urllib.parse
import urllib.request

ENV = os.path.expanduser("~/.config/bookos/calendar.env")
CACHE = os.path.expanduser("~/.cache/bookos/calendar.json")
EVERY = 600            # seconds between fetches

_lock = threading.Lock()
_wake = threading.Event()
_state = {"configured": False, "events": [], "fetched": None, "error": ""}


def _config():
    cfg = {}
    try:
        with open(ENV, encoding="utf-8") as fh:
            for line in fh:              # parsed, never executed
                k, sep, v = line.strip().partition("=")
                if sep and not k.startswith("#"):
                    cfg[k.strip()] = v.strip().strip("'\"")
    except OSError:
        pass
    return cfg.get("CALENDAR_URL", ""), cfg.get("CALENDAR_KEY", "")


def _load_cache():
    try:
        with open(CACHE, encoding="utf-8") as fh:
            data = json.load(fh)
        with _lock:
            _state.update(events=data.get("events", []), fetched=data.get("fetched"))
    except (OSError, ValueError):
        pass


def _fetch():
    url, key = _config()
    with _lock:
        _state["configured"] = bool(url and key)
    if not (url and key):
        return
    q = ("&" if "?" in url else "?") + urllib.parse.urlencode({"key": key})
    try:
        req = urllib.request.Request(url + q, headers={"User-Agent": "bookOS"})
        with urllib.request.urlopen(req, timeout=20) as r:       # follows Google's redirect
            data = json.load(r)
        if "error" in data:
            raise ValueError(data["error"])
        events = [e for e in data.get("events", []) if e.get("start") and e.get("end")]
        fetched = time.strftime("%Y-%m-%dT%H:%M:%S%z")
        os.makedirs(os.path.dirname(CACHE), mode=0o700, exist_ok=True)
        tmp = CACHE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"events": events, "fetched": fetched}, fh)
        os.chmod(tmp, 0o600)
        os.replace(tmp, CACHE)           # atomic: never a half-written cache
        with _lock:
            _state.update(events=events, fetched=fetched, error="")
    except Exception as e:               # offline, bad link, Google hiccup: keep the cache
        with _lock:
            _state["error"] = str(e)[:200]


def _loop():
    _load_cache()
    while True:
        _fetch()
        _wake.wait(EVERY)
        _wake.clear()


def start():
    threading.Thread(target=_loop, daemon=True).start()
    return True


def refresh():
    _wake.set()
    return {"ok": True}


def status():
    with _lock:
        return dict(_state, events=list(_state["events"]))
