#!/usr/bin/env python3
"""bookOS pack worker: gives every book in ~/Books a Recap / Who's who pack.

Runs as OpenRC service bookos-packs (user reader, lowest CPU priority). Every
RESCAN_S it looks for books with no pack and builds one (bookpack.build_phone_pack:
plain code, quoted sentences only, seconds per book). It never touches a Mac pack
(~/Books/<name>.pack.json): those are better, and the reader prefers them.
A rebuilt or replaced book (different size) gets a fresh pack.
"""
import json
import os
import sys
import tempfile
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bookpack  # noqa: E402

BOOKS = os.path.expanduser(os.environ.get("BOOKOS_BOOKS", "~/Books"))
PACKS = os.path.expanduser(os.environ.get("BOOKOS_PACKS", "~/.local/share/bookos/packs"))
RESCAN_S = 300


def _current(path, size):
    """Same book (size) and built by this version of the builder."""
    p = bookpack.load_pack(path)
    return p is not None and p["book"]["size"] == size and p.get("builder") == bookpack.BUILDER


def scan(books_dir, packs_dir, log):
    """Build the packs that are missing or stale. Returns the book files built."""
    try:
        names = sorted(n for n in os.listdir(books_dir) if n.lower().endswith(".epub") and not n.startswith("."))
    except OSError as e:
        log("can't list %s: %s" % (books_dir, e))
        return []
    os.makedirs(packs_dir, exist_ok=True)
    built = []
    for name in names:
        epub = os.path.join(books_dir, name)
        if bookpack.load_pack(bookpack.mac_pack_path(books_dir, name)):
            continue                                     # the Mac's pack wins
        out = bookpack.phone_pack_path(packs_dir, name)
        try:
            if _current(out, os.path.getsize(epub)):
                continue
            t0 = time.time()
            pack = bookpack.build_phone_pack(epub)
            fd, tmp = tempfile.mkstemp(dir=packs_dir, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(pack, fh, ensure_ascii=False, separators=(",", ":"))
                os.replace(tmp, out)                     # atomic: the reader never sees half a pack
            except BaseException:
                os.unlink(tmp)
                raise
            log("built %s: %d chapters, %d people, %.1fs" % (
                name, len(pack["chapters"]), len(pack["people"]), time.time() - t0))
            built.append(name)
        except Exception as e:                           # one bad book never stops the others
            log("skipped %s: %s: %s" % (name, type(e).__name__, e))
    return built


def main():
    def log(msg):
        print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)

    log("bookos-packs: %s -> %s, every %ds" % (BOOKS, PACKS, RESCAN_S))
    while True:
        try:
            scan(BOOKS, PACKS, log)
        except Exception:
            log(traceback.format_exc())
        time.sleep(RESCAN_S)


if __name__ == "__main__":
    main()
