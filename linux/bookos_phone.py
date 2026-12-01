"""bookOS phone backend: voice calls and SMS through ModemManager, over D-Bus.

Optional module: bookos.py imports it if present; without a modem (QEMU,
Android) `status()` just reports {"available": false} and the UI shows no
Phone row.

  status()          snapshot: modem state, operator, signal, calls
  dial(number)      create + start an outgoing call
  answer(path)      accept an incoming call
  hangup(path)      hang up / decline
  contacts()        ~/Contacts.txt ("Name | number" per line)
  messages()        received SMS, newest first (at most MAX_SMS: FIFO, oldest
                    deleted automatically); delete_sms(path)
  set_notify(fn)    fn() runs on the GTK main loop after any change (bookos.py
                    uses it to tell the page: no polling from the UI either)

Event-driven, no polling (it used to run mmcli every second plus once per call
object: ~15 % CPU idle). Everything arrives as ModemManager D-Bus signals on
GTK's main loop: CallAdded/CallDeleted, Call.StateChanged, Messaging.Added/
Deleted, PropertiesChanged (signal, operator, SMS state), and the
ObjectManager/NameOwnerChanged signals that say when the modem (re)appears.
We never call ModemManager before its name is on the bus: any call would
D-Bus-activate it, possibly before the SIM is selected (sim-missing).

Ended calls are deleted from ModemManager after ENDED_KEEP_S (the UI shows
"Call ended" meanwhile); old ones are deleted when the modem is found.
Incoming ringing vibrates every 2 s; an active call routes audio (UCM:
Earpiece + Mic1; q6voiced connects the voice stream in the DSP). Voice over
LTE is not supported by this stack: calls fall back to 2G (CSFB).
Permissions: polkit rule for user "reader" (/etc/polkit-1/rules.d/
50-bookos-phone.rules), audio + input groups.
"""
import fcntl
import os
import re
import struct
import subprocess
import threading

CARD = "samsung-a2015"          # ALSA card on the Galaxy A5 (UCM in soc-qcom-msm8916-ucm)
VIBRATOR = "pwm-vibrator"       # input force-feedback device
NUMBER_RE = re.compile(r"^\+?[0-9*#]{1,20}$")
SMS_PATH_RE = re.compile(r"/org/freedesktop/ModemManager1/SMS/\d+")
CALL_PATH_RE = re.compile(r"/org/freedesktop/ModemManager1/Call/\d+")
MAX_SMS = 5                     # message slots; older ones are deleted (FIFO)
SMS_RECEIVED, PDU_DELIVER = 3, 1   # MMSmsState / MMSmsPduType
ENDED_KEEP_S = 3

MM = "org.freedesktop.ModemManager1"
MM_PATH = "/org/freedesktop/ModemManager1"
I_MODEM, I_3GPP, I_VOICE, I_MSG = MM + ".Modem", MM + ".Modem.Modem3gpp", MM + ".Modem.Voice", MM + ".Modem.Messaging"
I_CALL, I_SMS = MM + ".Call", MM + ".Sms"

CALL_STATES = {0: "unknown", 1: "dialing", 2: "ringing-out", 3: "ringing-in", 4: "active",
               5: "held", 6: "waiting", 7: "terminated"}
DIRECTIONS = {0: "unknown", 1: "incoming", 2: "outgoing"}
MODEM_STATES = {-1: "failed", 0: "unknown", 1: "initializing", 2: "locked", 3: "disabled",
                4: "disabling", 5: "enabling", 6: "enabled", 7: "searching", 8: "registered",
                9: "disconnecting", 10: "connecting", 11: "connected"}


# ---------- pure helpers (tested in linux/tests) ----------
def call_view(path, props):
    return {"path": path, "number": props.get("Number", ""),
            "state": CALL_STATES.get(props.get("State", 0), "unknown"),
            "direction": DIRECTIONS.get(props.get("Direction", 0), "unknown")}


def modem_view(modem, g3pp):
    op = g3pp.get("OperatorName", "") or ""
    return {"state": MODEM_STATES.get(modem.get("State", 0), "unknown"),
            "operator": "" if op == "--" else re.sub(r"^IND\s+", "", op),
            "signal": int((modem.get("SignalQuality") or (0, False))[0])}


def fifo(sms_props, max_sms):
    """(messages to show, newest first; paths to delete beyond max_sms).
    Only complete, received messages count: never delete a half-received one."""
    got = sorted(((p, d) for p, d in sms_props.items()
                  if d.get("State") == SMS_RECEIVED and d.get("PduType", PDU_DELIVER) == PDU_DELIVER),
                 key=lambda x: x[1].get("Timestamp", ""), reverse=True)
    shown = [{"path": p, "from": d.get("Number", ""), "text": d.get("Text", ""), "time": d.get("Timestamp", "")}
             for p, d in got[:max_sms]]
    return shown, [p for p, _ in got[max_sms:]]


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



