"""bookOS phone backend: basic voice calls through ModemManager (mmcli).

Optional module: bookos.py imports it if present; without a modem (QEMU,
Android) `status()` just reports {"available": false} and the UI shows no
Phone row.

  status()          cached snapshot: modem state, operator, signal, calls
  dial(number)      create + start an outgoing call
  answer(path)      accept an incoming call
  hangup(path)      hang up / decline
  contacts()        ~/Contacts.txt ("Name | number" per line)
  messages()        received SMS, newest first (at most MAX_SMS: FIFO, oldest
                    deleted automatically); delete_sms(path)

A watcher thread polls ModemManager every second (one cheap `mmcli` call when
idle), vibrates while a call rings in, and routes audio (UCM: Earpiece + Mic1;
q6voiced connects the voice stream in the DSP) when a call becomes active.
Voice over LTE is not supported by this stack: the modem falls back to 2G
(CSFB) for calls. Permissions: polkit rule for user "reader"
(/etc/polkit-1/rules.d/50-bookos-phone.rules), audio + input groups.
"""
import fcntl
import os
import re
import struct
import subprocess
import threading
import time

CARD = "samsung-a2015"          # ALSA card on the Galaxy A5 (UCM in soc-qcom-msm8916-ucm)
VIBRATOR = "pwm-vibrator"       # input force-feedback device
NUMBER_RE = re.compile(r"^\+?[0-9*#]{1,20}$")
SMS_PATH_RE = re.compile(r"/org/freedesktop/ModemManager1/SMS/\d+")
MAX_SMS = 5                     # message slots; older ones are deleted (FIFO)
SMS_RECEIVED, PDU_DELIVER = 3, 1   # MMSmsState / MMSmsPduType

_lock = threading.Lock()
_snap = {"available": False, "calls": []}
_sms = []                       # [{path, from, text, time}], newest first
_sms_props = {}                 # path -> props (cached; an SMS never changes once received)


def _mmcli(*args, timeout=10):
    try:
        r = subprocess.run(["mmcli", *args], capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout + r.stderr
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)


def _kv(text):
    """Parse `mmcli -K` output into {key: value}."""
    out = {}
    for line in text.splitlines():
        k, sep, v = line.partition(":")
        if sep:
            out[k.strip()] = v.strip()
    return out


def _calls():
    rc, out = _mmcli("-m", "any", "--voice-list-calls", "-K", timeout=5)
    if rc != 0:
        return []
    calls = []
    for path in re.findall(r"/org/freedesktop/ModemManager1/Call/\d+", out):
        rc, c = _mmcli("-o", path, "-K", timeout=5)
        if rc != 0:
            continue
        kv = _kv(c)
        calls.append({
            "path": path,
            "number": kv.get("call.properties.number", ""),
            "state": kv.get("call.properties.state", ""),
            "direction": kv.get("call.properties.direction", ""),
        })
    return calls


def _sms_get(path):
    """All properties of one SMS, straight from ModemManager over D-Bus (text
    can span lines, which mmcli's key/value output can't represent)."""
    from gi.repository import Gio, GLib
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    v = bus.call_sync("org.freedesktop.ModemManager1", path, "org.freedesktop.DBus.Properties",
                      "GetAll", GLib.Variant("(s)", ("org.freedesktop.ModemManager1.Sms",)),
                      GLib.VariantType("(a{sv})"), Gio.DBusCallFlags.NONE, 3000, None)
    return v.unpack()[0]


def _refresh_sms():
    """Update the message list; enforce MAX_SMS (FIFO). Returns new paths."""
    rc, out = _mmcli("-m", "any", "--messaging-list-sms", timeout=5)
    paths = set(SMS_PATH_RE.findall(out)) if rc == 0 else set()
    new = []
    for p in paths - set(_sms_props):
        try:
            _sms_props[p] = _sms_get(p)
            new.append(p)
        except Exception:      # still being received, or gone: try again next time
            pass
    for p in set(_sms_props) - paths:
        _sms_props.pop(p, None)
    got = sorted(((p, d) for p, d in _sms_props.items()
                  if d.get("State") == SMS_RECEIVED and d.get("PduType", PDU_DELIVER) == PDU_DELIVER),
                 key=lambda x: x[1].get("Timestamp", ""), reverse=True)
    for p, _ in got[MAX_SMS:]:                 # FIFO: drop the oldest beyond the slots
        if _mmcli("-m", "any", "--messaging-delete-sms=" + p)[0] == 0:
            _sms_props.pop(p, None)
    msgs = [{"path": p, "from": d.get("Number", ""), "text": d.get("Text", ""), "time": d.get("Timestamp", "")}
            for p, d in got[:MAX_SMS]]
    with _lock:
        _sms[:] = msgs
    return [p for p in new if p in {m["path"] for m in msgs}]


def _modem():
    rc, out = _mmcli("-m", "any", "-K", timeout=5)
    if rc != 0:
        return None
    kv = _kv(out)
    op = kv.get("modem.3gpp.operator-name", "--")
    return {
        "state": kv.get("modem.generic.state", ""),
        "operator": "" if op == "--" else re.sub(r"^IND\s+", "", op),
        "signal": int(kv.get("modem.generic.signal-quality.value", "0") or 0),
    }


