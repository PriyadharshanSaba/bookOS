#!/usr/bin/env python3
"""Book pack probe (Mac): which local model should write book packs, and how fast?

Measures, per candidate model, on a real novel:
  - speed: prompt tokens/s, output tokens/s, seconds per part, projected whole book
  - trust: names the model returned that do not appear in the part's text
           (dropped by code, counted here: the hallucination measure)
  - quality: a readable report of every summary and person, for a human to judge

Pipeline (the approved design, minus the phone):
  EPUB -> chapters (spine order) -> parts of ~PART_WORDS words (paragraph boundaries)
  -> llama-server, one request per part, JSON-schema constrained:
       {"summary": "...", "people": [{"name", "aliases", "fact"}]}
  -> code check: every alias must occur in the part's text, else dropped
  -> one line per chapter from its part summaries

Usage:
  scripts/bookpack-probe.py BOOK.epub MODEL.gguf [--parts N] [--out DIR]
Writes DIR/<model>.pack.json and DIR/<model>.report.txt (default logs/bookpack-probe).
"""
import argparse
import html.parser
import json
import os
import posixpath
import re
import subprocess
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

PART_WORDS = 1500
MIN_CHAPTER_WORDS = 200        # skips title page, imprint, colophon, ToC
PORT = 8089
CTX = 8192

# ---------- EPUB -> chapters ----------
BLOCK = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "br", "tr", "section"}


class _Text(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.paras, self.cur, self.title, self._h, self._skip = [], [], "", False, 0
        self.matter = ""           # body epub:type, e.g. "backmatter" (licence, colophon)

    def handle_starttag(self, tag, attrs):
        if tag == "body":
            self.matter = dict(attrs).get("epub:type", "")
        if tag in ("script", "style", "head"):
            self._skip += 1
        if tag in BLOCK:
            self._flush()
        if tag in ("h1", "h2", "h3") and not self.title:
            self._h = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self._skip -= 1
        if tag in BLOCK:
            if self._h and self.cur:
                self.title = " ".join("".join(self.cur).split())
            self._h = False if tag in ("h1", "h2", "h3") else self._h
            self._flush()

    def handle_data(self, data):
        if not self._skip:
            self.cur.append(data)

    def _flush(self):
        t = " ".join("".join(self.cur).split())
        if t:
            self.paras.append(t)
        self.cur = []


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def read_epub(path):
    """[(title, [paragraph, ...]), ...] in reading order."""
    z = zipfile.ZipFile(path)
    cont = ET.fromstring(z.read("META-INF/container.xml"))
    opf_path = next(e.get("full-path") for e in cont.iter() if _local(e.tag) == "rootfile")
    opf = ET.fromstring(z.read(opf_path))
    base = posixpath.dirname(opf_path)
    manifest = {e.get("id"): e.get("href") for e in opf.iter() if _local(e.tag) == "item"}
    chapters = []
    for ref in (e for e in opf.iter() if _local(e.tag) == "itemref"):
        href = manifest.get(ref.get("idref"))
        if not href:
            continue
        p = _Text()
        p.feed(z.read(posixpath.normpath(posixpath.join(base, href))).decode("utf-8", "replace"))
        p._flush()
        words = sum(len(x.split()) for x in p.paras)
        if re.search(r"\b(front|back)matter\b", p.matter):
            continue
        if words >= MIN_CHAPTER_WORDS:
            chapters.append((p.title or href, p.paras))
    return chapters


def split_parts(paras, target=PART_WORDS):
    """Paragraph-aligned parts of ~target words; a short tail joins the previous part."""
    parts, cur, n = [], [], 0
    for para in paras:
        cur.append(para)
        n += len(para.split())
        if n >= target:
            parts.append(cur)
            cur, n = [], 0
    if cur:
        if parts and n < target // 3:
            parts[-1].extend(cur)
        else:
            parts.append(cur)
    return ["\n\n".join(p) for p in parts]


# ---------- model ----------
PART_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string", "maxLength": 240},
        "people": {
            "type": "array",
            "maxItems": 8,
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "maxLength": 60},
                    "aliases": {"type": "array", "items": {"type": "string", "maxLength": 40}, "maxItems": 4},
                    "fact": {"type": "string", "maxLength": 120},
                },
                "required": ["name", "aliases", "fact"],
            },
        },
    },
    "required": ["summary", "people"],
}
CHAPTER_SCHEMA = {"type": "object", "properties": {"line": {"type": "string", "maxLength": 200}}, "required": ["line"]}

