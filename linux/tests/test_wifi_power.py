"""Tests for bookos-wifi-power (written by linux/phone-hw.sh): Wi-Fi follows external power.

The script is pulled out of phone-hw.sh's heredoc and run against a fake charger
"online" file and a fake rfkill that records its calls, so this runs on the Mac.

Why the debounce: a worn micro-USB port (or a charger re-detecting) flickers the
charger's "online" bit. Blocking Wi-Fi on every 0 kept the radio from ever staying
up long enough to rejoin the network.

Run on the Mac:  python3 -m unittest discover -s linux/tests
"""
import os
import re
import stat
import subprocess
import tempfile
import time
import unittest

HERE = os.path.dirname(__file__)
PHONE_HW = os.path.join(HERE, "..", "phone-hw.sh")
DELAY = 0.4                                     # seconds; production default is 30


def wifi_script():
    src = open(PHONE_HW).read()
    m = re.search(r"cat > /usr/local/sbin/bookos-wifi-power <<'EOF'\n(.*?)\nEOF\n", src, re.S)
    assert m, "bookos-wifi-power heredoc not found in phone-hw.sh"
    return m.group(1) + "\n"


class WifiPowerTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.script = os.path.join(self.d, "bookos-wifi-power")
        with open(self.script, "w") as fh:
            fh.write(wifi_script())
        os.chmod(self.script, 0o755)
        bindir = os.path.join(self.d, "bin")
        os.mkdir(bindir)
        self.calls = os.path.join(self.d, "rfkill.calls")
        fake = os.path.join(bindir, "rfkill")
        with open(fake, "w") as fh:
            fh.write('#!/bin/sh\necho "$*" >> "%s"\n' % self.calls)
        os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)
        # A fake /sys/class/power_supply: the A5's charger + battery. The battery
        # says online=1 on purpose: it must never count as external power.
        self.supplies = os.path.join(self.d, "power_supply")
        self.supply("rt5033-charger", "USB", "0")
        self.supply("rt5033-battery", "Battery", "1")
        self.online = os.path.join(self.supplies, "rt5033-charger", "online")
        self.log = os.path.join(self.d, "wifi.log")
        self.env = dict(os.environ, PATH=bindir + ":/usr/bin:/bin",
                        BOOKOS_WIFI_SUPPLIES=self.supplies,
                        BOOKOS_WIFI_STATE=os.path.join(self.d, "gen"),
                        BOOKOS_WIFI_LOG=self.log,
                        BOOKOS_WIFI_OFF_DELAY=str(DELAY))

    def supply(self, name, typ, online):
        os.makedirs(os.path.join(self.supplies, name), exist_ok=True)
        for k, v in (("type", typ), ("online", online)):
            with open(os.path.join(self.supplies, name, k), "w") as fh:
                fh.write(v + "\n")

    def run_script(self):
        r = subprocess.run([self.script], env=self.env, timeout=5,
                           stdin=subprocess.DEVNULL, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def power(self, value):
        """The charger's online bit changes, and udev runs the script."""
        with open(self.online, "w") as fh:
            fh.write(value + "\n")
        self.run_script()

    def wait_for_block(self, timeout=5.0):
        """The off timer runs detached: poll for it (shell start-up time varies)."""
        end = time.monotonic() + timeout
        while time.monotonic() < end and "block wlan" not in self.rfkill():
            time.sleep(0.05)
        time.sleep(0.3)                          # a second (wrong) block would land by now

    def rfkill(self):
        try:
            return open(self.calls).read().split("\n")[:-1]
        except FileNotFoundError:
            return []

    def test_power_on_unblocks_at_once(self):
        self.power("1")
        self.assertEqual(self.rfkill(), ["unblock wlan"])

    def test_power_off_blocks_only_after_the_delay(self):
        self.power("0")
        self.assertEqual(self.rfkill(), [], "blocked before the delay")
        self.wait_for_block()
        self.assertEqual(self.rfkill(), ["block wlan"])

    def test_flicker_never_blocks(self):
        # Loose cable: off/on several times well inside the delay.
        self.power("1")
        for _ in range(3):
            self.power("0")
            time.sleep(DELAY / 8)
            self.power("1")
        time.sleep(DELAY + 1.5)
        self.assertNotIn("block wlan", self.rfkill())
        self.assertEqual(self.rfkill()[-1], "unblock wlan")

    def test_power_back_without_an_event_keeps_wifi(self):
        # The off timer re-reads the charger: if power is back, it leaves Wi-Fi on.
        self.power("0")
        with open(self.online, "w") as fh:
            fh.write("1\n")
        time.sleep(DELAY + 1.5)
        self.assertNotIn("block wlan", self.rfkill())

    def test_repeated_off_events_block_once(self):
        self.power("0")
        self.power("0")
        self.wait_for_block()
        self.assertEqual(self.rfkill(), ["block wlan"])

    def test_any_external_supply_counts(self):
        # "Power or USB": a laptop port may show up as its own supply (the UI's
        # plug icon already counts any non-battery supply; Wi-Fi uses the same test).
        self.supply("usb", "USB", "1")
        self.run_script()
        self.assertEqual(self.rfkill(), ["unblock wlan"])

    def test_battery_alone_is_not_power(self):
        self.run_script()                        # charger 0, battery online=1
        self.wait_for_block()
        self.assertEqual(self.rfkill(), ["block wlan"])

    def test_udev_rule_watches_every_external_supply(self):
        src = open(PHONE_HW).read()
        rule = re.search(r"^SUBSYSTEM==\"power_supply\".*$", src, re.M).group(0)
        self.assertNotIn("KERNEL==", rule)       # not only rt5033-charger
        # Battery capacity updates must not restart the 30 s off timer forever.
        self.assertIn('ATTR{type}!="Battery"', rule)

    def test_log_is_written(self):
        self.power("1")
        self.assertIn("wifi on", open(self.log).read())

    def test_log_survives_reboot_by_default(self):
        # /run is a tmpfs: the old log vanished on every reboot, with the evidence.
        src = wifi_script()
        self.assertIn("/var/log/bookos-wifi.log", src)
        self.assertNotIn("/run/bookos-wifi.log", src)


if __name__ == "__main__":
    unittest.main()