# ---------- state (signal callbacks run on GTK's main loop; HTTP threads read) ----------
_lock = threading.Lock()
_modem = None                    # current modem object path (changes on every re-probe)
_info = {}                       # modem_view() of the current modem
_calls = {}                      # path -> call_view()
_sms_props = {}                  # path -> Sms properties
_sms = []                        # fifo() shown list
_routed = set()                  # calls whose audio is routed
_ring = [0]                      # ring timer source id
_bus = [None]
_notify = [None]


def _G():
    from gi.repository import Gio, GLib
    return Gio, GLib


def _changed():
    if _notify[0]:
        _notify[0]()


def _get_all(path, iface):
    Gio, GLib = _G()
    v = _bus[0].call_sync(MM, path, "org.freedesktop.DBus.Properties", "GetAll",
                          GLib.Variant("(s)", (iface,)), GLib.VariantType("(a{sv})"),
                          Gio.DBusCallFlags.NO_AUTO_START, 3000, None)
    return v.unpack()[0]


def _call(path, iface, method, args=None, reply=None, timeout=10000):
    """Synchronous method call; returns the unpacked reply tuple or raises GLib.Error."""
    Gio, GLib = _G()
    v = _bus[0].call_sync(MM, path, iface, method, args,
                          GLib.VariantType(reply) if reply else None,
                          Gio.DBusCallFlags.NO_AUTO_START, timeout, None)
    return v.unpack() if v is not None else ()


def _call_async(path, iface, method, args):
    """Fire-and-forget from the main loop (never block GTK on the modem)."""
    Gio, _ = _G()
    _bus[0].call(MM, path, iface, method, args, None, Gio.DBusCallFlags.NO_AUTO_START, 10000, None, None)


# ---------- modem discovery ----------
def _reset():
    global _modem
    with _lock:
        _modem = None
        _info.clear()
        _calls.clear()
        _sms_props.clear()
        _sms[:] = []
    _ringing(False)
    _changed()


def _discover():
    """Find the modem and load its state. Only called when ModemManager owns its
    bus name, and with NO_AUTO_START, so it can never activate ModemManager."""
    global _modem
    try:
        (objs,) = _call(MM_PATH, "org.freedesktop.DBus.ObjectManager", "GetManagedObjects",
                        reply="(a{oa{sa{sv}}})")
    except Exception:
        return
    path = next((p for p, ifs in objs.items() if I_MODEM in ifs), None)
    if path is None:
        return _reset()
    ifs = objs[path]
    with _lock:
        _modem = path
        _info.clear()
        _info.update(modem_view(ifs.get(I_MODEM, {}), ifs.get(I_3GPP, {})))
    _load_calls(cleanup=True)
    _load_sms_all()
    _changed()


def _refresh_info():
    if not _modem:
        return
    try:
        v = modem_view(_get_all(_modem, I_MODEM), _get_all(_modem, I_3GPP))
    except Exception:
        return
    with _lock:
        _info.update(v)
    _changed()


# ---------- calls ----------
def _load_calls(cleanup=False):
    try:
        (paths,) = _call(_modem, I_VOICE, "ListCalls", reply="(ao)")
    except Exception:
        return
    for p in paths:
        try:
            v = call_view(p, _get_all(p, I_CALL))
        except Exception:
            continue
        if cleanup and v["state"] == "terminated":
            _call_async(_modem, I_VOICE, "DeleteCall", _G()[1].Variant("(o)", (p,)))   # leftovers
            continue
        _update_call(v)


def _update_call(v):
    Gio, GLib = _G()
    p = v["path"]
    with _lock:
        _calls[p] = v
    if v["state"] == "active" and p not in _routed:
        _route_call_audio()
        _routed.add(p)
    if v["state"] == "terminated":
        _routed.discard(p)
        modem = _modem

        def forget():
            with _lock:
                _calls.pop(p, None)
            if modem:
                _call_async(modem, I_VOICE, "DeleteCall", GLib.Variant("(o)", (p,)))
            _changed()
            return False
        GLib.timeout_add_seconds(ENDED_KEEP_S, forget)
    _ringing(any(c["state"] == "ringing-in" and c["direction"] == "incoming" for c in _calls.values()))
    _changed()


def _ringing(on):
    _, GLib = _G()
    if on and not _ring[0]:
        _vib.buzz(700)
        _ring[0] = GLib.timeout_add_seconds(2, lambda: (_vib.buzz(700), True)[1])
    elif not on and _ring[0]:
        GLib.source_remove(_ring[0])
        _ring[0] = 0


def _call_added(path):
    try:
        _update_call(call_view(path, _get_all(path, I_CALL)))
    except Exception:
        pass


def _call_deleted(path):
    with _lock:
        _calls.pop(path, None)
    _ringing(any(c["state"] == "ringing-in" for c in _calls.values()))
    _changed()


# ---------- SMS ----------
def _load_sms_all():
    try:
        (paths,) = _call(_modem, I_MSG, "List", reply="(ao)")
    except Exception:
        return
    for p in paths:
        try:
            _sms_props[p] = _get_all(p, I_SMS)
        except Exception:
            pass
    _apply_fifo()


