"""bookOS Notes: the notes database (one SQLite file, the only copy; export over USB).

Views: today (open todos due <= today or undated, plus yesterday's ideas and
expenses), todo (open), idea, expense, person, unsorted (no type yet).
A note re-filed by the user becomes memory for the nearest-neighbour sorter.
clock_ok = 0 when a note's time is earlier than the image build (the A5's
clock resets on reboot; v1 only flags it).
"""
import datetime as dt
import json
import os
import sqlite3
import threading
import time
import urllib.parse

TYPES = ("todo", "expense", "person", "idea")
VIEWS = ("today", "todo", "expense", "person", "idea", "unsorted")
SCHEMA = """
CREATE TABLE IF NOT EXISTS notes (
  id         INTEGER PRIMARY KEY,
  created_at REAL NOT NULL,
  text       TEXT NOT NULL,
  type       TEXT,
  about      TEXT,
  amount     INTEGER,
  due        TEXT,
  done       INTEGER NOT NULL DEFAULT 0,
  sorted_by  TEXT,
  vec        TEXT,
  clock_ok   INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS notes_type ON notes(type, done);
"""
FIELDS = ("id", "created_at", "text", "type", "about", "amount", "due", "done", "sorted_by", "clock_ok")


def _day_range(day):
    start = dt.datetime.combine(day, dt.time()).timestamp()
    return start, start + 86400


class Store:
    def __init__(self, path, build_time=0.0):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.build_time = build_time
        self.lock = threading.Lock()              # the HTTP server's threads share one connection
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def _row(self, r):
        n = dict(zip(FIELDS, r))
        n["done"], n["clock_ok"] = bool(n["done"]), bool(n["clock_ok"])
        return n

    def add(self, text, type, about=None, amount=None, due=None, created_at=None,
            sorted_by="rule", vec=None):
        if type is not None and type not in TYPES:
            raise ValueError("unknown type %r" % type)
        created_at = time.time() if created_at is None else created_at
        with self.lock, self.db:
            cur = self.db.execute(
                "INSERT INTO notes (created_at, text, type, about, amount, due, sorted_by, vec, clock_ok)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (created_at, text, type, about, amount, due.isoformat() if due else None, sorted_by,
                 json.dumps(vec) if vec is not None else None, int(created_at >= self.build_time)))
            return cur.lastrowid

    def get(self, note_id):
        with self.lock:
            r = self.db.execute("SELECT %s FROM notes WHERE id=?" % ",".join(FIELDS), (note_id,)).fetchone()
        return self._row(r) if r else None

    def list(self, view, today=None):
        if view not in VIEWS:
            raise ValueError("unknown view %r" % view)
        today = today or dt.date.today()
        cols = ",".join(FIELDS)
        if view == "today":
            y0, y1 = _day_range(today - dt.timedelta(days=1))
            sql = ("SELECT %s FROM notes WHERE (type='todo' AND done=0 AND (due IS NULL OR due<=?))"
                   " OR (type IN ('idea','expense') AND created_at>=? AND created_at<?)" % cols)
            args = (today.isoformat(), y0, y1)
        elif view == "todo":
            sql, args = "SELECT %s FROM notes WHERE type='todo' AND done=0" % cols, ()
        elif view == "unsorted":
            sql, args = "SELECT %s FROM notes WHERE type IS NULL" % cols, ()
        else:
            sql, args = "SELECT %s FROM notes WHERE type=?" % cols, (view,)
        with self.lock:
            rows = self.db.execute(sql + " ORDER BY created_at DESC", args).fetchall()
        return [self._row(r) for r in rows]

    def _update(self, note_id, sql, args):
        with self.lock, self.db:
            if self.db.execute(sql, args + (note_id,)).rowcount == 0:
                raise KeyError(note_id)

    def set_done(self, note_id, done):
        self._update(note_id, "UPDATE notes SET done=? WHERE id=?", (int(bool(done)),))

    def refile(self, note_id, type):
        if type not in TYPES:
            raise ValueError("unknown type %r" % type)
        self._update(note_id, "UPDATE notes SET type=?, sorted_by='user' WHERE id=?", (type,))

    def delete(self, note_id):
        """'Clear' in the UI: gone for good (also from exports)."""
        self._update(note_id, "DELETE FROM notes WHERE id=?", ())

    def memory(self):
        """[(type, vector)] of the notes the user filed by hand: the sorter learns from these."""
        with self.lock:
            rows = self.db.execute("SELECT type, vec FROM notes WHERE sorted_by='user'"
                                   " AND type IS NOT NULL AND vec IS NOT NULL ORDER BY id").fetchall()
        return [(t, json.loads(v)) for t, v in rows]


