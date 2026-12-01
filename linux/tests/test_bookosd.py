"""Tests for bookosd's lock state machine (pure logic, no hardware).

Run on the Mac:  python3 -m unittest discover -s linux/tests
Key values follow the kernel's input_event: 1 = press, 0 = release, 2 = autorepeat.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from bookosd import Lock, Screen  # noqa: E402

PRESS, RELEASE, REPEAT = 1, 0, 2


class LockTest(unittest.TestCase):
    def setUp(self):
        self.lock = Lock(long_press=0.5)

    def test_short_press_awake_does_nothing(self):
        # Short press = "select": that's the UI's job, bookosd stays out of it.
        self.assertEqual(self.lock.key(PRESS, 10.0), [])
        self.assertEqual(self.lock.key(RELEASE, 10.2), [])
        self.assertEqual(self.lock.tick(11.0), [])
        self.assertFalse(self.lock.asleep)

    def test_deadline_only_while_held_awake(self):
        self.assertIsNone(self.lock.deadline())          # idle: block forever, no wakeups
        self.lock.key(PRESS, 10.0)
        self.assertEqual(self.lock.deadline(), 10.5)
        self.lock.key(RELEASE, 10.1)
        self.assertIsNone(self.lock.deadline())

    def test_long_press_sleeps_then_grabs_on_release(self):
        self.lock.key(PRESS, 10.0)
        self.assertEqual(self.lock.tick(10.4), [])       # not yet
        self.assertEqual(self.lock.tick(10.5), ["sleep"])
        self.assertTrue(self.lock.asleep)
        self.assertIsNone(self.lock.deadline())
        # The release still reaches the UI (not grabbed yet); only then grab.
        self.assertEqual(self.lock.key(RELEASE, 11.0), ["grab"])

    def test_repeat_does_not_restart_the_timer(self):
        self.lock.key(PRESS, 10.0)
        self.lock.key(REPEAT, 10.3)
        self.assertEqual(self.lock.deadline(), 10.5)
        self.assertEqual(self.lock.tick(10.5), ["sleep"])

    def test_press_while_asleep_wakes_and_ungrabs_on_release(self):
        self._sleep()
        self.assertEqual(self.lock.key(PRESS, 20.0), ["wake"])
        self.assertFalse(self.lock.asleep)
        # Holding the wake press must not put the phone straight back to sleep.
        self.assertIsNone(self.lock.deadline())
        self.assertEqual(self.lock.tick(25.0), [])
        self.assertEqual(self.lock.key(RELEASE, 25.1), ["ungrab"])

    def test_after_wake_long_press_sleeps_again(self):
        self._sleep()
        self.lock.key(PRESS, 20.0)
        self.lock.key(RELEASE, 20.1)
        self.lock.key(PRESS, 30.0)
        self.assertEqual(self.lock.tick(30.5), ["sleep"])

    def test_stray_release_is_ignored(self):
        self.assertEqual(self.lock.key(RELEASE, 1.0), [])
        self.assertFalse(self.lock.asleep)

    # ---- waking from something other than the Power key (incoming call) ----
    def test_external_wake_while_awake_does_nothing(self):
        self.assertEqual(self.lock.external_wake(), [])

    def test_external_wake_asleep_releases_the_grab(self):
        self._sleep()                                     # Power released -> grabbed
        self.assertEqual(self.lock.external_wake(), ["wake", "ungrab"])
        self.assertFalse(self.lock.asleep)
        # Next Power press is a normal awake press: short = UI select, long = sleep.
        self.assertEqual(self.lock.key(PRESS, 40.0), [])
        self.assertEqual(self.lock.tick(40.5), ["sleep"])

    def test_external_wake_while_sleep_press_still_held(self):
        self.lock.key(PRESS, 10.0)
        self.lock.tick(10.5)                              # asleep, not grabbed yet
        self.assertEqual(self.lock.external_wake(), ["wake"])
        self.assertEqual(self.lock.key(RELEASE, 11.0), [])   # no grab: we're awake
        self.assertIsNone(self.lock.deadline())

    def _sleep(self):
        self.lock.key(PRESS, 10.0)
        self.lock.tick(10.5)
        self.lock.key(RELEASE, 11.0)


if __name__ == "__main__":
    unittest.main()


class LockInCallTest(unittest.TestCase):
    """During a call, holding Power must not freeze the UI (hang-up lives there):
    the UI's call guard blanks the screen instead."""

    def setUp(self):
        self.lock = Lock(long_press=0.5)
        self.lock.in_call = True

    def test_hold_in_call_never_sleeps(self):
        self.lock.key(PRESS, 10.0)
        self.assertIsNone(self.lock.deadline())
        self.assertEqual(self.lock.tick(11.0), [])
        self.assertFalse(self.lock.asleep)
        self.assertEqual(self.lock.key(RELEASE, 11.1), [])

    def test_call_ends_then_hold_sleeps_again(self):
        self.lock.in_call = False
        self.lock.key(PRESS, 10.0)
        self.assertEqual(self.lock.tick(10.5), ["sleep"])


class ScreenTest(unittest.TestCase):
    """UI requests while awake: awake / dim (touch off) / blank (panel + touch +
    touchkeys off). Answers with the hardware steps from the current state."""

    def setUp(self):
        self.s = Screen()

    def test_starts_awake_and_same_mode_is_a_no_op(self):
        self.assertEqual(self.s.mode, "awake")
        self.assertEqual(self.s.request("awake", locked=False), [])

    def test_dim_turns_touch_off_only(self):
        self.assertEqual(self.s.request("dim", locked=False), ["touch-off"])
        self.assertEqual(self.s.request("awake", locked=False), ["touch-on"])

    def test_blank_turns_everything_off_and_back_in_reverse(self):
        self.assertEqual(self.s.request("blank", locked=False), ["touch-off", "keys-off", "panel-off"])
        self.assertEqual(self.s.request("awake", locked=False), ["panel-on", "keys-on", "touch-on"])

    def test_dim_to_blank_and_back(self):
        self.s.request("dim", locked=False)
        self.assertEqual(self.s.request("blank", locked=False), ["keys-off", "panel-off"])
        self.assertEqual(self.s.request("dim", locked=False), ["panel-on", "keys-on"])
        self.assertEqual(self.s.mode, "dim")

    def test_ignored_while_locked(self):
        # The lock owns the hardware; a late request from the UI must not undo it.
        self.assertEqual(self.s.request("blank", locked=True), [])
        self.assertEqual(self.s.mode, "awake")

    def test_unknown_mode_ignored(self):
        self.assertEqual(self.s.request("off", locked=False), [])
        self.assertEqual(self.s.mode, "awake")

    def test_wake_from_lock_resets_to_awake(self):
        # bookosd's wake turns panel + all input back on, whatever the UI asked before.
        self.s.request("blank", locked=False)
        self.s.after_wake()
        self.assertEqual(self.s.mode, "awake")
        self.assertEqual(self.s.request("awake", locked=False), [])
