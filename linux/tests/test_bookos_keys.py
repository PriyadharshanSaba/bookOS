"""Tests for the UI's Home key (spec AC3): Home acts on RELEASE, and only for a tap.

A hold >= 0.5 s is a voice note (bookosd records it), so the UI must stay where it is.
Run on the Mac:  python3 -m unittest discover -s linux/tests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


class HomeTapTest(unittest.TestCase):
    def setUp(self):
        from bookos_keys import HomeTap
        self.h = HomeTap(long_press=0.5)

    def test_tap_navigates_on_release(self):
        self.assertFalse(self.h.press(10.0))          # nothing happens on press any more
        self.assertTrue(self.h.release(10.2))

    def test_hold_does_not_navigate(self):
        self.h.press(10.0)
        self.assertFalse(self.h.release(10.5))        # exactly the hold threshold: a recording

    def test_autorepeat_press_keeps_first_press_time(self):
        # GTK repeats key-press while held; the hold is measured from the first one.
        self.h.press(10.0)
        self.h.press(10.3)
        self.h.press(10.45)
        self.assertFalse(self.h.release(10.6))

    def test_release_without_press_does_nothing(self):
        self.assertFalse(self.h.release(10.0))

    def test_next_tap_after_a_hold_still_works(self):
        self.h.press(10.0)
        self.h.release(12.0)
        self.h.press(20.0)
        self.assertTrue(self.h.release(20.1))


if __name__ == "__main__":
    unittest.main()
