"""bookOS Recap + Who's who AC8 (service + packaging), AC9 routing, AC10 + AC14 UI wiring.

Static checks of the files that build and update the phone image and the UI.
Run on the Mac:  python3 -m unittest discover -s linux/tests
"""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")


def read(rel):
    with open(os.path.join(ROOT, rel)) as fh:
        return fh.read()


class PackagingTest(unittest.TestCase):
    def test_service_runs_worker_as_reader_at_low_priority(self):            # AC8
        initd = read("linux/bookos-packs.initd")
        self.assertIn('command_user="reader', initd)
        # start-stop-daemon reads SSD_NICELEVEL only from its environment; a plain
        # assignment in the init script was measured on the A5 to leave nice at 0.
        self.assertRegex(initd, r'start_stop_daemon_args="[^"]*--nicelevel 19')
        self.assertIn("bookpack_worker.py", initd)

    def test_provision_installs_and_enables(self):                           # AC8
        prov = read("linux/provision.sh")
        for f in ("bookpack.py", "bookpack_worker.py", "bookos-packs.initd"):
            self.assertIn(f, prov)
        self.assertIn("rc-update add bookos-packs", prov)

    def test_phone_update_pushes_and_restarts(self):                         # AC8
        sh = read("scripts/phone.sh")
        upd = sh[sh.index("cmd_update() {"):]
        upd = upd[:upd.index("\n}\n")]
        for f in ("bookpack.py", "bookpack_worker.py", "bookos-packs.initd"):
            self.assertIn(f, upd)
        self.assertIn("rc-service bookos-packs restart", upd)

    def test_shell_routes_pack_api(self):                                     # AC9
        py = read("linux/bookos.py")
        self.assertIn('"/api/pack/"', py)
        self.assertIn("pack_for(", py)
        self.assertIn("not ready", py)

    def test_reader_exposes_position(self):                                   # AC10
        js = read("app/assets/ui/bookos.js")
        self.assertIn("window.bookosReaderPos", js)
        self.assertRegex(js, r"\(state\.page \+ 1\) / state\.pages")

    def test_toolbar_buttons_and_module(self):                                # AC14
        html = read("app/assets/ui/index.html")
        for bid in ("tb-recap", "tb-people"):
            m = re.search(r'<button[^>]*id="%s"[^>]*>' % bid, html)
            self.assertIsNotNone(m, bid)
            self.assertIn("hidden", m.group(0))          # recap.js shows them
        self.assertIn('<script src="recap.js">', html)
        self.assertIn('href="recap.css"', html)


if __name__ == "__main__":
    unittest.main()
