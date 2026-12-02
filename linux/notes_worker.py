#!/usr/bin/env python3
"""bookOS Notes worker: inbox WAVs -> filed notes. Runs as OpenRC service
bookos-notes (user reader, low priority), outside the UI cgroup, so it keeps
working while the phone is locked.

Per clip (named <epoch second recording started>.wav by bookosd):
  1. software gain to 70% full scale   (the A5 mic records quietly; Silero VAD misses quiet speech)
  2. whisper-cli base.en + Silero VAD + vocabulary prompt  -> text  (no speech -> clip deleted)
  3. notes_sort: rules first, else nearest past notes (bge-small embeddings)
  4. notes_extract: rupees for expenses, due date for todos
  5. one row in notes.db; only then is the clip deleted (a crash keeps it for retry)

bookosd pokes WAKE_SOCK after each clip; the worker also rescans every
RESCAN_S, so a clip that failed (or arrived while it was down) is retried.
"""
import array
import datetime as dt
import os
import socket
import subprocess
import sys
import tempfile
import time
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import notes_extract  # noqa: E402
import notes_sort  # noqa: E402
from notes_store import Store  # noqa: E402

MODELS = os.environ.get("BOOKOS_MODELS", "/usr/share/bookos/models")
WHISPER_MODEL = "ggml-base.en-q5_1.bin"
VAD_MODEL = "ggml-silero-v6.2.0.bin"
EMBED_MODEL = "bge-small-en-v1.5-q8_0.gguf"
INBOX = os.environ.get("BOOKOS_NOTES_INBOX", "/var/lib/bookos/notes/inbox")
DB = os.environ.get("BOOKOS_NOTES_DB", os.path.expanduser("~/.local/share/bookos/notes.db"))
BUILD_TIME_FILE = "/etc/bookos/build-time"
WAKE_SOCK = os.path.join(os.path.dirname(INBOX), "worker.sock")
RESCAN_S = 600
MIN_SIM = 0.5            # below this, no past note is similar enough: "unsorted", never a guess
# Words whisper can't know; as an initial prompt they bias the decoder towards them.
VOCAB = "Koramangala, Toodex, bookOS, Paisa, Meera, Iyer, Suresh, GST, CA, masala dosa, rupees."


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def normalise(src, dst, target=0.7):
    """Copy src to dst with its peak raised (or lowered) to `target` of full scale."""
    with wave.open(src, "rb") as w:
        params, frames = w.getparams(), w.readframes(w.getnframes())
    smp = array.array("h", frames)
    peak = max(max(smp, default=0), -min(smp, default=0)) or 1
    g = target * 32767 / peak
    out = array.array("h", [max(-32768, min(32767, int(x * g))) for x in smp])
    with wave.open(dst, "wb") as w:
        w.setparams(params)
        w.writeframes(out.tobytes())
    return g


def whisper_command(wav, models=MODELS):
    return ["whisper-cli", "-m", os.path.join(models, WHISPER_MODEL), "-f", wav, "-l", "en",
            "-t", "4", "-nt", "-np", "--vad", "-vm", os.path.join(models, VAD_MODEL),
            "--prompt", VOCAB]


def whisper_transcribe(wav):
    with tempfile.TemporaryDirectory() as d:
        loud = os.path.join(d, "loud.wav")
        normalise(wav, loud)
        p = subprocess.run(whisper_command(loud), capture_output=True, text=True, timeout=900)
    if p.returncode:
        raise RuntimeError("whisper-cli exit %d: %s" % (p.returncode, p.stderr[-300:]))
    return " ".join(p.stdout.split())


def llama_embed(texts):
    return notes_sort.embed(os.path.join(MODELS, EMBED_MODEL), texts)


def clip_time(path, fallback):
    try:
        return float(os.path.basename(path).split(".")[0])
    except ValueError:
        return fallback


class Worker:
    def __init__(self, inbox, store, transcribe=whisper_transcribe, embed=llama_embed,
                 now=time.time, min_sim=MIN_SIM):
        self.inbox, self.store = inbox, store
        self.transcribe, self.embed, self.now, self.min_sim = transcribe, embed, now, min_sim
        self._seeds = None

    def seed_memory(self):
        if self._seeds is None:
            vecs = self.embed([t for _, t in notes_sort.SEEDS])
            self._seeds = [(lab, v) for (lab, _), v in zip(notes_sort.SEEDS, vecs)]
        return self._seeds

    def process(self, path):
        """One clip -> one note. Returns the note id, 0 for silence, None on failure (clip kept)."""
        name = os.path.basename(path)
        try:
            t0 = time.monotonic()
            text = self.transcribe(path).strip()
            if not text:
                os.remove(path)
                log(f"{name}: no speech, discarded ({time.monotonic() - t0:.0f}s)")
                return 0
            vec = self.embed([text])[0]
            label, how = notes_sort.sort_note(text, vec, self.seed_memory() + self.store.memory(),
                                              min_sim=self.min_sim)
            created = clip_time(path, self.now())
            amount = notes_extract.amount(text) if label == "expense" else None
            due = notes_extract.due(text, dt.datetime.fromtimestamp(created)) if label == "todo" else None
            note_id = self.store.add(text, label, amount=amount, due=due, created_at=created,
                                     sorted_by=how, vec=vec)
            os.remove(path)
            log(f"{name}: note {note_id} = {label or 'unsorted'} by {how} ({time.monotonic() - t0:.0f}s)")
            return note_id
        except Exception as e:            # noqa: BLE001  (any failure: keep the clip, retry later)
            log(f"{name}: kept for retry: {e!r}")
            return None

    def pending(self):
        try:
            names = os.listdir(self.inbox)
        except OSError:
            return []
        return sorted(n for n in names if n.endswith(".wav"))

    def run_pending(self):
        done = []
        for n in self.pending():
            if self.process(os.path.join(self.inbox, n)) is not None:
                done.append(n)
        return done


def build_time():
    try:
        with open(BUILD_TIME_FILE) as fh:
            return float(fh.read().strip())
    except (OSError, ValueError):
        return 0.0


def main():
    os.makedirs(INBOX, exist_ok=True)
    store = Store(DB, build_time=build_time())
    worker = Worker(INBOX, store)
    try:
        os.unlink(WAKE_SOCK)
    except OSError:
        pass
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    sock.bind(WAKE_SOCK)
    os.chmod(WAKE_SOCK, 0o660)
    log(f"bookos-notes up: inbox {INBOX}, db {DB}, models {MODELS}")
    while True:
        worker.run_pending()
        sock.settimeout(RESCAN_S)
        try:
            sock.recv(64)                 # bookosd: "new" after each clip
        except socket.timeout:
            pass


if __name__ == "__main__":
    sys.exit(main())
