"""bookOS book packs: what Recap and Who's who show, cut off at the reading position.

A pack is a small JSON file per book (format v1, see validate_pack):
  chapters (spine order, by zip path) -> parts of ~1500 words -> recap lines
  people -> notes, each pinned to (chapter href, at = fraction of the chapter)
The reader shows an item only if it sits before the reading position, so a pack
can never spoil the book (app/assets/ui/recap.js).

Two builders write the same format:
  - the Mac (model-written summaries; scripts/, when the model is chosen)
  - the phone (build_phone_pack): plain code, QUOTED ONLY. Every line is a
    sentence copied from the book, so it can't be wrong, only less smooth.

Packs live in two places; the Mac's wins (pack_for):
  ~/Books/<name>.pack.json                       from the Mac, beside the book
  ~/.local/share/bookos/packs/<book id>.json      built on the phone
"""
import hashlib
import html.parser
import json
import math
import os
import posixpath
import re
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile

PART_WORDS = 1500
MIN_TAIL_WORDS = 500
RECAP_PER_PART = 2
NOTES_PER_PERSON = 40
BUILDER = 2             # bump when build_phone_pack improves: the phone rebuilds older packs
EVIDENCE_EVERY = 40      # a person needs >= 1 speech tag / title per this many mentions

# ---------------------------------------------------------------- EPUB -> chapters
_BLOCK = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "br", "tr", "section"}
_SKIP = {"script", "style", "head"}


