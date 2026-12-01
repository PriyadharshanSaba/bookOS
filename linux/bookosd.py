#!/usr/bin/env python3
"""bookosd: the bookOS hardware layer. The one program that talks to hardware.

Runs as root (OpenRC service), outside the UI, and is never frozen. The UI
(cage + WebKit + bookos.py) asks it for things; it owns the devices.

Phase 1: the lock button. Hold Power >= 0.5 s:
    1. inhibit touch + the other keys  (the kernel closes them: the touch
       controller powers down, and stray presses can't queue up for later)
    2. freeze the UI cgroup            (cgroup v2 freezer: WebKit, bookos.py and
       its pollers stop completely: no timers, no wakeups)
    3. panel off                        (wlroots output off -> DRM disables the
       CRTC -> DSI panel off, MDSS power domain gated)
  then, once Power is released, EVIOCGRAB the Power key so only bookosd sees it.
  Any Power press wakes, in reverse order; the UI never sees that press.

Why not kernel suspend: this kernel has CONFIG_SUSPEND off (pmOS: "little
advantage" on MSM8916, wake-up trouble). s2idle would do 1-3 and let cpuidle
reach its deepest state, which cpuidle already does once nothing wakes the CPU.

Idle cost: a GLib main loop waiting on the Power key fd and D-Bus; the only
timer exists while Power is held, so bookosd itself causes zero wakeups.

Modem (phase 2a): bookosd listens to ModemManager's D-Bus signals (no polling).
An incoming call while asleep wakes the phone (the thawed UI shows the call
screen and rings). SMS do nothing while asleep (user's choice: "fetch on open"):
the modem still receives and stores them, the UI shows them after waking.

Screen (phase 3): while awake, the UI asks for "dim" (touchscreen off; the UI
draws a dark layer) or "blank" (panel + touchscreen + touch keys off: the call
guard, as there is no proximity sensor) over a datagram socket, /run/bookosd.sock
("<mode> <in-call 0|1>"). The UI owns the policy (timeouts, menus vs reader);
bookosd only does the hardware. During a call, holding Power doesn't lock:
freezing the UI would leave the hang-up button unreachable.
"""
import fcntl
import os
import pwd
import re
import signal
import socket
import struct
import subprocess
import sys
import time

KEY_POWER = 116
EV_KEY = 1
EVIOCGRAB = 0x40044590
EVENT = struct.Struct("llHHi")                  # struct input_event (64-bit: timeval = 2 longs)

POWER_KEY = "pm8941_pwrkey"
# Everything else that could wake/poke the UI while asleep.
TOUCH = "MELFAS MMS345 Touchscreen"
TOUCH_KEYS = "tm2-touchkey"                     # capacitive Menu / Back
INHIBIT = ("pm8941_resin", "GPIO Buttons", TOUCH, TOUCH_KEYS)
UI_ROOT = "/usr/local/bin/bookos-app"           # its whole process tree is "the UI"
UI_CGROUP = "/sys/fs/cgroup/bookos-ui"
UI_USER = "reader"
MARKER = "/run/bookosd.active"                  # bookos.py: present = bookosd owns the lock
SOCK = "/run/bookosd.sock"                      # UI -> bookosd: "<awake|dim|blank> <in-call 0|1>"


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


# ---------- the lock: pure state machine (tested in linux/tests) ----------
class Lock:
    """Feed it Power key events and time; it answers with actions.

    Actions: "sleep", "grab" (after the sleeping press is released),
    "wake", "ungrab" (after the waking press is released).
    """

    def __init__(self, long_press=0.5):
        self.long_press = long_press
        self.asleep = False
        self.down = False
        self.down_at = 0.0
        self.waking = False         # the press that woke us is still held
        self.spent = False          # the held press already did its job (slept, then a call woke us)
        self.in_call = False        # set by the UI: a hold doesn't lock during a call

    def deadline(self):
        if self.down and not self.asleep and not self.waking and not self.spent and not self.in_call:
            return self.down_at + self.long_press
        return None

    def external_wake(self):
        """Something other than Power wants the screen (an incoming call)."""
        if not self.asleep:
            return []
        self.asleep = False
        if self.down:               # the sleeping press is still held: not grabbed yet
            self.spent = True
            return ["wake"]
        return ["wake", "ungrab"]

    def key(self, value, now):
        if value == 2:              # autorepeat: the hold continues
            return []
        if value == 1:
            if self.down:
                return []
            self.down, self.down_at = True, now
            if self.asleep:
                self.asleep, self.waking = False, True
                return ["wake"]
            return []
        if not self.down:           # release we never saw pressed
            return []
        self.down = False
        if self.spent:
            self.spent = False
            return []
        if self.asleep:
            return ["grab"]
        if self.waking:
            self.waking = False
            return ["ungrab"]
        return []

    def tick(self, now):
        d = self.deadline()
        if d is not None and now >= d:
            self.asleep = True
            return ["sleep"]
        return []


