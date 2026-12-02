"""bookOS Notes AC8 (SQLite store) and AC13 (clock flag).

Run on the Mac:  python3 -m unittest discover -s linux/tests
"""
import datetime as dt
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

TODAY = dt.date(2026, 12, 1)


def ts(day, hour=10):
    return dt.datetime(day.year, day.month, day.day, hour).timestamp()


class StoreTest(unittest.TestCase):
    def setUp(self):
        from notes_store import Store
        self.dir = tempfile.TemporaryDirectory()
        self.s = Store(os.path.join(self.dir.name, "notes.db"))
        yday = TODAY - dt.timedelta(days=1)
        add = self.s.add
        self.todo_due_today = add("call the CA", "todo", due=TODAY, created_at=ts(yday), sorted_by="rule")
        self.todo_overdue = add("renew insurance", "todo", due=yday, created_at=ts(yday), sorted_by="rule")
        self.todo_undated = add("email the landlord", "todo", created_at=ts(yday), sorted_by="rule")
        self.todo_future = add("book tickets", "todo", due=TODAY + dt.timedelta(days=3), created_at=ts(yday), sorted_by="rule")
        self.idea_yday = add("a dark mode", "idea", created_at=ts(yday), sorted_by="memory")
        self.idea_old = add("a blog", "idea", created_at=ts(TODAY - dt.timedelta(days=5)), sorted_by="rule")
        self.exp_yday = add("auto 250", "expense", amount=250, created_at=ts(yday), sorted_by="rule")
        self.person = add("Kavya likes filter coffee", "person", created_at=ts(yday), sorted_by="rule")
        self.unsorted = add("hmm something", None, created_at=ts(yday), sorted_by="memory", vec=[0.1, 0.2])

    def tearDown(self):
        self.s.close()
        self.dir.cleanup()

    def ids(self, view):
        return {n["id"] for n in self.s.list(view, today=TODAY)}

    def test_add_and_get_round_trip(self):
        n = self.s.get(self.exp_yday)
        self.assertEqual((n["text"], n["type"], n["amount"], n["sorted_by"], n["done"]),
                         ("auto 250", "expense", 250, "rule", False))
        self.assertEqual(self.s.get(self.todo_due_today)["due"], "2026-12-01")

    def test_today_view(self):
        # open todos due <= today or undated, plus yesterday's ideas and expenses
        self.assertEqual(self.ids("today"), {self.todo_due_today, self.todo_overdue, self.todo_undated,
                                             self.idea_yday, self.exp_yday})

    def test_type_views(self):
        self.assertEqual(self.ids("idea"), {self.idea_yday, self.idea_old})
        self.assertEqual(self.ids("expense"), {self.exp_yday})
        self.assertEqual(self.ids("person"), {self.person})
        self.assertEqual(self.ids("unsorted"), {self.unsorted})
        self.assertEqual(self.ids("todo"), {self.todo_due_today, self.todo_overdue, self.todo_undated, self.todo_future})

    def test_mark_done_hides_from_todo_and_today(self):
        self.s.set_done(self.todo_undated, True)
        self.assertNotIn(self.todo_undated, self.ids("todo"))
        self.assertNotIn(self.todo_undated, self.ids("today"))
        self.assertTrue(self.s.get(self.todo_undated)["done"])

    def test_refile_becomes_user_memory(self):
        self.assertEqual(self.s.memory(), [])
        self.s.refile(self.unsorted, "idea")
        n = self.s.get(self.unsorted)
        self.assertEqual((n["type"], n["sorted_by"]), ("idea", "user"))
        self.assertEqual(self.s.memory(), [("idea", [0.1, 0.2])])
        self.assertIn(self.unsorted, self.ids("idea"))

    def test_unknown_view_and_type_rejected(self):
        with self.assertRaises(ValueError):
            self.s.list("nonsense", today=TODAY)
        with self.assertRaises(ValueError):
            self.s.refile(self.unsorted, "nonsense")

    def test_missing_note(self):
        self.assertIsNone(self.s.get(99999))
        with self.assertRaises(KeyError):
            self.s.set_done(99999, True)


class ClockTest(unittest.TestCase):
    def test_clock_unset_flag(self):
        # AC13: the A5 forgets the time on reboot; a note stamped before the
        # image was even built cannot have the right time.
        from notes_store import Store
        with tempfile.TemporaryDirectory() as d:
            build = ts(TODAY)
            s = Store(os.path.join(d, "notes.db"), build_time=build)
            bad = s.add("note after a reboot", "idea", created_at=build - 86400 * 365)
            good = s.add("note with the right time", "idea", created_at=build + 3600)
            self.assertFalse(s.get(bad)["clock_ok"])
            self.assertTrue(s.get(good)["clock_ok"])
            s.close()


if __name__ == "__main__":
    unittest.main()