class _Text(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.paras, self.cur, self.title, self.matter = [], [], "", ""
        self._skip, self._h = 0, False

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.matter = dict(attrs).get("epub:type", "")
        if tag in _SKIP:
            self._skip += 1
        if tag in _BLOCK:
            self.flush()
        if tag in ("h1", "h2", "h3") and not self.title:
            self._h = True

    def handle_endtag(self, tag):
        if tag in _SKIP:
            self._skip = max(0, self._skip - 1)
        if tag in _BLOCK:
            if self._h and tag in ("h1", "h2", "h3"):
                self.title = " ".join("".join(self.cur).split())
                self._h = False
            self.flush()

    def handle_data(self, data):
        if not self._skip:
            self.cur.append(data)

    def flush(self):
        t = " ".join("".join(self.cur).split())
        if t:
            self.paras.append(t)
        self.cur = []


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def read_book(path):
    """[{href, title, paragraphs}] in spine order. href is the path inside the
    zip, the same string bookos.js's pathOf() gives for a spine URL."""
    with zipfile.ZipFile(path) as z:
        cont = ET.fromstring(z.read("META-INF/container.xml"))
        opf_path = next(e.get("full-path") for e in cont.iter() if _local(e.tag) == "rootfile")
        opf = ET.fromstring(z.read(opf_path))
        base = posixpath.dirname(opf_path)
        manifest = {e.get("id"): (e.get("href"), e.get("media-type") or "")
                    for e in opf.iter() if _local(e.tag) == "item"}
        out = []
        for ref in (e for e in opf.iter() if _local(e.tag) == "itemref"):
            href, mtype = manifest.get(ref.get("idref"), (None, ""))
            if not href or not re.search(r"html|xml", mtype):
                continue
            zpath = posixpath.normpath(posixpath.join(base, urllib.parse.unquote(href)))
            p = _Text()
            p.feed(z.read(zpath).decode("utf-8", "replace"))
            p.close()
            p.flush()
            if re.search(r"\b(front|back)matter\b", p.matter) or not p.paras:
                continue
            out.append({"href": zpath, "title": p.title or posixpath.basename(zpath), "paragraphs": p.paras})
        return out


def chapter_text(paragraphs):
    """The chapter as one string; every `at` / start / end is a fraction of it."""
    return "\n\n".join(paragraphs)


def _offsets(paragraphs):
    offs, o = [], 0
    for p in paragraphs:
        offs.append(o)
        o += len(p) + 2
    return offs, max(1, o - 2)


def split_parts(paragraphs, target=PART_WORDS, min_tail=MIN_TAIL_WORDS):
    """Paragraph-aligned parts: [{start, end, text, first, last}] (first/last =
    paragraph indexes). A tail under min_tail words joins the previous part."""
    groups, cur, n = [], [], 0
    for i, para in enumerate(paragraphs):
        cur.append(i)
        n += len(para.split())
        if n >= target:
            groups.append(cur)
            cur, n = [], 0
    if cur:
        if groups and n < min_tail:
            groups[-1].extend(cur)
        else:
            groups.append(cur)
    offs, total = _offsets(paragraphs)
    parts = []
    for k, g in enumerate(groups):
        start = 0.0 if k == 0 else offs[g[0]] / total
        parts.append({"start": start, "end": 1.0, "first": g[0], "last": g[-1],
                      "text": chapter_text(paragraphs[g[0]:g[-1] + 1])})
    for a, b in zip(parts, parts[1:]):
        a["end"] = b["start"]
    return parts


# ---------------------------------------------------------------- sentences
_HONORIFIC = (r"(?:Mr|Mrs|Ms|Dr|Messrs)\.|(?:Miss|Sir|Lady|Lord|Captain|Colonel|Major|General|Aunt|Uncle"
              r"|Madame|Monsieur|Prince|Princess|Count|Countess)")
_ABBREV = re.compile(r"(?:\b(?:Mr|Mrs|Ms|Dr|St|Messrs|Jr|Sr|vs|etc|No)|\b[A-Z])\.$")
_END = re.compile(r"[.!?]+[”’\"')\]]*(?=\s|$)")


def sentences(paragraphs):
    """[(paragraph index, start, end, text, quoted)]: start/end are offsets in the
    chapter text; quoted = the sentence is speech (it opens, or starts inside, a
    quotation; later sentences of a long speech carry no quote mark of their own)."""
    offs, _ = _offsets(paragraphs)
    out = []
    for i, para in enumerate(paragraphs):
        s = 0
        for m in _END.finditer(para):
            if _ABBREV.search(para[:m.start() + 1]):        # "Mr." is not an ending
                continue
            _add(out, i, offs[i], para, s, m.end())
            s = m.end()
        _add(out, i, offs[i], para, s, len(para))
    return out


def _in_quote(before):
    """Is a quotation open at the end of `before` (text of the same paragraph)?
    Double curly, straight, or single curly quotes (Penguin style), where ’ is
    also the apostrophe: it closes a quote only when no letter follows it."""
    curly = before.count("“") - before.count("”")
    single = before.count("‘") - len(re.findall(r"’(?![A-Za-zà-ÿ])", before))
    return curly > 0 or single > 0 or before.count('"') % 2 == 1


def _add(out, i, off, para, s, e):
    raw = para[s:e]
    lead = len(raw) - len(raw.lstrip())
    text = raw.strip()
    if text:
        quoted = text[:1] in "“‘\"" or _in_quote(para[:s + lead])
        out.append((i, off + s + lead, off + s + lead + len(text), text, quoted))


# ---------------------------------------------------------------- people
_CAP = r"[A-Z][a-zà-ÿ’']+(?:-[A-Z][a-zà-ÿ’']+)?"
_NAME = re.compile(r"(?:(%s)\s+)?(%s(?:\s+%s)*)" % (_HONORIFIC, _CAP, _CAP))
_SPEECH = (r"said|cried|replied|asked|answered|exclaimed|whispered|added|continued|returned|observed"
           r"|shouted|muttered")
_SPEECH_BEFORE = re.compile(r"\b(?:%s)\s+$" % _SPEECH)
# "Kitty said" counts; "...through Meryton, thought she" does not (the verb has its own subject)
_SPEECH_AFTER = re.compile(r"^\s*,?\s*(?:%s)\b(?!\s+(?:he|she|I|they|we|you|it)\b)" % _SPEECH)
_STOP = {"I", "God", "Heaven", "Lord", "Sir", "Madam", "Miss", "Monday", "Tuesday", "Wednesday", "Thursday",
         "Friday", "Saturday", "Sunday", "January", "February", "March", "April", "May", "June", "July",
         "August", "September", "October", "November", "December", "English", "French", "Christmas", "Oh",
         "Yes", "No", "O", "Ah", "Well", "Dear", "Pray", "Good", "Mamma", "Papa",
         "He", "She", "It", "We", "You", "They", "His", "Her", "Its", "Our", "Your", "Their", "My", "Me",
         "Him", "Them", "Us", "This", "That", "These", "Those", "There", "Here", "What", "When", "Where",
         "Why", "How", "Who", "Which", "Then", "Now", "But", "And", "Or", "If", "So", "As", "The", "A",
         "An", "Do", "Did", "Is", "Was", "Are", "Were", "Will", "Shall", "Can", "Could", "Would", "Come",
         "Let", "Not", "Nothing", "Indeed", "Upon", "In", "On", "At", "To", "Of", "For", "With",
         "St", "Mr", "Mrs", "Ms", "Dr", "Messrs", "Ladyship",
         "Russian", "Russians", "French", "Frenchman", "Frenchmen", "English", "Englishman", "German",
         "Germans", "Austrian", "Austrians", "Prussian", "Prussians", "Polish", "Italian", "Spanish",
         "Turkish", "Turks", "American", "Americans", "Indian", "Indians", "Chinese", "Japanese", "Cossack",
         "Cossacks", "Swedish", "Dutch", "Scottish", "Irish", "Greek", "Roman", "Christian", "Lordship", "Majesty", "Highness", "Excellency", "Honour", "Grace"}
_HON_WORDS = {"Miss", "Sir", "Lady", "Lord", "Captain", "Colonel", "Major", "General", "Aunt", "Uncle",
              "Madame", "Monsieur", "Prince", "Princess", "Count", "Countess"}
_TITLE_WORDS = _HON_WORDS | {"Mr", "Mrs", "Ms", "Dr", "Messrs"}
_INITIAL_AFTER = "“‘\"'(.!?:;—"


def _mentions(sent_text):
    """[(form, start, end, initial, honorific)] for each name-like run in a sentence."""
    out = []
    for m in _NAME.finditer(sent_text):
        hon, name, start = m.group(1), m.group(2), m.start()
        words = name.split()
        # "the Right Honourable Lady Catherine": the name starts at the last title word
        k = max((j for j, w in enumerate(words[:-1]) if w in _HON_WORDS), default=-1)
        if k >= 0:
            hon, words = words[k], words[k + 1:]
            start = m.start(2) + len(" ".join(name.split()[:k])) + (1 if k else 0)
        lead = 0
        while words and words[0] in _STOP:                       # "Oh Jane" -> "Jane"
            lead += len(words.pop(0)) + 1
        if not words:
            continue
        words[-1] = re.sub(r"[’']s$", "", words[-1])             # possessive: "Darcy’s" -> "Darcy"
        if re.match(r"I[’']", words[0]):                         # I’ve, I’ll, I’m: the pronoun
            continue
        if not words[-1] or (not hon and len(words) == 1 and (len(words[0]) < 2 or words[0] in _STOP
                                                               or words[0] in _HON_WORDS)):
            continue
        if not hon:
            start = m.start(2) + lead
        form = (hon + " " if hon else "") + " ".join(words)
        prev = sent_text[:start].rstrip()
        initial = prev == "" or prev[-1] in _INITIAL_AFTER
        out.append((form, start, start + len(form), initial, bool(hon)))
    return out


def _scan(chapters):
    """Per chapter: sentences + the name forms in each, and per-form stats."""
    stats = {}          # form -> {"count", "evidence", "free"} (free = seen not sentence-initial)
    scanned = []
    for ch in chapters:
        sents = []
        for (pi, s, e, text, quoted) in sentences(ch["paragraphs"]):
            forms = []
            for form, a, b, initial, hon in _mentions(text):
                st = stats.setdefault(form, {"count": 0, "evidence": 0, "free": False})
                st["count"] += 1
                st["free"] |= hon or not initial
                if hon or _SPEECH_BEFORE.search(text[:a]) or _SPEECH_AFTER.search(text[b:]):
                    st["evidence"] += 1
                forms.append(form)
            sents.append((pi, s, e, text, quoted, forms))
        scanned.append(sents)
    return scanned, stats


def _merge(stats):
    """form -> the form that names its person. Forms are placed most-used first,
    so the common form anchors a person: a later form joins it if it is a
    shorter form of one of its names ("Darcy" in "Mr. Darcy") or a longer form
    of its anchor ("Miss Elizabeth Bennet" holds "Elizabeth"). A form that fits
    several people joins one only if that one has 3x the mentions of any other
    ("Darcy": Mr. Darcy, not the rarer Miss Darcy); otherwise it stays apart."""
    words = {f: frozenset(f.replace(".", "").split()) for f in stats}
    order = sorted((f for f in stats if stats[f]["free"]),
                   key=lambda f: (-stats[f]["count"], -len(words[f]), f))
    def title(ws):
        return {w for w in ws if w in _TITLE_WORDS}

    root_of, size, by_word, titles = {}, {}, {}, {}
    for f in order:
        ws = words[f]
        near = set()
        for w in ws:
            near |= by_word.get(w, set())
        # A longer form may join an anchor only without bringing a different
        # title: Mrs. Wickham is not Mr. Wickham.
        cands = {root_of[g] for g in near if ws < words[g]
                 or (g == root_of[g] and words[g] < ws and title(ws) <= (titles[g] or title(ws)))}
        ranked = sorted(cands, key=lambda r: (-size[r], r))
        r = f
        if ranked and (len(ranked) == 1 or size[ranked[0]] >= 3 * size[ranked[1]]):
            r = ranked[0]
        root_of[f] = r
        size[r] = size.get(r, 0) + stats[f]["count"]
        titles[r] = titles.get(r, set()) | title(ws)
        for w in ws:
            by_word.setdefault(w, set()).add(f)
    return root_of


def find_people(chapters, _scanned=None):
    """[{name, aliases, count}]: names with evidence (an honorific, or a speech
    verb beside them) and >= 2 mentions; most mentioned first."""
    scanned, stats = _scanned or _scan(chapters)
    canon = _merge(stats)
    groups = {}
    for f, st in stats.items():
        if f not in canon:
            continue                       # only ever capitalised at a sentence start
        g = groups.setdefault(canon[f], {"name": canon[f], "aliases": [], "count": 0, "evidence": 0})
        if f != canon[f]:
            g["aliases"].append(f)
        g["count"] += st["count"]
        g["evidence"] += st["evidence"]
    def plural(name):                      # "Miss Bennets", "Lucases": a family, not a person
        return name.endswith("s") and (name[:-1] in stats or (name.endswith("es") and name[:-2] in stats))

    # Evidence must keep up with mentions: a character is tagged in speech or titled
    # again and again; a city that "continued" once in 700 mentions is a place.
    people = [g for g in groups.values()
              if g["count"] >= 2 and g["evidence"] * EVIDENCE_EVERY >= g["count"] and not plural(g["name"])]
    for g in people:
        del g["evidence"]
        forms = [g["name"]] + g["aliases"]
        top = max(forms, key=lambda f: (stats[f]["count"], len(f)))
        titled = [f for f in forms if re.match(_HONORIFIC + r"\s", f)
                  and 2 * stats[f]["count"] >= stats[top]["count"]]
        g["name"] = max(titled, key=lambda f: (stats[f]["count"], len(f))) if titled else top
        g["aliases"] = sorted(f for f in forms if f != g["name"])
    people.sort(key=lambda g: (-g["count"], g["name"]))
    return people


# ---------------------------------------------------------------- phone pack
def _sample(items, k):
    if len(items) <= k:
        return items
    return [items[round(i * (len(items) - 1) / (k - 1))] for i in range(k)]


def _score(text, quoted, who, weight):
    n = len(text.split())
    s = sum(weight[p] for p in who) + 0.01
    if n < 6 or n > 60:
        s *= 0.2
    if quoted:
        s *= 0.2                           # dialogue: narrative tells the story better
    return s


def build_phone_pack(epub_path):
    chapters = read_book(epub_path)
    scanned, stats = _scan(chapters)
    people = find_people(chapters, (scanned, stats))
    form_to = {}
    for p in people:
        for f in [p["name"]] + p["aliases"]:
            form_to[f] = p["name"]
    weight = {p["name"]: math.log(1 + p["count"]) for p in people}
    notes = {p["name"]: [] for p in people}

    out_chapters = []
    for ch, sents in zip(chapters, scanned):
        _, total = _offsets(ch["paragraphs"])
        scored = []
        for (pi, s, e, text, quoted, forms) in sents:
            who = sorted({form_to[f] for f in forms if f in form_to})
            scored.append((pi, e / total, text, _score(text, quoted, who, weight)))
            for name in who:
                notes[name].append({"href": ch["href"], "at": e / total, "text": text})
        parts = []
        k = 0
        for part in split_parts(ch["paragraphs"]):
            mine = []
            while k < len(scored) and scored[k][0] <= part["last"]:
                mine.append(scored[k])
                k += 1
            best = sorted(sorted(mine, key=lambda x: -x[3])[:RECAP_PER_PART], key=lambda x: x[1])
            parts.append({"start": part["start"], "end": part["end"],
                          "recap": [{"text": x[2], "at": x[1]} for x in best]})
        top = max(scored, key=lambda x: x[3]) if scored else None
        out_chapters.append({"href": ch["href"], "title": ch["title"],
                             "line": {"text": top[2] if top else ch["title"], "at": 1.0}, "parts": parts})

    out_people = []
    for p in people:
        ns = notes[p["name"]]
        if not ns:
            continue
        kept = [ns[0]] + _sample(ns[1:], NOTES_PER_PERSON - 1)
        out_people.append({"name": p["name"], "aliases": p["aliases"],
                           "notes": [dict(n, kind="intro" if i == 0 else "mention") for i, n in enumerate(kept)]})
    return {"version": 1, "source": "phone", "builder": BUILDER,
            "book": {"file": os.path.basename(epub_path), "size": os.path.getsize(epub_path)},
            "chapters": out_chapters, "people": out_people}


# ---------------------------------------------------------------- format + lookup
def _frac(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x <= 1


def validate_pack(p):
    """[] if p is a well-formed v1 pack, else a list of problems."""
    if not isinstance(p, dict):
        return ["not an object"]
    errs = []
    if p.get("version") != 1:
        errs.append("version must be 1")
    if p.get("source") not in ("phone", "mac"):
        errs.append("source must be phone or mac")
    b = p.get("book")
    if not (isinstance(b, dict) and isinstance(b.get("file"), str) and isinstance(b.get("size"), int)):
        errs.append("book needs file + size")
    chs = p.get("chapters")
    if not isinstance(chs, list):
        errs.append("chapters must be a list")
        chs = []
    for i, ch in enumerate(chs):
        w = "chapters[%d]" % i
        if not (isinstance(ch, dict) and isinstance(ch.get("href"), str) and isinstance(ch.get("title"), str)):
            errs.append(w + ": href + title")
            continue
        ln = ch.get("line")
        if not (isinstance(ln, dict) and isinstance(ln.get("text"), str) and _frac(ln.get("at"))):
            errs.append(w + ".line")
        parts = ch.get("parts")
        if not isinstance(parts, list):
            errs.append(w + ".parts")
            continue
        for j, part in enumerate(parts):
            if not (isinstance(part, dict) and _frac(part.get("start")) and _frac(part.get("end"))
                    and isinstance(part.get("recap"), list)):
                errs.append("%s.parts[%d]" % (w, j))
                continue
            for q in part["recap"]:
                if not (isinstance(q, dict) and isinstance(q.get("text"), str) and _frac(q.get("at"))):
                    errs.append("%s.parts[%d].recap" % (w, j))
    ppl = p.get("people")
    if not isinstance(ppl, list):
        errs.append("people must be a list")
        ppl = []
    for i, person in enumerate(ppl):
        w = "people[%d]" % i
        if not (isinstance(person, dict) and isinstance(person.get("name"), str)
                and isinstance(person.get("aliases"), list) and isinstance(person.get("notes"), list)):
            errs.append(w)
            continue
        for n in person["notes"]:
            if not (isinstance(n, dict) and isinstance(n.get("href"), str) and _frac(n.get("at"))
                    and isinstance(n.get("text"), str) and n.get("kind") in ("intro", "mention", "fact")):
                errs.append(w + ".notes")
    return errs


def book_id(name):
    """Same id as the shells (bookos.py, MainActivity): SHA-1 of the file name, 12 hex."""
    return hashlib.sha1(name.encode("utf-8")).hexdigest()[:12]


def mac_pack_path(books_dir, name):
    return os.path.join(books_dir, os.path.splitext(name)[0] + ".pack.json")


def phone_pack_path(packs_dir, name):
    return os.path.join(packs_dir, book_id(name) + ".json")


def load_pack(path):
    """The pack at path if it exists and is valid, else None."""
    try:
        with open(path, encoding="utf-8") as fh:
            p = json.load(fh)
    except (OSError, ValueError):
        return None
    return p if not validate_pack(p) else None


def pack_for(books_dir, packs_dir, name):
    """The pack the reader should use for book file `name`: the Mac's, else the phone's, else None."""
    return load_pack(mac_pack_path(books_dir, name)) or load_pack(phone_pack_path(packs_dir, name))