class Screen:
    """The UI's screen requests while awake: "awake", "dim" (touch off) or
    "blank" (touch keys + panel off too). Answers with the hardware steps from
    the current mode; off in that order, on in reverse."""

    OFF = {"awake": [], "dim": ["touch-off"], "blank": ["touch-off", "keys-off", "panel-off"]}

    def __init__(self):
        self.mode = "awake"

    def request(self, mode, locked):
        if locked or mode not in self.OFF or mode == self.mode:
            return []
        have, want = self.OFF[self.mode], self.OFF[mode]
        undo = [a.replace("-off", "-on") for a in reversed(have) if a not in want]
        do = [a for a in want if a not in have]
        self.mode = mode
        return undo + do

    def after_wake(self):
        """The lock's wake turned panel and every input back on."""
        self.mode = "awake"


# ---------- hardware ----------
def input_devices():
    """name -> (sysfs input dir, /dev/input/eventN)."""
    out = {}
    base = "/sys/class/input"
    for d in sorted(os.listdir(base)):
        if not re.fullmatch(r"input\d+", d):
            continue
        try:
            with open(f"{base}/{d}/name") as fh:
                name = fh.read().strip()
        except OSError:
            continue
        ev = [e for e in os.listdir(f"{base}/{d}") if re.fullmatch(r"event\d+", e)]
        out[name] = (f"{base}/{d}", f"/dev/input/{ev[0]}" if ev else None)
    return out


def write(path, value):
    try:
        with open(path, "w") as fh:
            fh.write(value)
        return True
    except OSError as e:
        log(f"write {path}: {e}")
        return False


def inhibit(on, names=INHIBIT):
    devs = input_devices()
    for name in names:
        if name in devs:
            write(devs[name][0] + "/inhibited", "1" if on else "0")


def ui_pids():
    """bookos-app and every descendant (python3, WebKit processes, children)."""
    parent, roots = {}, []
    for p in os.listdir("/proc"):
        if not p.isdigit():
            continue
        try:
            with open(f"/proc/{p}/stat") as fh:
                st = fh.read()
            with open(f"/proc/{p}/cmdline", "rb") as fh:
                cmd = fh.read().split(b"\0")
        except OSError:
            continue
        parent[int(p)] = int(st[st.rindex(")") + 2:].split()[1])
        if len(cmd) > 1 and cmd[1].decode(errors="replace") == UI_ROOT:
            roots.append(int(p))
    tree = set(roots)
    grew = True
    while grew:
        grew = False
        for pid, pp in parent.items():
            if pp in tree and pid not in tree:
                tree.add(pid)
                grew = True
    return sorted(tree)


def freeze(on):
    os.makedirs(UI_CGROUP, exist_ok=True)
    if on:
        # Re-collect every time: bookos-app restarts the reader if it exits.
        # Children forked later inherit the cgroup.
        for pid in ui_pids():
            write(f"{UI_CGROUP}/cgroup.procs", str(pid))
    write(f"{UI_CGROUP}/cgroup.freeze", "1" if on else "0")
    want = "frozen 1" if on else "frozen 0"
    for _ in range(50):                         # freezing is async: confirm (<= 1 s)
        try:
            with open(f"{UI_CGROUP}/cgroup.events") as fh:
                if want in fh.read():
                    return True
        except OSError:
            return False
        time.sleep(0.02)
    log(f"freeze({on}): not confirmed")
    return False


