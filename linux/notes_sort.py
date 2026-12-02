#!/usr/bin/env python3
"""bookOS Notes: file a transcribed voice note as todo / expense / person / idea.

Two layers, no LLM:
  1. rules()   clear language markers ("remind me", "paid 250", "Suresh is ...").
               Silent (None) when nothing matches or markers disagree.
  2. Memory    every filed note is kept with its embedding (a vector from a
               small sentence model). A new note takes the type of its most
               similar past notes (k-nearest neighbours). Your corrections are
               new memories, so it learns your way of speaking. Not similar
               enough to anything -> None ("unsorted"), never a wrong guess.

Eval (runs where llama-embedding is installed, e.g. the Alpine VM or the phone):
  python3 notes_sort.py eval DIR     DIR has notes.tsv, notes-heldout.tsv, models-embed/*.gguf
"""
import json, math, os, re, subprocess, sys, time

TYPES = ("todo", "expense", "person", "idea")

# Built-in starter memory: what the device knows on day 1 (3 per type, none in any test set).
SEEDS = [
    ("todo", "Pick up the laundry on Saturday."),
    ("todo", "Call the bank about the credit card."),
    ("todo", "Need to submit the tax form by the end of the month."),
    ("expense", "Auto fare home was ninety rupees."),
    ("expense", "Paid three thousand for the dentist."),
    ("expense", "Lunch with the team, six hundred."),
    ("person", "Kiran's wife works at Infosys."),
    ("person", "Arjun prefers WhatsApp over phone calls."),
    ("person", "My neighbour Mrs Rao has two cats."),
    ("idea", "The app could suggest a book based on my mood."),
    ("idea", "What if the calendar showed the weather too."),
    ("idea", "Maybe start a blog about building bookOS."),
]

# ------------------------------------------------------------------ 1. rules
NUMW = (r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|"
        r"thirty|forty|fifty|sixty|seventy|eighty|ninety)")
CURRENCY = r"(?:rupees?|rs\.?|₹|inr|bucks)"
AMOUNT = (r"(?:" + CURRENCY + r"\s*\d|\d[\d,]*\s*" + CURRENCY +   # rs 120, 250 rupees
          r"|\b\d{2,}(?![\d,]*\s*(?:st|nd|rd|th|am|pm|o'?clock)\b)"  # 299 (not 15th, 10am)
          r"|\b(?:hundred|thousand|lakh|crore)s?\b"                  # four hundred
          r"|\b" + NUMW + r"\s+(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)\b)")  # six fifty
SPENT = r"\b(?:paid|spent|bought|cost|costs|charged|gave .{1,30}? for)\b"
TODO_START = (r"^(?:remind me|don'?t forget|do not forget|need to|have to|must|i need to|i have to|"
              r"i must|i should|i ought to|to ?do\b|please)")
TODO_VERBS = ("call email mail send book buy pay renew pick get message text whatsapp check fix submit "
              "file finish meet ask tell order schedule cancel return clean take bring collect drop "
              "transfer reply review update prepare write print post visit register apply recharge "
              "remember sign").split()
IDEA_START = r"^(?:what if|maybe|idea\b|how about|it would be|wouldn'?t it be|imagine|could we|we could)"
RELATION = (r"\b(?:mother|father|mom|mum|amma|appa|dad|wife|husband|sister|brother|son|daughter|"
            r"friend|boss|landlord|manager|uncle|aunty|aunt|cousin|neighbour|neighbor|colleague)\b")
PERSON_FACT = (r"\b(?:birthday|anniversary|allergic|phone number|number changed|works at|works for|"
               r"lives in|is called|prefers|likes|loves|hates|is from)\b")
STOP_CAPS = {"I", "The", "A", "An", "My", "What", "Maybe", "How", "Remind", "Need", "Paid", "Spent"}


def rules(text):
    """Return a type when the language is unambiguous, else None."""
    t = text.strip()
    low = t.lower()
    first = re.sub(r"[^a-z']", "", low.split()[0]) if low.split() else ""
    hits = set()
    todo_strong = bool(re.search(TODO_START, low)) or first in TODO_VERBS
    if todo_strong:
        hits.add("todo")
    if re.search(SPENT, low) or (re.search(AMOUNT, low) and not todo_strong):
        hits.add("expense")
    m = re.match(r"^([A-Z][a-z]+)(?:'s)?\s", t)
    named = bool(m) and m.group(1) not in STOP_CAPS
    if (re.search(PERSON_FACT, low) and (named or re.search(RELATION, low) or "called" in low)) \
            or re.search(r"^my\s+(?:\w+\s+)?" + RELATION[2:], low):
        hits.add("person")
    if re.search(IDEA_START, low):
        hits.add("idea")
    if len(hits) == 1:
        return hits.pop()
    if todo_strong and re.search(TODO_START, low):   # "remind me to pay the bill": intent wins
        return "todo"
    return None


