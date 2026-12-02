#!/usr/bin/env python3
"""bookOS Notes hardware probe: can the Galaxy A5 hear, transcribe and classify?

Streamed to the phone by `scripts/phone.sh notes-probe` (python3 - DIR [MODE]);
never installed. Runs from DIR (~/notes-probe), which the host fills with:
  apk/      llama.cpp + whisper.cpp from Alpine 3.24 (= pmOS v26.06), installed offline
  models/   ggml-*.bin (whisper), *.gguf (LLMs)
  audio/notes-60s.wav, reference.txt   a ~60 s spoken note + its true text
  notes.tsv label<TAB>text, the classification test set

MODE: all (default) | mic (only the microphone test, e.g. while locked)
      | classify (only the LLM sorting test; SHOTS_ORDER=permutation of todo,expense,person,idea)
      | pipeline (the chosen design, stage by stage: gain -> VAD -> whisper -> rules -> embedding memory;
        needs models-vad/, models-embed/, clips/, notes_sort.py, notes-heldout.tsv).
Everything is measured, not estimated: wall clock, the tools' own timings,
lowest MemAvailable while each tool runs, and SoC temperature.
"""
import glob, os, re, shutil, subprocess, sys, threading, time

DIR = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
MODE = sys.argv[2] if len(sys.argv) > 2 else "all"
CARD = "samsung-a2015"   # ALSA card; UCM HiFi verb, Mic1 = primary mic (see bookos_phone.py)
THREADS = "4"            # 4x Cortex-A53
SUDO = "sudo" if shutil.which("sudo") else "doas"   # pmOS: sudo; plain Alpine: doas
os.chdir(DIR)
os.makedirs("out", exist_ok=True)


def say(*a):
    print(*a, flush=True)


def meminfo(key="MemAvailable"):
    for line in open("/proc/meminfo"):
        if line.startswith(key + ":"):
            return int(line.split()[1]) // 1024
    return -1


def temp_c():
    vals = []
    for z in glob.glob("/sys/class/thermal/thermal_zone*/temp"):
        try:
            vals.append(int(open(z).read()) / 1000)
        except (OSError, ValueError):
            pass
    return max(vals) if vals else float("nan")


def run(cmd, timeout=900):
    """Run cmd; return (seconds, stdout, stderr, lowest MemAvailable MiB seen)."""
    low = [meminfo()]
    done = threading.Event()

    def watch():
        while not done.wait(0.25):
            low[0] = min(low[0], meminfo())
    t = threading.Thread(target=watch, daemon=True)
    t.start()
    t0 = time.monotonic()
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    dt = time.monotonic() - t0
    done.set()
    t.join()
    if p.returncode:
        say("   ! exit %d: %s" % (p.returncode, " ".join(cmd)))
        say("   " + "\n   ".join(p.stderr.strip().splitlines()[-6:]))
    return dt, p.stdout, p.stderr, low[0]


ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen "
        "fourteen fifteen sixteen seventeen eighteen nineteen").split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
ORD = {"one": "first", "two": "second", "three": "third", "five": "fifth", "eight": "eighth",
       "nine": "ninth", "twelve": "twelfth"}