PART_PROMPT = """You help a reader remember a novel. Below is one part of it.
Use ONLY this text. Never use outside knowledge of the book; never mention anything that happens later.

Return JSON:
- "summary": one sentence (at most 30 words): what happens in this part.
- "people": the characters who act or speak in this part (at most 8, most important first). For each:
  - "name": their fullest name. If they are one of the KNOWN PEOPLE, use exactly that name.
  - "aliases": how this part refers to them, copied exactly from the text (e.g. "Lizzy", "Mr. Darcy").
  - "fact": one short fact about them learned from this part (at most 15 words).

KNOWN PEOPLE so far: {known}

TEXT:
{text}"""

CHAPTER_PROMPT = """Below are the summaries of the parts of one chapter of a novel, in order.
Write one line (at most 25 words) saying what happens in the chapter. Use only these summaries.
Return JSON: {{"line": "..."}}

{summaries}"""


class Server:
    def __init__(self, model):
        self.log = open(os.path.join(os.path.dirname(model), "..", "server.log"), "w")
        self.p = subprocess.Popen(
            ["llama-server", "-m", model, "-c", str(CTX), "--port", str(PORT), "-ngl", "99",
             "--temp", "0", "--no-webui"], stdout=self.log, stderr=subprocess.STDOUT)
        t0 = time.time()
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=2) as r:
                    if r.status == 200:
                        break
            except OSError:
                pass
            if self.p.poll() is not None:
                sys.exit("llama-server exited; see cache/bookpack/server.log")
            time.sleep(0.5)
        self.load_s = time.time() - t0

    def ask(self, prompt, schema, max_tokens):
        body = {
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0, "max_tokens": max_tokens,
            "chat_template_kwargs": {"enable_thinking": False},   # Qwen3: no <think>; others ignore it
            "response_format": {"type": "json_schema", "json_schema": {"name": "out", "schema": schema}},
        }
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}/v1/chat/completions",
                                     data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        t0 = time.time()
        with urllib.request.urlopen(req, timeout=600) as r:
            res = json.load(r)
        wall = time.time() - t0
        t = res.get("timings", {})
        try:
            out = json.loads(res["choices"][0]["message"]["content"])
        except ValueError:      # cut off at max_tokens: a failed part, counted
            out = None
        return out, {
            "wall": wall, "pp_n": t.get("prompt_n", 0), "pp_ms": t.get("prompt_ms", 0),
            "tg_n": t.get("predicted_n", 0), "tg_ms": t.get("predicted_ms", 0)}

    def close(self):
        self.p.terminate()
        self.p.wait()
        self.log.close()