# ------------------------------------------------------------------ 2. memory (embeddings + kNN)
def embed(model, texts, batch=8):
    """L2-normalised vectors for texts, via llama-embedding in batches.

    llama-embedding (b9564) sometimes truncates its JSON yet exits 0: batches of 8,
    a retry on unparseable output, and a check for one vector per text. (The
    product keeps one embedding process alive instead of this CLI.)"""
    out = []
    for i in range(0, len(texts), batch):
        chunk = [t.replace("\n", " ") for t in texts[i:i + batch]]
        for attempt in range(3):   # b9564 sometimes exits before its JSON is fully written
            p = subprocess.run(["llama-embedding", "-m", model, "-t", "4", "--embd-output-format", "json",
                                "--embd-normalize", "2", "-p", "\n".join(chunk)],
                               capture_output=True, text=True)
            if p.returncode:
                raise RuntimeError(p.stderr[-600:])
            try:
                data = json.loads(p.stdout[p.stdout.index("{"):])["data"]
                break
            except ValueError:
                if attempt == 2:
                    raise RuntimeError("llama-embedding output cut short 3 times")
        if len(data) != len(chunk):
            raise RuntimeError("llama-embedding returned %d vectors for %d texts" % (len(data), len(chunk)))
        out += [d["embedding"] for d in sorted(data, key=lambda d: d["index"])]
    return out


def knn(vec, memory, k=3, min_sim=0.0):
    """memory = [(label, vec)]. Weighted vote of the k most similar; None if too dissimilar."""
    sims = sorted(((sum(a * b for a, b in zip(vec, mv)), lab) for lab, mv in memory), reverse=True)[:k]
    if not sims or sims[0][0] < min_sim:
        return None, sims[0][0] if sims else 0.0
    score = {}
    for s, lab in sims:
        score[lab] = score.get(lab, 0.0) + s
    best = max(score, key=score.get)
    return best, sims[0][0]


def sort_note(text, vec, memory, min_sim=0.0):
    r = rules(text)
    if r:
        return r, "rule"
    lab, _ = knn(vec, memory, min_sim=min_sim)
    return lab, "memory"


# ------------------------------------------------------------------ 3. eval
def load(path):
    return [tuple(l.rstrip("\n").split("\t", 1)) for l in open(path) if "\t" in l]


def report(name, pairs):
    """pairs = [(truth, guess)]; guess None = unsorted."""
    n = len(pairs)
    filed = [(t, g) for t, g in pairs if g]
    right = sum(t == g for t, g in filed)
    wrong = len(filed) - right
    print("   %-34s %2d/%d right, %d wrong, %d unsorted" % (name, right, n, wrong, n - len(filed)))
    return right, wrong


def evaluate(d):
    sets = {"original 16": load(os.path.join(d, "notes.tsv")),
            "held-out 24": load(os.path.join(d, "notes-heldout.tsv"))}
    print("== rules alone (no model)")
    for sname, notes in sets.items():
        pairs = [(lab, rules(txt)) for lab, txt in notes]
        report(sname, pairs)
        for (lab, txt), (_, g) in zip(notes, pairs):
            if g and g != lab:
                print("      WRONG %-7s -> %-7s %s" % (lab, g, txt))
    models = sorted(f for f in os.listdir(os.path.join(d, "models-embed")) if f.endswith(".gguf"))
    for m in models:
        path = os.path.join(d, "models-embed", m)
        print("== " + m)
        t0 = time.monotonic()
        seed_vecs = embed(path, [t for _, t in SEEDS])
        vecs = {s: embed(path, [t for _, t in notes]) for s, notes in sets.items()}
        n_txt = len(SEEDS) + sum(len(v) for v in sets.values())
        dt = time.monotonic() - t0
        print("   embedded %d notes in %.1fs (model loads included)" % (n_txt, dt))
        seed_mem = [(lab, v) for (lab, _), v in zip(SEEDS, seed_vecs)]
        for sname, notes in sets.items():
            other = [s for s in sets if s != sname][0]
            later_mem = seed_mem + [(lab, v) for (lab, _), v in zip(sets[other], vecs[other])]
            for stage, mem in (("day 1 (12 seeds)", seed_mem),
                               ("after use (+%d past notes)" % len(sets[other]), later_mem)):
                knn_only = [(lab, knn(v, mem)[0]) for (lab, _), v in zip(notes, vecs[sname])]
                both = [(lab, sort_note(txt, v, mem)[0]) for (lab, txt), v in zip(notes, vecs[sname])]
                report("%s | %s | memory only" % (sname, stage), knn_only)
                report("%s | %s | rules+memory" % (sname, stage), both)


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "eval":
        evaluate(sys.argv[2])
    elif len(sys.argv) >= 2 and sys.argv[1] == "rules":
        for line in sys.stdin:
            print(rules(line) or "-", "|", line.strip())
    else:
        print(__doc__)