# ---------------------------------------------------------------- HTTP API (AC9)
def _public(n):
    return {k: v for k, v in n.items() if k != "vec"}


def api(store, method, path, query, body, today=None):
    """Routing for bookos.py (which imports GTK, so it lives here to be testable).
    Returns (status, JSON-able object)."""
    if method == "GET" and path == "/api/notes":
        view = urllib.parse.parse_qs(query).get("view", ["today"])[0]
        try:
            notes = store.list(view, today=today)
        except ValueError:
            return 400, {"error": "unknown view"}
        return 200, {"view": view, "notes": [_public(n) for n in notes]}
    if method == "POST" and path.startswith("/api/notes/"):
        try:
            note_id = int(path[len("/api/notes/"):])
        except ValueError:
            return 404, {"error": "no such note"}
        try:
            if body.get("clear"):
                store.delete(note_id)
                return 200, {"ok": True, "cleared": note_id}
            if "type" in body:
                store.refile(note_id, body["type"])
            elif "done" in body:
                store.set_done(note_id, bool(body["done"]))
            else:
                return 400, {"error": "send {done}, {type} or {clear}"}
        except KeyError:
            return 404, {"error": "no such note"}
        except ValueError:
            return 400, {"error": "unknown type"}
        return 200, {"ok": True, "note": _public(store.get(note_id))}
    return 404, {"error": "not found"}


# ---------------------------------------------------------------- export (AC11)
SECTIONS = (("todo", "To-do"), ("expense", "Expenses"), ("person", "People"), ("idea", "Ideas"), (None, "Unsorted"))


def export_markdown(store):
    with store.lock:
        rows = [store._row(r) for r in store.db.execute(
            "SELECT %s FROM notes ORDER BY created_at" % ",".join(FIELDS)).fetchall()]
    out = ["# bookOS notes", "", "Exported %s. %d notes." % (time.strftime("%Y-%m-%d %H:%M"), len(rows)), ""]
    for type_, title in SECTIONS:
        notes = [n for n in rows if n["type"] == type_]
        out += ["## " + title, ""]
        for n in notes:
            when = (dt.datetime.fromtimestamp(n["created_at"]).strftime("%Y-%m-%d")
                    if n["clock_ok"] else "(time unknown)")
            if type_ == "todo":
                line = "- [%s] %s" % ("x" if n["done"] else " ", n["text"])
                if n["due"]:
                    line += " (due %s)" % n["due"]
            elif type_ == "expense":
                line = "- %s ₹%s: %s" % (when, n["amount"] if n["amount"] is not None else "?", n["text"])
                when = None
            else:
                line = "- " + n["text"]
            if when and (type_ != "expense"):
                line += "  _%s_" % when if n["clock_ok"] else " " + when
            out.append(line)
        out.append("")
    return "\n".join(out)


def export(db_path, out_dir):
    """A consistent copy of the database (SQLite online backup) + notes.md."""
    os.makedirs(out_dir, exist_ok=True)
    src = Store(db_path)
    with src.lock:
        dst = sqlite3.connect(os.path.join(out_dir, "notes.db"))
        src.db.backup(dst)
        dst.close()
    with open(os.path.join(out_dir, "notes.md"), "w") as fh:
        fh.write(export_markdown(src))
    src.close()


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 4 and sys.argv[1] == "export":
        export(sys.argv[2], sys.argv[3])
    else:
        print("usage: notes_store.py export DB OUT_DIR")