# ---------- vibration (Linux force feedback, no extra tools) ----------
EV_FF, FF_RUMBLE = 0x15, 0x50
EVIOCSFF = 0x40304580                    # _IOW('E', 0x80, struct ff_effect), 48 bytes on 64-bit


def _vibrator_path():
    try:
        with open("/proc/bus/input/devices") as fh:
            blocks = fh.read().split("\n\n")
    except OSError:
        return None
    for b in blocks:
        if VIBRATOR in b:
            m = re.search(r"Handlers=.*?(event\d+)", b)
            if m:
                return "/dev/input/" + m.group(1)
    return None


class _Vibrator:
    def __init__(self):
        self.fd = None
        self.eid = None

    def _open(self, ms):
        path = _vibrator_path()
        if not path:
            return False
        try:
            self.fd = os.open(path, os.O_RDWR)
            eff = bytearray(48)
            struct.pack_into("<HhHHHHH", eff, 0, FF_RUMBLE, -1, 0, 0, 0, ms, 0)
            struct.pack_into("<HH", eff, 16, 0xC000, 0x8000)      # strong, weak magnitude
            fcntl.ioctl(self.fd, EVIOCSFF, eff)
            self.eid = struct.unpack_from("<h", eff, 2)[0]
            return True
        except OSError:
            self.fd = None
            return False

    def buzz(self, ms=700):
        if self.fd is None and not self._open(ms):
            return
        try:
            os.write(self.fd, struct.pack("<qqHHi", 0, 0, EV_FF, self.eid, 1))
        except OSError:
            pass


_vib = _Vibrator()


def _route_call_audio():
    # Earpiece + primary mic in the HiFi verb (the only one this UCM has);
    # q6voiced (root service) opens the voice stream when the call is active.
    subprocess.run(["alsaucm", "-c", CARD, "set", "_verb", "HiFi",
                    "set", "_enadev", "Earpiece", "set", "_enadev", "Mic1"],
                   capture_output=True, timeout=10)


def _watch():
    routed = set()
    last_ring = 0.0
    tick = 0
    modem = None
    first_sms = True
    while True:
        if tick % 10 == 0 or modem is None:          # modem info every ~10 s
            modem = _modem()
        tick += 1
        calls = _calls() if modem else []
        with _lock:
            _snap.clear()
            _snap.update({"available": modem is not None, "calls": calls, **(modem or {})})
        for c in calls:
            if c["direction"] == "incoming" and c["state"] == "ringing-in" and time.time() - last_ring > 2:
                _vib.buzz(700)
                last_ring = time.time()
            if c["state"] == "active" and c["path"] not in routed:
                _route_call_audio()
                routed.add(c["path"])
        routed &= {c["path"] for c in calls}
        if modem and tick % 5 == 1:               # messages every ~5 s
            try:
                fresh = _refresh_sms()
                if fresh and not first_sms:
                    _vib.buzz(300)                # a short buzz for a new message
                first_sms = False
            except Exception:
                pass
        time.sleep(1.0)


def start():
    if subprocess.run(["sh", "-c", "command -v mmcli"], capture_output=True).returncode != 0:
        return False
    threading.Thread(target=_watch, daemon=True).start()
    return True


def status():
    with _lock:
        return dict(_snap, calls=list(_snap.get("calls", [])))


def dial(number):
    number = (number or "").replace(" ", "")
    if not NUMBER_RE.match(number):
        return {"ok": False, "error": "invalid number"}
    rc, out = _mmcli("-m", "any", "--voice-create-call=number=" + number)
    m = re.search(r"/org/freedesktop/ModemManager1/Call/\d+", out)
    if rc != 0 or not m:
        return {"ok": False, "error": out.strip()[-200:]}
    rc, out = _mmcli("-o", m.group(0), "--start")
    return {"ok": rc == 0, "path": m.group(0), "error": "" if rc == 0 else out.strip()[-200:]}


def _call_action(path, flag):
    if not re.fullmatch(r"/org/freedesktop/ModemManager1/Call/\d+", path or ""):
        return {"ok": False, "error": "bad call path"}
    rc, out = _mmcli("-o", path, flag)
    return {"ok": rc == 0, "error": "" if rc == 0 else out.strip()[-200:]}


def answer(path):
    return _call_action(path, "--accept")


def hangup(path):
    return _call_action(path, "--hangup")


def messages():
    with _lock:
        return {"max": MAX_SMS, "messages": list(_sms)}


def delete_sms(path):
    if not SMS_PATH_RE.fullmatch(path or ""):
        return {"ok": False, "error": "bad message path"}
    rc, out = _mmcli("-m", "any", "--messaging-delete-sms=" + path)
    if rc == 0:
        _sms_props.pop(path, None)
        with _lock:
            _sms[:] = [m for m in _sms if m["path"] != path]
    return {"ok": rc == 0, "error": "" if rc == 0 else out.strip()[-200:]}


def contacts():
    out = []
    try:
        with open(os.path.expanduser("~/Contacts.txt"), encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "|" not in line:
                    continue
                name, number = [p.strip() for p in line.split("|", 1)]
                if name and NUMBER_RE.match(number.replace(" ", "")):
                    out.append({"name": name, "number": number.replace(" ", "")})
    except OSError:
        pass
    return out