class ApiTest(unittest.TestCase):
    """AC9: GET /api/notes?view=..., POST /api/notes/<id> {done}|{type}; bad input -> 4xx.
    bookos.py imports GTK, so the routing lives in notes_store.api() and bookos.py calls it."""

    def setUp(self):
        from notes_store import Store
        self.dir = tempfile.TemporaryDirectory()
        self.s = Store(os.path.join(self.dir.name, "notes.db"))
        self.todo = self.s.add("call the CA", "todo", due=TODAY, created_at=ts(TODAY), vec=[0.5, 0.5])
        self.loose = self.s.add("hmm", None, created_at=ts(TODAY), vec=[0.1, 0.9])

    def tearDown(self):
        self.s.close()
        self.dir.cleanup()

    def call(self, method, path, query="", body=None):
        from notes_store import api
        return api(self.s, method, path, query, body or {}, today=TODAY)

    def test_get_view(self):
        status, obj = self.call("GET", "/api/notes", "view=todo")
        self.assertEqual(status, 200)
        self.assertEqual(obj["view"], "todo")
        self.assertEqual([n["id"] for n in obj["notes"]], [self.todo])
        self.assertNotIn("vec", obj["notes"][0])

    def test_get_unknown_view_is_400(self):
        self.assertEqual(self.call("GET", "/api/notes", "view=nope")[0], 400)

    def test_post_done(self):
        status, obj = self.call("POST", "/api/notes/%d" % self.todo, body={"done": True})
        self.assertEqual(status, 200)
        self.assertTrue(obj["note"]["done"])
        self.assertEqual(self.call("GET", "/api/notes", "view=todo")[1]["notes"], [])

    def test_post_refile(self):
        status, obj = self.call("POST", "/api/notes/%d" % self.loose, body={"type": "idea"})
        self.assertEqual(status, 200)
        self.assertEqual((obj["note"]["type"], obj["note"]["sorted_by"]), ("idea", "user"))

    def test_post_errors(self):
        self.assertEqual(self.call("POST", "/api/notes/99999", body={"done": True})[0], 404)
        self.assertEqual(self.call("POST", "/api/notes/abc", body={"done": True})[0], 404)
        self.assertEqual(self.call("POST", "/api/notes/%d" % self.loose, body={"type": "nope"})[0], 400)
        self.assertEqual(self.call("POST", "/api/notes/%d" % self.loose, body={})[0], 400)


class ExportTest(unittest.TestCase):
    def test_markdown_export(self):
        # AC11: a readable copy grouped by type, made on the phone and pulled over USB.
        from notes_store import Store, export_markdown
        with tempfile.TemporaryDirectory() as d:
            s = Store(os.path.join(d, "notes.db"), build_time=ts(TODAY - dt.timedelta(days=30)))
            s.add("Call the CA on Thursday.", "todo", due=dt.date(2026, 12, 3), created_at=ts(TODAY))
            done = s.add("Book the gas cylinder.", "todo", created_at=ts(TODAY))
            s.set_done(done, True)
            s.add("Paid 200 rupees for the auto.", "expense", amount=200, created_at=ts(TODAY))
            s.add("Ravi's daughter is called Meera.", "person", created_at=ts(TODAY))
            s.add("A dark mode for the reader.", "idea", created_at=ts(TODAY))
            s.add("Hey, can you hear me?", None, created_at=ts(TODAY - dt.timedelta(days=400)))
            md = export_markdown(s)
            s.close()
        order = [md.index(h) for h in ("## To-do", "## Expenses", "## People", "## Ideas", "## Unsorted")]
        self.assertEqual(order, sorted(order))
        self.assertIn("- [ ] Call the CA on Thursday. (due 2026-12-03)", md)
        self.assertIn("- [x] Book the gas cylinder.", md)
        self.assertIn("₹200", md)
        self.assertIn("Ravi's daughter is called Meera.", md)
        self.assertIn("(time unknown)", md)            # the clock-flagged note says so


class ClearTest(unittest.TestCase):
    """AC15: 'Clear' permanently deletes a note (store + API)."""

    def setUp(self):
        from notes_store import Store
        self.dir = tempfile.TemporaryDirectory()
        self.s = Store(os.path.join(self.dir.name, "notes.db"))
        self.n = self.s.add("Hey, can you hear me?", "todo", created_at=ts(TODAY))

    def tearDown(self):
        self.s.close()
        self.dir.cleanup()

    def test_delete(self):
        self.s.delete(self.n)
        self.assertIsNone(self.s.get(self.n))
        self.assertEqual(self.s.list("todo", today=TODAY), [])
        with self.assertRaises(KeyError):
            self.s.delete(self.n)

    def test_api_clear(self):
        from notes_store import api
        status, obj = api(self.s, "POST", "/api/notes/%d" % self.n, "", {"clear": True}, today=TODAY)
        self.assertEqual((status, obj.get("ok")), (200, True))
        self.assertIsNone(self.s.get(self.n))
        self.assertEqual(api(self.s, "POST", "/api/notes/%d" % self.n, "", {"clear": True}, today=TODAY)[0], 404)
