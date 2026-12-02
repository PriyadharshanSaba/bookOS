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


# ---------- bookOS Notes (spec AC1, AC2): Home-hold voice capture ----------
class CaptureTest(unittest.TestCase):
    """AC1: hold Home >= 0.5 s records; release stops; 50 s warns; 60 s splits;
    a clip released < 1.0 s after it started is discarded."""

    def setUp(self):
        import bookosd
        self.c = bookosd.Capture(hold=0.5, warn=50.0, cap=60.0, min_clip=1.0)

    def test_tap_does_nothing(self):
        # A short Home press is navigation: the UI's job, not a recording.
        self.assertEqual(self.c.key(PRESS, 10.0), [])
        self.assertEqual(self.c.key(RELEASE, 10.3), [])
        self.assertEqual(self.c.tick(11.0), [])
        self.assertIsNone(self.c.deadline())

    def test_hold_starts_recording_with_buzz(self):
        self.c.key(PRESS, 10.0)
        self.assertEqual(self.c.deadline(), 10.5)
        self.assertEqual(self.c.tick(10.4), [])
        self.assertEqual(self.c.tick(10.5), ["start", "buzz"])
        self.assertTrue(self.c.recording)

    def test_release_stops(self):
        self.c.key(PRESS, 10.0)
        self.c.tick(10.5)
        self.assertEqual(self.c.key(RELEASE, 14.0), ["stop"])
        self.assertFalse(self.c.recording)
        self.assertIsNone(self.c.deadline())

    def test_very_short_clip_is_discarded(self):
        # Pocket press: held just past 0.5 s, recorded < 1 s of audio.
        self.c.key(PRESS, 10.0)
        self.c.tick(10.5)
        self.assertEqual(self.c.key(RELEASE, 11.2), ["discard"])
        self.assertFalse(self.c.recording)

    def test_autorepeat_is_ignored(self):
        self.c.key(PRESS, 10.0)
        self.assertEqual(self.c.key(REPEAT, 10.2), [])
        self.assertEqual(self.c.tick(10.5), ["start", "buzz"])
        self.assertEqual(self.c.key(REPEAT, 12.0), [])
        self.assertTrue(self.c.recording)

    def test_warns_at_50_seconds(self):
        self.c.key(PRESS, 10.0)
        self.c.tick(10.5)                                  # recording starts at 10.5
        self.assertEqual(self.c.deadline(), 60.5)
        self.assertEqual(self.c.tick(60.5), ["warn"])
        self.assertEqual(self.c.tick(61.0), [])           # only once

    def test_cap_at_60_seconds_starts_a_linked_clip(self):
        self.c.key(PRESS, 10.0)
        self.c.tick(10.5)
        self.c.tick(60.5)
        self.assertEqual(self.c.deadline(), 70.5)
        self.assertEqual(self.c.tick(70.5), ["stop", "start-linked"])
        self.assertTrue(self.c.recording)
        self.assertEqual(self.c.deadline(), 120.5)        # the new clip warns at its own 50 s
        self.assertEqual(self.c.key(RELEASE, 80.0), ["stop"])

    def test_release_without_press_is_ignored(self):
        self.assertEqual(self.c.key(RELEASE, 10.0), [])


class SleepGrabTest(unittest.TestCase):
    """AC2: asleep, 'GPIO Buttons' (Home + Volume Up) is grabbed, not inhibited,
    so Home-hold capture works with the panel off; touch, touch keys and
    pm8941_resin stay inhibited."""

    def test_gpio_buttons_grabbed_not_inhibited_while_asleep(self):
        from unittest import mock
        import bookosd
        calls = []
        with mock.patch.object(bookosd, "inhibit", lambda on, names=bookosd.INHIBIT: calls.append(("inhibit", on, tuple(names)))), \
                mock.patch.object(bookosd, "freeze", lambda on: None), \
                mock.patch.object(bookosd, "display", lambda on: None), \
                mock.patch.object(bookosd.fcntl, "ioctl", lambda fd, req, arg: calls.append(("ioctl", fd, req, arg))):
            hw = bookosd.Hardware(power_fd=3, buttons_fd=7)
            hw.do("sleep")
            inhibited = [c for c in calls if c[0] == "inhibit" and c[1]]
            self.assertTrue(inhibited)
            for _, _, names in inhibited:
                self.assertNotIn("GPIO Buttons", names)
                for still in ("pm8941_resin", bookosd.TOUCH, bookosd.TOUCH_KEYS):
                    self.assertIn(still, names)
            self.assertIn(("ioctl", 7, bookosd.EVIOCGRAB, 1), calls)
            calls.clear()
            hw.do("wake")
            self.assertIn(("ioctl", 7, bookosd.EVIOCGRAB, 0), calls)
