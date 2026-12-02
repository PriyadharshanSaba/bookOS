"""bookOS Notes AC4 (transcribe) and AC5 (robustness) for the note worker.

The transcriber and the embedder are injected: real WAV files, a real SQLite
store, but no whisper/llama binaries needed on the Mac.
Run on the Mac:  python3 -m unittest discover -s linux/tests
"""
import array
import datetime as dt
import os
import sys
import tempfile
import unittest
import wave

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

NOW = dt.datetime(2026, 12, 1, 9, 0).timestamp()
T0 = int(NOW) - 600          # clip names are the epoch second recording started


def name(offset=0):
    return "%d.wav" % (T0 + offset)


def make_wav(path, peak=700, n=16000):
    smp = array.array("h", ((peak if i % 2 else -peak) for i in range(n)))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(smp.tobytes())


def peak_of(path):
    with wave.open(path, "rb") as w:
        return max(abs(x) for x in array.array("h", w.readframes(w.getnframes())))


def fake_embed(texts):
    return [[1.0, 0.0, 0.0] for _ in texts]


class Base(unittest.TestCase):
    def setUp(self):
        from notes_store import Store
        self.dir = tempfile.TemporaryDirectory()
        self.inbox = os.path.join(self.dir.name, "inbox")
        os.makedirs(self.inbox)
        self.store = Store(os.path.join(self.dir.name, "notes.db"))
        self.heard = {}

    def tearDown(self):
        self.store.close()
        self.dir.cleanup()

    def worker(self, transcribe=None, store=None):
        from notes_worker import Worker
        return Worker(self.inbox, store or self.store,
                      transcribe=transcribe or (lambda wav: self.heard[os.path.basename(wav)]),
                      embed=fake_embed, now=lambda: NOW)

    def clip(self, name, text):
        p = os.path.join(self.inbox, name)
        make_wav(p)
        self.heard[name] = text
        return p

    def notes(self, view):
        return self.store.list(view, today=dt.date(2026, 12, 1))


class TranscribeTest(Base):
    def test_normalise_raises_quiet_audio_to_70_percent(self):
        from notes_worker import normalise
        src, dst = os.path.join(self.dir.name, "q.wav"), os.path.join(self.dir.name, "n.wav")
        make_wav(src, peak=700)
        normalise(src, dst)
        self.assertAlmostEqual(peak_of(dst), int(0.7 * 32767), delta=40)

    def test_whisper_command_uses_base_en_vad_and_vocab(self):
        from notes_worker import whisper_command
        cmd = whisper_command("/tmp/x.wav", "/usr/share/bookos/models")
        self.assertEqual(cmd[0], "whisper-cli")
        self.assertIn("--vad", cmd)
        self.assertIn("/usr/share/bookos/models/ggml-base.en-q5_1.bin", cmd)
        self.assertIn("/usr/share/bookos/models/ggml-silero-v6.2.0.bin", cmd[cmd.index("-vm") + 1])
        self.assertTrue(cmd[cmd.index("--prompt") + 1].strip())
        self.assertIn("/tmp/x.wav", cmd)

    def test_silence_makes_no_note_and_deletes_the_clip(self):
        p = self.clip(name(), "   ")
        self.worker().process(p)
        self.assertFalse(os.path.exists(p))
        self.assertEqual(self.notes("unsorted") + self.notes("todo"), [])

    def test_speech_becomes_a_filed_note(self):
        p = self.clip(name(), "Paid two hundred and fifty rupees for the auto.")
        self.worker().process(p)
        self.assertFalse(os.path.exists(p))
        [n] = self.notes("expense")
        self.assertEqual((n["amount"], n["sorted_by"]), (250, "rule"))
        self.assertIn("rupees", n["text"])

    def test_todo_gets_its_due_date(self):
        p = self.clip(name(), "Remind me to renew the bike insurance before the fifteenth.")
        self.worker().process(p)
        [n] = self.notes("todo")
        self.assertEqual(n["due"], "2026-12-15")


class RecoveryTest(Base):
    def test_transcription_failure_keeps_the_clip(self):
        p = self.clip(name(), "x")

        def boom(_wav):
            raise RuntimeError("whisper crashed")
        self.worker(transcribe=boom).process(p)
        self.assertTrue(os.path.exists(p))
        self.assertEqual(self.notes("unsorted"), [])

    def test_store_failure_keeps_the_clip(self):
        p = self.clip(name(), "Paid two hundred rupees for the auto.")

        class BrokenStore:
            def memory(self):
                return []

            def add(self, *a, **k):
                raise OSError("disk full")
        self.worker(store=BrokenStore()).process(p)
        self.assertTrue(os.path.exists(p))

    def test_leftover_clips_are_processed_on_start_in_order(self):
        self.clip(name(100), "Kavya likes filter coffee with less sugar.")
        self.clip(name(), "Paid two hundred rupees for the auto.")
        with open(os.path.join(self.inbox, name(200) + ".part"), "wb") as fh:
            fh.write(b"still recording")
        done = self.worker().run_pending()
        self.assertEqual(done, [name(), name(100)])
        self.assertEqual(sorted(os.listdir(self.inbox)), [name(200) + ".part"])
        self.assertEqual(len(self.notes("expense")), 1)
        self.assertEqual(len(self.notes("person")), 1)


if __name__ == "__main__":
    unittest.main()
