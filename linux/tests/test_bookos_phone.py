"""Tests for bookos_phone's pure helpers (no D-Bus, no modem).

Run on the Mac:  python3 -m unittest discover -s linux/tests
ModemManager sends integers over D-Bus (MMCallState, MMModemState, ...); the UI
expects the same strings mmcli printed, so these mappings are the contract.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import bookos_phone as P  # noqa: E402

RECEIVED, RECEIVING, DELIVER, SUBMIT = 3, 2, 1, 2


def sms(ts, state=RECEIVED, pdu=DELIVER, number="+911234567890", text="hi"):
    return {"State": state, "PduType": pdu, "Timestamp": ts, "Number": number, "Text": text}


class CallViewTest(unittest.TestCase):
    def test_incoming_ringing(self):
        v = P.call_view("/c/1", {"Number": "+919000000000", "State": 3, "Direction": 1})
        self.assertEqual(v, {"path": "/c/1", "number": "+919000000000",
                             "state": "ringing-in", "direction": "incoming"})

    def test_outgoing_states(self):
        self.assertEqual(P.call_view("/c", {"State": 1, "Direction": 2})["state"], "dialing")
        self.assertEqual(P.call_view("/c", {"State": 4, "Direction": 2})["state"], "active")
        self.assertEqual(P.call_view("/c", {"State": 7, "Direction": 2})["state"], "terminated")

    def test_missing_fields(self):
        v = P.call_view("/c", {})
        self.assertEqual((v["number"], v["state"], v["direction"]), ("", "unknown", "unknown"))


class ModemViewTest(unittest.TestCase):
    def test_registered(self):
        v = P.modem_view({"State": 8, "SignalQuality": (84, True)}, {"OperatorName": "IND airtel"})
        self.assertEqual(v, {"state": "registered", "operator": "airtel", "signal": 84})

    def test_no_operator(self):
        v = P.modem_view({"State": 7, "SignalQuality": (0, False)}, {"OperatorName": ""})
        self.assertEqual((v["state"], v["operator"]), ("searching", ""))

    def test_failed_state(self):
        self.assertEqual(P.modem_view({"State": -1}, {})["state"], "failed")


class FifoTest(unittest.TestCase):
    def test_keeps_newest_and_deletes_beyond_max(self):
        props = {f"/s/{i}": sms(f"2026-12-01T10:0{i}:00+05:30") for i in range(7)}
        shown, delete = P.fifo(props, 5)
        self.assertEqual([m["path"] for m in shown], ["/s/6", "/s/5", "/s/4", "/s/3", "/s/2"])
        self.assertEqual(sorted(delete), ["/s/0", "/s/1"])

    def test_ignores_incomplete_and_sent(self):
        props = {"/s/a": sms("2026-12-01T10:00:00+05:30", state=RECEIVING),
                 "/s/b": sms("2026-12-01T10:01:00+05:30", pdu=SUBMIT),
                 "/s/c": sms("2026-12-01T10:02:00+05:30", text="hello")}
        shown, delete = P.fifo(props, 5)
        self.assertEqual(shown, [{"path": "/s/c", "from": "+911234567890", "text": "hello",
                                  "time": "2026-12-01T10:02:00+05:30"}])
        self.assertEqual(delete, [])        # never delete what isn't complete or isn't ours to count


if __name__ == "__main__":
    unittest.main()