def spell(n):
    """250 -> 'two hundred fifty' (scoring only: whisper writes digits, people say words)."""
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + ("" if n % 10 == 0 else " " + ONES[n % 10])
    if n < 1000:
        return ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " " + spell(n % 100))
    return spell(n // 1000) + " thousand" + ("" if n % 1000 == 0 else " " + spell(n % 1000))


def spell_ordinal(n):
    w = spell(n).split()
    last = w[-1]
    w[-1] = ORD.get(last) or (last[:-1] + "ieth" if last.endswith("y") else last + "th")
    return " ".join(w)


def words(s):
    s = s.lower().replace(",", "")
    s = re.sub(r"\b(\d+)(st|nd|rd|th)\b", lambda m: spell_ordinal(int(m.group(1))), s)
    s = re.sub(r"\b\d+\b", lambda m: spell(int(m.group(0))), s)
    s = re.sub(r"\brs\b\.?", "rupees", s)
    return [w for w in re.sub(r"[^a-z0-9' ]", " ", s).split() if w != "and"]


def wer(ref, hyp):
    r, h = words(ref), words(hyp)
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = d[j]
            d[j] = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev = cur
    return d[len(h)] / max(1, len(r))


# ---------------------------------------------------------------- 0. the device
def device():
    say("== device")
    say("   kernel   " + os.uname().release)
    gov = "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"
    say("   governor " + (open(gov).read().strip() if os.path.exists(gov) else "?"))
    say("   RAM      %d MiB total, %d MiB available" % (meminfo("MemTotal"), meminfo()))
    for b in glob.glob("/sys/class/power_supply/*battery*"):
        cap = open(b + "/capacity").read().strip()
        st = open(b + "/status").read().strip()
        say("   battery  %s%% %s" % (cap, st))
    say("   SoC temp %.1f C" % temp_c())


# ---------------------------------------------------------------- 1. packages
def install():
    say("== packages (offline: local .apk files, no network)")
    if all(shutil.which(t) for t in ("whisper-cli", "llama-bench", "llama-completion")):
        say("   already installed")
        return
    apks = sorted(glob.glob("apk/*.apk"))
    p = subprocess.run([SUDO, "-n", "apk", "add", "--no-network", "--quiet"] + apks,
                       capture_output=True, text=True)
    say("   " + ("installed %d files" % len(apks) if p.returncode == 0 else "FAILED\n" + p.stderr[-800:]))


# ---------------------------------------------------------------- 2. microphone
def ucm(*args):
    return subprocess.run([SUDO, "-n", "alsaucm", "-c", CARD] + list(args),
                          capture_output=True, text=True)


def mic(secs=5):
    say("== microphone (%ds; speak, or tap the phone, during the recording)" % secs)
    try:
        say("   cards: " + " | ".join(l.strip() for l in open("/proc/asound/cards") if "[" in l))
    except OSError:
        say("   FAILED: no ALSA sound cards (/proc/asound/cards missing)")
        return False
    pcm = ucm("set", "_verb", "HiFi", "get", "CapturePCM/Mic1").stdout.strip() or "hw:0,1"
    pcm = pcm.split("=")[-1].strip()
    ucm("set", "_verb", "HiFi", "set", "_enadev", "Mic1")
    dev = "plug" + pcm if pcm.startswith("hw:") else pcm
    say("   capture PCM %s (UCM HiFi/Mic1)" % dev)
    wav = "out/mic.wav"
    p = subprocess.run([SUDO, "-n", "arecord", "-q", "-D", dev, "-f", "S16_LE", "-r", "16000",
                        "-c", "1", "-d", str(secs), wav], capture_output=True, text=True)
    ucm("set", "_verb", "HiFi", "set", "_disdev", "Mic1")
    if p.returncode or not os.path.exists(wav):
        say("   FAILED: " + p.stderr.strip()[-400:])
        return False
    import array
    data = open(wav, "rb").read()[44:]
    s = array.array("h", data[: len(data) // 2 * 2])
    peak = max((abs(x) for x in s), default=0)
    rms = (sum(x * x for x in s) / max(1, len(s))) ** 0.5
    say("   %d samples, peak %d/32767, rms %.0f -> %s" % (
        len(s), peak, rms, "SIGNAL" if peak > 500 else "SILENT (wrong route or muted?)"))
    return peak > 500


# ---------------------------------------------------------------- 3. speech to text
# Words whisper can't know: given as an initial prompt, they bias the decoder.
VOCAB = "Koramangala, Toodex, bookOS, Paisa, Meera, Iyer, Suresh, GST, CA, masala dosa."


def stt():
    say("== speech to text: whisper.cpp on audio/notes-60s.wav (~60 s, Indian English voice)")
    ref = open("reference.txt").read()
    secs = (os.path.getsize("audio/notes-60s.wav") - 44) / 32000.0   # 16 kHz, 16-bit mono
    for m in sorted(glob.glob("models/ggml-*.bin")):
        name = os.path.basename(m)
        for tag, extra in (("plain", []), ("vocab", ["--prompt", VOCAB])):
            dt, out, err, low = run(["whisper-cli", "-m", m, "-f", "audio/notes-60s.wav", "-t", THREADS,
                                     "-l", "en", "-nt", "-np"] + extra)
            hyp = " ".join(out.split())
            say("   %-22s %-5s %5.1fs wall (%.2fx realtime)  WER %4.1f%%  MemAvail low %d MiB  %.0f C" % (
                name, tag, dt, dt / secs, 100 * wer(ref, hyp), low, temp_c()))
            open("out/stt-%s-%s.txt" % (name, tag), "w").write(out)
        say("      heard: " + hyp[:200] + ("..." if len(hyp) > 200 else ""))


# ---------------------------------------------------------------- 4. LLM speed
def llm_bench():
    say("== LLM raw speed: llama-bench (pp = reading a prompt, tg = writing tokens)")
    for m in sorted(glob.glob("models/*.gguf")):
        dt, out, err, low = run(["llama-bench", "-m", m, "-t", THREADS, "-p", "256", "-n", "32",
                                 "-r", "2", "-o", "md"])
        for line in out.splitlines():
            if re.search(r"\| *(pp|tg)\d+", line):
                cols = [c.strip() for c in line.strip("|").split("|")]
                say("   %-34s %-6s %s tok/s" % (os.path.basename(m), cols[-2], cols[-1]))
        say("      MemAvail low %d MiB, %.0f C" % (low, temp_c()))


# ---------------------------------------------------------------- 5. LLM as the classifier
SYSTEM = ("You file short voice notes into one of four types:\n"
          "todo = something I must do. idea = a thought, suggestion or 'what if'. "
          "person = a fact about someone. expense = money I spent.\n"
          "Reply with JSON only. about = 1-4 words naming who or what.")
# One worked example per type (none of them is in the test set): tiny models
# copy examples far more reliably than they follow instructions.
SHOTS = [
    ("Pick up the laundry on Saturday.", "todo", "laundry"),
    ("Auto fare home was ninety rupees.", "expense", "auto fare"),
    ("Kiran's wife works at Infosys.", "person", "Kiran"),
    ("The app could suggest a book based on my mood.", "idea", "book suggestions"),
]
GRAMMAR = r'''root  ::= "{\"type\":\"" type "\",\"about\":\"" about "\"}"
type  ::= "todo" | "idea" | "person" | "expense"
about ::= [^"\n]{1,30}
'''


def prompt_for(model, note):
    def j(t, a):
        return '{"type":"%s","about":"%s"}' % (t, a)
    if "gemma" in model:   # Gemma has no system role: instructions go in the first user turn
        turns = ["<start_of_turn>user\n%s\n\nNote: %s<end_of_turn>\n<start_of_turn>model\n%s<end_of_turn>\n"
                 % (SYSTEM, SHOTS[0][0], j(*SHOTS[0][1:]))]
        turns += ["<start_of_turn>user\nNote: %s<end_of_turn>\n<start_of_turn>model\n%s<end_of_turn>\n"
                  % (n, j(t, a)) for n, t, a in SHOTS[1:]]
        return "".join(turns) + "<start_of_turn>user\nNote: %s<end_of_turn>\n<start_of_turn>model\n" % note
    turns = ["<|im_start|>system\n%s<|im_end|>\n" % SYSTEM]
    turns += ["<|im_start|>user\nNote: %s<|im_end|>\n<|im_start|>assistant\n%s<|im_end|>\n"
              % (n, j(t, a)) for n, t, a in SHOTS]
    return "".join(turns) + "<|im_start|>user\nNote: %s<|im_end|>\n<|im_start|>assistant\n" % note


def ms(err, label):
    m = re.search(label + r" time =\s*([\d.]+) ms /\s*(\d+)", err)
    return (float(m.group(1)), int(m.group(2))) if m else (0.0, 0)


def classify():
    say("== LLM as classifier: notes.tsv, JSON forced by a grammar (cold start per note)")
    open("out/notes.gbnf", "w").write(GRAMMAR)
    notes = [l.rstrip("\n").split("\t", 1) for l in open("notes.tsv") if "\t" in l]
    for m in sorted(glob.glob("models/*.gguf")):
        name = os.path.basename(m)
        ok, walls, evals, low_all = 0, [], [], 99999
        for label, text in notes:
            open("out/prompt.txt", "w").write(prompt_for(name, text))
            dt, out, err, low = run(["llama-completion", "-m", m, "-t", THREADS, "-f", "out/prompt.txt",
                                     "--grammar-file", "out/notes.gbnf", "-n", "32", "--temp", "0",
                                     "-no-cnv", "--no-display-prompt", "-c", "1024"])
            got = re.search(r'"type":"(\w+)"', out)
            got = got.group(1) if got else "?"
            ok += got == label
            pe, pn = ms(err, "prompt eval")
            ge, gn = ms(err, r"(?<!prompt )eval")
            walls.append(dt)
            evals.append((pe + ge) / 1000)
            low_all = min(low_all, low)
            say("   %-34s %-7s %-7s %s  wall %.1fs (prompt %d tok %.1fs, gen %d tok %.1fs)" % (
                name, label, got, "ok " if got == label else "BAD", dt, pn, pe / 1000, gn, ge / 1000))
            say("      " + out.strip()[:100])
        say("   %s: %d/%d correct; per note %.1fs wall, %.1fs of it model work (rest = loading); "
            "MemAvail low %d MiB" % (name, ok, len(notes), sum(walls) / len(walls),
                                     sum(evals) / len(evals), low_all))


# ---------------------------------------------------------------- 6. the chosen pipeline
VAD = "models-vad/ggml-silero-v6.2.0.bin"
WHISPER = "models/ggml-base.en-q5_1.bin"


def normalise(src, dst, target=0.7):
    """Software gain to 70% of full scale: the A5 mic records quietly and Silero VAD
    misses quiet speech. Returns the gain used."""
    import array, wave
    with wave.open(src, "rb") as w:      # real WAV parsing: afconvert adds chunks before the data
        params, frames = w.getparams(), w.readframes(w.getnframes())
    smp = array.array("h", frames)
    peak = max((abs(x) for x in smp), default=0) or 1
    g = target * 32767 / peak
    out = array.array("h", (max(-32768, min(32767, int(x * g))) for x in smp))
    with wave.open(dst, "wb") as w:
        w.setparams(params)
        w.writeframes(out.tobytes())
    return g


def wtimes(err):
    """whisper_print_timings -> {load, total} in seconds."""
    t = {}
    for k in ("load", "total"):
        m = re.search(r"%s time =\s*([\d.]+) ms" % k, err)
        t[k] = float(m.group(1)) / 1000 if m else float("nan")
    return t


def pipeline():
    say("== pipeline: gain -> VAD -> whisper base.en (+vocab) -> rules -> bge-small memory")
    clips = [("speech 5s", "clips/speech-5s.wav"), ("noise 5s", "clips/silent-noise.wav"),
             ("notes 60s", "audio/notes-60s.wav")]
    for name, src in clips:
        dst = "out/" + os.path.basename(src).replace(".wav", "-norm.wav")
        t0 = time.monotonic()
        g = normalise(src, dst)
        tg = time.monotonic() - t0
        dt, out, err, low = run(["whisper-vad-speech-segments", "-vm", VAD, "-f", dst, "-t", THREADS])
        nseg = len(re.findall(r"Speech segment \d+", out + err))
        say("   %-9s gain x%-5.1f %.1fs | VAD alone %.1fs, %d speech segments" % (name, g, tg, dt, nseg))
        for tag, extra in (("whisper", []), ("VAD+whisper", ["--vad", "-vm", VAD])):
            dt, out, err, low = run(["whisper-cli", "-m", WHISPER, "-f", dst, "-t", THREADS, "-l", "en",
                                     "-nt", "--prompt", VOCAB] + extra)   # no -np: it hides the timings
            t = wtimes(err)
            hyp = " ".join(out.split())
            say("      %-12s %5.1fs wall = load %.1fs + work %.1fs  MemAvail low %d MiB  %.0f C  | %s" % (
                tag, dt, t["load"], t["total"] - t["load"], low, temp_c(),
                (hyp[:70] + "...") if len(hyp) > 70 else (hyp or "(nothing)")))

    say("== sorting on the phone: rules + bge-small memory (no LLM)")
    sys.path.insert(0, DIR)
    import notes_sort as ns
    emb = glob.glob("models-embed/bge-small*.gguf")[0]
    held = ns.load("notes-heldout.tsv")
    past = ns.load("notes.tsv")
    t0 = time.monotonic()
    one = ns.embed(emb, [held[0][1]])
    t_one = time.monotonic() - t0
    t0 = time.monotonic()
    vecs = ns.embed(emb, [t for _, t in held])
    t_all = time.monotonic() - t0
    mem = [(lab, v) for (lab, _), v in zip(ns.SEEDS + past, ns.embed(emb, [t for _, t in ns.SEEDS + past]))]
    t0 = time.monotonic()
    got = [ns.sort_note(txt, v, mem) for (_, txt), v in zip(held, vecs)]
    t_sort = time.monotonic() - t0
    right = sum(lab == g for (lab, _), (g, _) in zip(held, got))
    by_rule = sum(how == "rule" for _, how in got)
    say("   embed 1 note cold (load + run)  %.1fs" % t_one)
    say("   embed 24 notes (3 loads)        %.1fs -> ~%.2fs per note once loaded" % (
        t_all, max(0.0, (t_all - 3 * t_one) / 21)))
    say("   rules + nearest-neighbour vote  %.3fs for 24 notes" % t_sort)
    say("   held-out 24: %d/24 right (%d by rule, %d by memory)  MemAvail %d MiB  %.0f C" % (
        right, by_rule, 24 - by_rule, meminfo(), temp_c()))


device()
if MODE == "mic":
    mic()
    sys.exit(0)
if MODE == "pipeline":
    pipeline()
    sys.exit(0)
if MODE == "classify":
    order = os.environ.get("SHOTS_ORDER")
    if order:
        SHOTS.sort(key=lambda sh: order.split(",").index(sh[1]))
    classify()
    sys.exit(0)
install()
mic()
stt()
llm_bench()
classify()
say("== done; SoC %.0f C, battery above is the starting point" % temp_c())
