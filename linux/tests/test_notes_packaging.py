"""bookOS Notes AC12 (offline: engines + models in the image) and AC14 (worker service).

Static checks of the files that build the phone image.
Run on the Mac:  python3 -m unittest discover -s linux/tests
"""
import os
import re
import unittest

LINUX = os.path.join(os.path.dirname(__file__), "..")


def read(name):
    with open(os.path.join(LINUX, name)) as fh:
        return fh.read()


class PackagingTest(unittest.TestCase):
    def test_image_installs_the_engines(self):
        # On the phone, packages are baked in by pmbootstrap from extra_packages
        # (scripts/phone.sh); provision.sh only says "already in the image".
        line = re.search(r"^extra_packages = (.*)$", read("../scripts/phone.sh"), re.M)
        self.assertIsNotNone(line)
        pkgs = line.group(1).split(",")
        for pkg in ("whisper.cpp", "llama.cpp", "llama.cpp-cpu", "llama.cpp-extras"):
            self.assertIn(pkg, pkgs)

    def test_image_ships_the_models(self):
        prov = read("provision.sh")
        self.assertIn("/usr/share/bookos/models", prov)
        for model in ("ggml-base.en-q5_1.bin", "ggml-silero-v6.2.0.bin", "bge-small-en"):
            self.assertIn(model, prov)

    def test_worker_service_runs_as_reader(self):
        initd = read("bookos-notes.initd")
        self.assertIn('command_user="reader', initd)
        self.assertRegex(initd, r"nice|SSD_NICELEVEL|--nicelevel")
        self.assertIn("notes_worker.py", initd)
        prov = read("provision.sh")
        self.assertIn("bookos-notes", prov)
        self.assertRegex(prov, r"rc-update add bookos-notes")


if __name__ == "__main__":
    unittest.main()