def _apply_fifo():
    _, GLib = _G()
    shown, delete = fifo(_sms_props, MAX_SMS)
    for p in delete:                              # FIFO: drop the oldest beyond the slots
        _sms_props.pop(p, None)
        if _modem:
            _call_async(_modem, I_MSG, "Delete", GLib.Variant("(o)", (p,)))
    with _lock:
        _sms[:] = shown
    _changed()


def _sms_update(path, buzz_if_new):
    was = path in {m["path"] for m in _sms}
    try:
        _sms_props[path] = _get_all(path, I_SMS)
    except Exception:
        return
    _apply_fifo()
    if buzz_if_new and not was and path in {m["path"] for m in _sms}:
        _vib.buzz(300)                            # a short buzz for a new message


# ---------- signals ----------
def _on_signal(_conn, _sender, path, iface, name, params):
    args = params.unpack()
    if iface == "org.freedesktop.DBus" and name == "NameOwnerChanged":
        if args[0] == MM:
            _discover() if args[2] else _reset()
    elif iface == "org.freedesktop.DBus.ObjectManager":
        if "/Modem/" in args[0]:
            _discover()                           # a modem appeared/vanished (re-probe)
    elif iface == I_VOICE:
        (_call_added if name == "CallAdded" else _call_deleted)(args[0])
    elif iface == I_CALL and name == "StateChanged":
        with _lock:
            known = path in _calls
        if known:
            _call_added(path)                     # re-read: number can arrive late too
    elif iface == I_MSG:
        if name == "Added":
            _sms_update(args[0], buzz_if_new=bool(args[1]))
        elif name == "Deleted":
            _sms_props.pop(args[0], None)
            _apply_fifo()
    elif name == "PropertiesChanged":
        changed_iface = args[0]
        if changed_iface in (I_MODEM, I_3GPP) and path == _modem:
            _refresh_info()
        elif changed_iface == I_SMS and path in _sms_props:
            _sms_update(path, buzz_if_new=True)   # a multi-part SMS just completed


def start():
    """Subscribe to ModemManager's signals on the default main context (bookos.py
    calls this before Gtk.main). Returns False without a system bus."""
    Gio, GLib = _G()
    try:
        _bus[0] = bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
    except GLib.Error:
        return False
    sub = lambda sender, iface, member, path=None, arg0=None: bus.signal_subscribe(  # noqa: E731
        sender, iface, member, path, arg0, Gio.DBusSignalFlags.NONE, _on_signal)
    sub("org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged", arg0=MM)
    sub(MM, "org.freedesktop.DBus.ObjectManager", None, MM_PATH)
    sub(MM, I_VOICE, None)
    sub(MM, I_CALL, "StateChanged")
    sub(MM, I_MSG, None)
    sub(MM, "org.freedesktop.DBus.Properties", "PropertiesChanged")
    try:
        (has,) = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                               "NameHasOwner", GLib.Variant("(s)", (MM,)), GLib.VariantType("(b)"),
                               Gio.DBusCallFlags.NONE, 3000, None).unpack()
    except GLib.Error:
        has = False
    if has:
        _discover()
    return True


def set_notify(fn):
    _notify[0] = fn


# ---------- API (HTTP threads) ----------
def _err(e):
    return getattr(e, "message", str(e))[-200:]


def status():
    with _lock:
        return {"available": _modem is not None, **_info, "calls": list(_calls.values())}


def dial(number):
    _, GLib = _G()
    number = (number or "").replace(" ", "")
    if not NUMBER_RE.match(number):
        return {"ok": False, "error": "invalid number"}
    if not _modem:
        return {"ok": False, "error": "no modem"}
    try:
        (path,) = _call(_modem, I_VOICE, "CreateCall",
                        GLib.Variant("(a{sv})", ({"number": GLib.Variant("s", number)},)), reply="(o)")
        _call(path, I_CALL, "Start")
    except Exception as e:
        return {"ok": False, "error": _err(e)}
    return {"ok": True, "path": path, "error": ""}


def _call_action(path, method):
    if not CALL_PATH_RE.fullmatch(path or ""):
        return {"ok": False, "error": "bad call path"}
    try:
        _call(path, I_CALL, method)
    except Exception as e:
        return {"ok": False, "error": _err(e)}
    return {"ok": True, "error": ""}


def answer(path):
    return _call_action(path, "Accept")


def hangup(path):
    return _call_action(path, "Hangup")


def messages():
    with _lock:
        return {"max": MAX_SMS, "messages": list(_sms)}


def delete_sms(path):
    _, GLib = _G()
    if not SMS_PATH_RE.fullmatch(path or "") or not _modem:
        return {"ok": False, "error": "bad message path"}
    try:
        _call(_modem, I_MSG, "Delete", GLib.Variant("(o)", (path,)))
    except Exception as e:
        return {"ok": False, "error": _err(e)}
    with _lock:
        _sms[:] = [m for m in _sms if m["path"] != path]
    return {"ok": True, "error": ""}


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
