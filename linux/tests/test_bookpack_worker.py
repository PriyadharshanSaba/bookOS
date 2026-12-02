"""bookOS Recap + Who's who AC7: the phone's pack worker (linux/bookpack_worker.py).

Run on the Mac:  python3 -m unittest discover -s linux/tests
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))
import bookpack  # noqa: E402
import bookpack_worker  # noqa: E402
from test_bookpack import make_epub, mac_pack  # noqa: E402


class WorkerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.books = os.path.join(self.tmp.name, "Books")
        self.packs = os.path.join(self.tmp.name, "packs")
        os.makedirs(self.books)
        self.log = []
        make_epub(os.path.join(self.books, "good.epub"))
        make_epub(os.path.join(self.books, "has-mac.epub"))
        with open(os.path.join(self.books, "has-mac.pack.json"), "w") as fh:
            json.dump(mac_pack(), fh)
        with open(os.path.join(self.books, "broken.epub"), "wb") as fh:
            fh.write(b"this is not a zip")
        with open(os.path.join(self.books, "._good.epub"), "wb") as fh:   # macOS AppleDouble
            fh.write(b"junk")

    def tearDown(self):
        self.tmp.cleanup()

    def scan(self):
        return bookpack_worker.scan(self.books, self.packs, self.log.append)

    def pack_path(self, name):
        return os.path.join(self.packs, bookpack.book_id(name) + ".json")

    def test_builds_missing_skips_mac_and_broken(self):
        built = self.scan()
        self.assertEqual(built, ["good.epub"])
        with open(self.pack_path("good.epub")) as fh:
            pack = json.load(fh)
        self.assertEqual(pack["source"], "phone")
        self.assertFalse(os.path.exists(self.pack_path("has-mac.epub")))
        self.assertTrue(any("broken.epub" in line for line in self.log), self.log)
        self.assertEqual(sorted(os.listdir(self.packs)), [bookpack.book_id("good.epub") + ".json"])  # no temp files

    def test_current_pack_is_not_rebuilt_but_a_changed_book_is(self):
        self.scan()
        self.assertEqual(self.scan(), [])
        make_epub(os.path.join(self.books, "good.epub"),
                  [("c1", "One", ["Mr. Lee spoke.", "Mr. Lee left."], "bodymatter")])
        self.assertEqual(self.scan(), ["good.epub"])

    def test_a_better_builder_rebuilds_old_packs(self):
        self.scan()
        path = self.pack_path("good.epub")
        with open(path) as fh:
            pack = json.load(fh)
        self.assertEqual(pack["builder"], bookpack.BUILDER)
        pack["builder"] = bookpack.BUILDER - 1
        with open(path, "w") as fh:
            json.dump(pack, fh)
        self.assertEqual(self.scan(), ["good.epub"])

    def test_rescans_periodically(self):
        self.assertGreater(bookpack_worker.RESCAN_S, 0)
        self.assertLessEqual(bookpack_worker.RESCAN_S, 900)


if __name__ == "__main__":
    unittest.main()