def wlr_randr(*args):
    """wlr-randr as the session user, against cage's Wayland socket."""
    try:
        pw = pwd.getpwnam(UI_USER)
    except KeyError:
        return None
    env = {"XDG_RUNTIME_DIR": f"/tmp/xdg-{pw.pw_uid}", "WAYLAND_DISPLAY": "wayland-0",
           "PATH": "/usr/bin:/bin"}
    try:
        r = subprocess.run(["wlr-randr", *args], env=env, user=pw.pw_uid, group=pw.pw_gid,
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as e:
        log(f"wlr-randr {args}: {e}")
        return None
    if r.returncode != 0:
        log(f"wlr-randr {args}: {r.stderr.strip()}")
        return None
    return r.stdout


def display(on):
    out = wlr_randr()
    if not out:
        return False
    name = out.split(None, 1)[0]
    return wlr_randr("--output", name, "--on" if on else "--off") is not None


class Hardware:
    def __init__(self, power_fd):
        self.fd = power_fd

    def do(self, action):
        t = time.monotonic()
        if action == "sleep":
            inhibit(True)
            freeze(True)
            display(False)
        elif action == "wake":
            display(True)
            freeze(False)
            inhibit(False)
        elif action in ("touch-off", "touch-on"):
            inhibit(action == "touch-off", (TOUCH,))
        elif action in ("keys-off", "keys-on"):
            inhibit(action == "keys-off", (TOUCH_KEYS,))
        elif action in ("panel-off", "panel-on"):
            display(action == "panel-on")
        elif action in ("grab", "ungrab"):
            try:
                fcntl.ioctl(self.fd, EVIOCGRAB, 1 if action == "grab" else 0)
            except OSError as e:
                log(f"{action}: {e}")
        log(f"{action} ({(time.monotonic() - t) * 1000:.0f} ms)")

    def awake(self):
        """Known-good state: used at start and exit, so a crash never leaves the
        phone dark and frozen with no way back."""
        freeze(False)
        inhibit(False)
        display(True)


# ---------- modem: ModemManager signals (listen, never poll) ----------
MM = "org.freedesktop.ModemManager1"


def watch_modem(bus, on_call):
    """Subscribe by interface, not object path: the modem's path changes each
    time ModemManager re-probes it. Subscribing never D-Bus-activates
    ModemManager (unlike mmcli), so bookosd can't start it out of order."""
    from gi.repository import Gio
    bus.signal_subscribe(MM, MM + ".Modem.Voice", "CallAdded", None, None,
                         Gio.DBusSignalFlags.NONE,
                         lambda *a: on_call(a[5].unpack()[0]))


def call_direction(bus, path):
    """1 = incoming, 2 = outgoing (MMCallDirection); 0 if unknown."""
    from gi.repository import GLib
    try:
        v = bus.call_sync(MM, path, "org.freedesktop.DBus.Properties", "Get",
                          GLib.Variant("(ss)", (MM + ".Call", "Direction")),
                          GLib.VariantType("(v)"), 0, 3000, None)
        return v.unpack()[0]
    except GLib.Error as e:
        log(f"call {path}: {e.message}")
        return 0


def main():
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib

    dev = input_devices().get(POWER_KEY, (None, None))[1]
    if not dev:
        log(f"no {POWER_KEY} input device; nothing to do")
        return 1
    fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
    hw = Hardware(fd)
    lock = Lock()
    screen = Screen()
    hw.awake()
    loop = GLib.MainLoop()
    timer = [0]                                  # long-press timeout source id (0 = none)

    def run(actions):
        for a in actions:
            hw.do(a)
            if a == "wake":
                screen.after_wake()
        # (Re)arm the long-press timer only while Power is held: otherwise no timers at all.
        if timer[0]:
            GLib.source_remove(timer[0])
            timer[0] = 0
        d = lock.deadline()
        if d is not None:
            ms = max(0, int((d - time.monotonic()) * 1000) + 1)
            timer[0] = GLib.timeout_add(ms, on_tick)

    def on_tick():
        timer[0] = 0
        run(lock.tick(time.monotonic()))
        return False

    buf = [b""]

    def on_key(_fd, _cond):
        try:
            buf[0] += os.read(fd, EVENT.size * 16)
        except BlockingIOError:
            return True
        actions = []
        while len(buf[0]) >= EVENT.size:
            _, _, typ, code, value = EVENT.unpack_from(buf[0])
            buf[0] = buf[0][EVENT.size:]
            if typ == EV_KEY and code == KEY_POWER:
                actions += lock.key(value, time.monotonic())
        run(actions)
        return True

    def on_call(path):
        d = call_direction(bus, path)
        log(f"call added: {'incoming' if d == 1 else 'outgoing' if d == 2 else '?'}")
        if d == 1 and lock.asleep:
            run(lock.external_wake())            # the thawed UI shows the call screen + rings

    # UI requests: a datagram per change, no replies. Group reader may write.
    try:
        os.unlink(SOCK)
    except OSError:
        pass
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    sock.bind(SOCK)
    try:
        os.chown(SOCK, 0, pwd.getpwnam(UI_USER).pw_gid)
        os.chmod(SOCK, 0o660)
    except (KeyError, OSError) as e:
        log(f"{SOCK}: {e}")

    def on_request(_fd, _cond):
        try:
            words = sock.recv(64).decode(errors="replace").split()
        except OSError:
            return True
        if len(words) == 2:
            lock.in_call = words[1] == "1"
            acts = screen.request(words[0], locked=lock.asleep)
            if acts:
                log(f"screen {words[0]} (call {words[1]})")
            run(acts)
        return True

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
        watch_modem(bus, on_call)
    except GLib.Error as e:
        log(f"no system bus ({e.message}): lock works, modem wake disabled")

    def stop():
        hw.awake()
        for f in (MARKER, SOCK):
            try:
                os.unlink(f)
            except OSError:
                pass
        loop.quit()
        return False

    try:                                         # PyGObject >= 3.52 moved it to GLibUnix
        gi.require_version("GLibUnix", "2.0")
        from gi.repository import GLibUnix
        add_signal = GLibUnix.signal_add
    except (ImportError, ValueError):
        add_signal = GLib.unix_signal_add
    add_signal(GLib.PRIORITY_HIGH, signal.SIGTERM, stop)
    add_signal(GLib.PRIORITY_HIGH, signal.SIGINT, stop)
    GLib.io_add_watch(fd, GLib.PRIORITY_DEFAULT, GLib.IO_IN, on_key)
    GLib.io_add_watch(sock.fileno(), GLib.PRIORITY_DEFAULT, GLib.IO_IN, on_request)
    with open(MARKER, "w") as fh:
        fh.write(str(os.getpid()))
    log(f"bookosd up: lock on {dev} (hold Power {lock.long_press} s); modem: incoming calls wake; screen requests on {SOCK}")
    loop.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
