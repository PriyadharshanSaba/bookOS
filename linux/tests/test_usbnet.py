"""Tests for bookos-usbnet (written by linux/phone-hw.sh): USB networking survives a replug.

Why: the boot-time safety net (local.d) configured usb0 once. After a cable swap
the phone enumerated on the Mac but never answered ARP on 172.16.42.1, and
nothing re-ran the fallback until a reboot. Now a udev rule (cable plug =
power_supply event, or usb0 re-created) re-checks usb0 every time.

The script is pulled out of phone-hw.sh's heredoc and run against fake `ip`,
`unudhcpd`, `pkill`, `nmcli`, so this runs on the Mac.

Run on the Mac:  python3 -m unittest discover -s linux/tests
"""
import os
import re
import subprocess
import tempfile
import time
import unittest

HERE = os.path.dirname(__file__)
PHONE_HW = os.path.join(HERE, "..", "phone-hw.sh")
PROVISION = os.path.join(HERE, "..", "provision.sh")
WAIT = 1                                         # seconds; production default is 20

GOOD = ("5: usb0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP\n"
        "    inet 172.16.42.1/16 brd 172.16.255.255 scope global usb0\n")
DOWN = ("5: usb0: <BROADCAST,MULTICAST> mtu 1500 qdisc fq_codel state DOWN\n"
        "    inet 172.16.42.1/16 brd 172.16.255.255 scope global usb0\n")
BARE = "5: usb0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP\n"


def heredoc(path, target):
    src = open(path).read()
    m = re.search(r"cat > %s <<'EOF'\n(.*?)\nEOF\n" % re.escape(target), src, re.S)
    assert m, "%s heredoc not found in %s" % (target, path)
    return m.group(1) + "\n"


class UsbnetTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.script = os.path.join(self.d, "bookos-usbnet")
        with open(self.script, "w") as fh:
            fh.write(heredoc(PHONE_HW, "/usr/local/sbin/bookos-usbnet"))
        os.chmod(self.script, 0o755)
        bindir = os.path.join(self.d, "bin")
        os.mkdir(bindir)
        self.calls = os.path.join(self.d, "calls")
        self.state = os.path.join(self.d, "usb0.state")   # what `ip addr show usb0` prints
        self.set_usb0(BARE)
        # `ip ... show ...` prints the fake state; anything else is recorded.
        self.fake(bindir, "ip",
                  'case "$*" in *show*) cat "%s";; *) echo "ip $*" >> "%s";; esac' % (self.state, self.calls))
        for tool in ("unudhcpd", "pkill", "nmcli"):
            self.fake(bindir, tool, 'echo "%s $*" >> "%s"' % (tool, self.calls))
        self.log = os.path.join(self.d, "usbnet.log")
        self.env = dict(os.environ, PATH=bindir + ":/usr/bin:/bin",
                        BOOKOS_USBNET_STATE=os.path.join(self.d, "gen"),
                        BOOKOS_USBNET_LOG=self.log,
                        BOOKOS_USBNET_WAIT=str(WAIT))

    def fake(self, bindir, name, body):
        p = os.path.join(bindir, name)
        with open(p, "w") as fh:
            fh.write("#!/bin/sh\n%s\n" % body)
        os.chmod(p, 0o755)

    def set_usb0(self, text):
        with open(self.state, "w") as fh:
            fh.write(text)

    def run_script(self, *args):
        subprocess.run([self.script, *args], env=self.env, check=True, timeout=10)

    def recorded(self):
        try:
            return open(self.calls).read().splitlines()
        except FileNotFoundError:
            return []

    def fixed(self):
        return [c for c in self.recorded() if c.startswith("ip addr add")]

    def settle(self, extra=0.0):
        """Long enough for a check to finish (sh + fakes are slow on macOS)."""
        time.sleep(WAIT + 2.0 + extra)

    def until_fixed(self, timeout=8):
        """Wait for the fallback's last log line, so slow machines don't flake."""
        end = time.time() + timeout
        while time.time() < end:
            # unudhcpd is started detached, so it may land just after the log line
            if (os.path.exists(self.log) and "fallback applied" in open(self.log).read()
                    and any(c.startswith("unudhcpd -i") for c in self.recorded())):
                return
            time.sleep(0.05)
        self.fail("fallback never ran: %r" % self.recorded())

    # ---- the udev path: one event -> a detached check -> fallback only if needed

    def test_udev_returns_at_once(self):
        t = time.time()
        self.run_script()
        self.assertLess(time.time() - t, 0.5, "udev must not wait on the check")

    def test_configured_usb0_is_left_alone(self):
        self.set_usb0(GOOD)
        self.run_script()
        self.settle()
        self.assertEqual(self.fixed(), [])
        self.assertNotIn("unudhcpd", " ".join(self.recorded()))

    def test_unconfigured_usb0_gets_fallback(self):
        self.run_script()
        self.until_fixed()
        calls = self.recorded()
        self.assertIn("ip link set usb0 up", calls)
        self.assertEqual(self.fixed(), ["ip addr add 172.16.42.1/16 dev usb0"])
        # a stale unudhcpd (bound to the old usb0) is replaced, then restarted on usb0
        self.assertIn("pkill -x unudhcpd", calls)
        self.assertIn("unudhcpd -i usb0 -s 172.16.42.1 -c 172.16.42.2", calls)
        self.assertLess(calls.index("pkill -x unudhcpd"),
                        calls.index("unudhcpd -i usb0 -s 172.16.42.1 -c 172.16.42.2"))

    def test_address_on_a_down_link_still_gets_fallback(self):
        self.set_usb0(DOWN)
        self.run_script()
        self.until_fixed()
        self.assertIn("ip link set usb0 up", self.recorded())

    def test_networkmanager_catching_up_cancels_fallback(self):
        self.run_script()
        time.sleep(WAIT / 3)
        self.set_usb0(GOOD)
        self.settle()
        self.assertEqual(self.fixed(), [])

    def test_flickering_cable_fixes_once(self):
        for _ in range(4):
            self.run_script()
            time.sleep(0.1)
        self.settle(0.4)
        self.assertEqual(len(self.fixed()), 1, self.recorded())

    def test_fallback_logs_why(self):
        self.run_script()
        self.until_fixed()
        log = open(self.log).read()
        self.assertIn("usb0 not configured", log)
        self.assertIn("nmcli device show usb0", " ".join(self.recorded()))

    # ---- --fix: the boot hook's fallback, applied now

    def test_fix_applies_now(self):
        self.run_script("--fix")
        self.assertEqual(self.fixed(), ["ip addr add 172.16.42.1/16 dev usb0"])

    # ---- wiring

    def test_udev_rule_covers_cable_plug_and_usb0_recreated(self):
        rule = heredoc(PHONE_HW, "/etc/udev/rules.d/91-bookos-usbnet.rules")
        self.assertRegex(rule, r'SUBSYSTEM=="power_supply".*ATTR\{type\}!="Battery".*RUN\+="/usr/local/sbin/bookos-usbnet"')
        self.assertRegex(rule, r'SUBSYSTEM=="net".*KERNEL=="usb0".*ACTION=="add".*RUN\+="/usr/local/sbin/bookos-usbnet"')

    def test_boot_hook_uses_the_same_fallback(self):
        boot = heredoc(PROVISION, "/etc/local.d/bookos-usbnet.start")
        self.assertIn("/usr/local/sbin/bookos-usbnet --fix", boot)
        self.assertNotIn("unudhcpd -i", boot)


if __name__ == "__main__":
    unittest.main()