# ---------- code check ----------
def check_people(people, text, known):
    """Keep aliases that occur in the text; drop a person with none. Returns (kept, dropped)."""
    kept, dropped = [], []
    for person in people:
        name = person.get("name", "").strip()
        aliases = [a.strip() for a in person.get("aliases", []) if a.strip()]
        found = [a for a in aliases if a in text]
        if name in text and name not in found:
            found.append(name)
        bad = [a for a in aliases if a not in text]
        dropped.extend(bad)
        if not found:
            if name and name not in known and name not in bad:
                dropped.append(name)
            continue
        kept.append({"name": name, "aliases": found, "fact": person.get("fact", "").strip()})
    return kept, dropped


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("book")
    ap.add_argument("model")
    ap.add_argument("--parts", type=int, default=0, help="stop after N parts (0 = whole book)")
    ap.add_argument("--out", default="logs/bookpack-probe")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    tag = os.path.basename(a.model).replace(".gguf", "")

    chapters = read_epub(a.book)
    plan = [(ci, title, split_parts(paras)) for ci, (title, paras) in enumerate(chapters)]
    total_parts = sum(len(p) for _, _, p in plan)
    total_words = sum(len(x.split()) for _, paras in chapters for x in paras)
    print(f"{os.path.basename(a.book)}: {len(chapters)} chapters, {total_parts} parts, {total_words} words")

    srv = Server(a.model)
    print(f"{tag}: server up in {srv.load_s:.1f}s")
    known, pack, report = {}, {"model": tag, "source": "mac", "chapters": []}, []
    agg = {"wall": 0, "pp_n": 0, "pp_ms": 0, "tg_n": 0, "tg_ms": 0, "parts": 0,
           "people": 0, "dropped": 0, "aliases": 0, "failed": 0}
    done = False
    try:
        for ci, title, parts in plan:
            ch = {"title": title, "parts": []}
            for pi, text in enumerate(parts):
                names = ", ".join(sorted(known)) or "(none yet)"
                out, tm = srv.ask(PART_PROMPT.format(known=names, text=text), PART_SCHEMA, 700)
                if out is None:
                    agg["failed"] += 1
                    out = {"summary": "", "people": []}
                kept, dropped = check_people(out.get("people", []), text, known)
                for person in kept:
                    known.setdefault(person["name"], set()).update(person["aliases"])
                ch["parts"].append({"summary": out.get("summary", "").strip(), "people": kept})
                for k in ("wall", "pp_n", "pp_ms", "tg_n", "tg_ms"):
                    agg[k] += tm[k]
                agg["parts"] += 1
                agg["people"] += len(kept)
                agg["aliases"] += sum(len(p.get("aliases", [])) for p in out.get("people", []))
                agg["dropped"] += len(dropped)
                print(f"  ch{ci:02d}.{pi} {tm['wall']:5.1f}s  pp {tm['pp_n']:5d} tok  tg {tm['tg_n']:3d} tok"
                      f"  people {len(kept)}  dropped {dropped or '-'}", flush=True)
                report.append(f"[ch{ci:02d}.{pi}] {out.get('summary', '')}")
                for person in kept:
                    report.append(f"    - {person['name']} ({', '.join(person['aliases'])}): {person['fact']}")
                if dropped:
                    report.append(f"    ! dropped (not in text): {dropped}")
                if a.parts and agg["parts"] >= a.parts:
                    done = True
                    break
            if ch["parts"]:
                sums = "\n".join(f"- {p['summary']}" for p in ch["parts"])
                out, tm = srv.ask(CHAPTER_PROMPT.format(summaries=sums), CHAPTER_SCHEMA, 120)
                out = out or {"line": ""}
                ch["line"] = out.get("line", "").strip()
                agg["wall"] += tm["wall"]
                report.append(f"== {title}: {ch['line']}")
                pack["chapters"].append(ch)
            if done:
                break
    finally:
        srv.close()

    pack["people"] = {n: sorted(v) for n, v in known.items()}
    with open(os.path.join(a.out, tag + ".pack.json"), "w") as f:
        json.dump(pack, f, indent=1, ensure_ascii=False)
    n = agg["parts"]
    pp = agg["pp_n"] / (agg["pp_ms"] / 1000) if agg["pp_ms"] else 0
    tg = agg["tg_n"] / (agg["tg_ms"] / 1000) if agg["tg_ms"] else 0
    per = agg["wall"] / n if n else 0
    summary = [
        f"model {tag}",
        f"parts {n}/{total_parts}   wall {agg['wall']:.0f}s   {per:.1f}s/part"
        f"   projected whole book {per * total_parts / 60:.1f} min",
        f"prompt {pp:.0f} tok/s   output {tg:.1f} tok/s",
        f"people kept {agg['people']}   aliases returned {agg['aliases']}"
        f"   dropped by code {agg['dropped']} ({100 * agg['dropped'] / max(1, agg['aliases']):.1f}%)",
        f"distinct people {len(known)}   failed parts (bad JSON) {agg['failed']}",
    ]
    with open(os.path.join(a.out, tag + ".report.txt"), "w") as f:
        f.write("\n".join(summary) + "\n\n" + "\n".join(report) + "\n\nPEOPLE\n")
        for name, al in sorted(known.items()):
            f.write(f"  {name}: {', '.join(sorted(al))}\n")
    print("\n".join(summary))


if __name__ == "__main__":
    main()
