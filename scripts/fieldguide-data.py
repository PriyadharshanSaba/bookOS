#!/usr/bin/env python3
"""Build the bookOS field guide data (app/assets/ui/fieldguide/animals.json).

Runs on the Mac, once; the phone stays offline. Input: fieldguide-animals.txt
(class | name | Wikipedia title). For each animal:
  - Wikipedia: short description + lead paragraph (CC BY-SA 4.0)
  - Wikidata claims: scientific name (P225), IUCN status (P141)   (CC0)
Standard library only. Only animal names are sent, under a generic client name.
Polite to the Wikimedia APIs: batched (20 titles / 50 items per request), 1 s
between requests, Retry-After honoured, responses cached in cache/fieldguide/.
"""
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "fieldguide-animals.txt")
STATS = os.path.join(HERE, "fieldguide-stats.txt")   # hand-compiled: weight | habitat | lifespan
OUT = os.path.join(HERE, "..", "app", "assets", "ui", "fieldguide", "animals.json")
CACHE = os.path.join(HERE, "..", "cache", "fieldguide")
UA = {"User-Agent": "bookOS-fieldguide-builder/1.0 (offline e-reader field guide)"}

IUCN = {  # Wikidata items for IUCN Red List categories
    "Q211005": "LC", "Q719675": "NT", "Q278113": "VU", "Q11394": "EN", "Q96377276": "EN",
    "Q219127": "CR", "Q239509": "EW", "Q237350": "EX", "Q3245245": "DD",
}


def get_json(url):
    os.makedirs(CACHE, exist_ok=True)
    cached = os.path.join(CACHE, hashlib.sha1(url.encode()).hexdigest() + ".json")
    if os.path.exists(cached):
        with open(cached, encoding="utf-8") as fh:
            return json.load(fh)
    for attempt in range(5):
        time.sleep(1)  # at most one request per second
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                data = json.load(r)
            with open(cached, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            return data
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500:
                raise
            wait = int(e.headers.get("Retry-After") or 0) or 10 * (attempt + 1)
            print("  HTTP %d, waiting %d s" % (e.code, wait), file=sys.stderr)
            time.sleep(wait)
        except urllib.error.URLError:
            time.sleep(5 * (attempt + 1))
    raise RuntimeError("failed: " + url)


def wiki_batch(titles):
    """Lead extract, short description and Wikidata id for up to 20 titles,
    keyed by the title we asked for (after normalisation and redirects)."""
    q = urllib.parse.urlencode({
        "action": "query", "format": "json", "formatversion": "2", "redirects": "1",
        "prop": "extracts|description|pageprops|info", "inprop": "url",
        "exintro": "1", "explaintext": "1", "exlimit": "20",
        "ppprop": "wikibase_item|disambiguation", "titles": "|".join(titles)})
    d = get_json("https://en.wikipedia.org/w/api.php?" + q)["query"]
    alias = {}
    for m in d.get("normalized", []) + d.get("redirects", []):
        alias[m["from"]] = m["to"]
    pages = {p["title"]: p for p in d.get("pages", [])}
    out = {}
    for t in titles:
        final = t
        while final in alias:
            final = alias[final]
        out[t] = pages.get(final)
    return out


def read_list():
    rows = []
    with open(SRC, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = [p.strip() for p in line.split("|")]
            cls, name = parts[0], parts[1]
            title = parts[2] if len(parts) > 2 and parts[2] else name
            rows.append((cls, name, title))
    return rows


def read_stats():
    out = {}
    with open(STATS, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            name, weight, habitat, life = [p.strip() for p in line.split("|")]
            out[name] = {"weight": weight, "habitat": habitat, "life": life}
    return out


def claim_value(entity, prop):
    """Value of the best statement: preferred rank first, never deprecated."""
    claims = [c for c in entity.get("claims", {}).get(prop, []) if c.get("rank") != "deprecated"]
    claims.sort(key=lambda c: c.get("rank") != "preferred")
    for c in claims:
        v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(v, str):
            return v
        if isinstance(v, dict) and "id" in v:
            return v["id"]
    return None


def main():
    rows = read_list()
    animals, problems = [], []
    pages = {}
    titles = [t for _, _, t in rows]
    for k in range(0, len(titles), 20):
        pages.update(wiki_batch(titles[k:k + 20]))
    for i, (cls, name, title) in enumerate(rows, 1):
        p = pages.get(title)
        if not p or p.get("missing"):
            problems.append("%03d %s: no Wikipedia page '%s'" % (i, name, title))
            continue
        props = p.get("pageprops", {})
        if "disambiguation" in props:
            problems.append("%03d %s: '%s' is a disambiguation page" % (i, name, title))
            continue
        animals.append({
            "n": i, "name": name, "cls": cls,
            "desc": p.get("description", ""),
            "text": p.get("extract", "").strip(),
            "wiki": p["title"],
            "url": p.get("fullurl", ""),
            "qid": props.get("wikibase_item", ""),
        })
        print("%03d %-28s -> %s" % (i, name, p["title"]), file=sys.stderr)

    # Wikidata in batches of 50: scientific name + IUCN status.
    qids = [a["qid"] for a in animals if a["qid"]]
    ents = {}
    def fetch(ids):
        for k in range(0, len(ids), 50):
            d = get_json("https://www.wikidata.org/w/api.php?action=wbgetentities&props=claims&format=json&ids=" + "|".join(ids[k:k + 50]))
            ents.update(d.get("entities", {}))
    fetch(qids)
    # IUCN often assesses the species, not the subspecies (Bengal tiger, Indian
    # elephant): fall back to the parent taxon's status (P171).
    parents = {}
    for a in animals:
        e = ents.get(a["qid"], {})
        if not claim_value(e, "P141") and claim_value(e, "P171"):
            parents[a["qid"]] = claim_value(e, "P171")
    fetch(sorted(set(parents.values()) - set(ents)))
    REGION = ("India", "Indian", "South Asia", "Himalaya", "subcontinent", "Bengal", "Sri Lanka", "Andaman")
    for a in animals:
        qid = a.pop("qid")
        e = ents.get(qid, {})
        a["sci"] = claim_value(e, "P225") or ""
        status = claim_value(e, "P141") or claim_value(ents.get(parents.get(qid, ""), {}), "P141") or ""
        a["iucn"] = IUCN.get(status, "")
        if status and not a["iucn"]:
            problems.append("%03d %s: unknown IUCN item %s" % (a["n"], a["name"], status))
        if not any(w in a["text"] for w in REGION):
            print("  check region: %03d %s (%s)" % (a["n"], a["name"], a["wiki"]), file=sys.stderr)

    stats = read_stats()
    for a in animals:
        st = stats.pop(a["name"], None)
        if st is None:
            problems.append("%03d %s: no line in fieldguide-stats.txt" % (a["n"], a["name"]))
        else:
            a.update(st)
    for name in stats:
        problems.append("fieldguide-stats.txt: '%s' matches no animal" % name)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    data = {
        "title": "Animals of India",
        "built": time.strftime("%Y-%m-%d"),
        "license": "Text from Wikipedia (CC BY-SA 4.0); facts from Wikidata (CC0).",
        "stats_note": "Weight, habitat and lifespan: approximate, wild adults.",
        "animals": animals,
    }
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
    print("\nwrote %s: %d animals, %d KB" % (os.path.relpath(OUT), len(animals), os.path.getsize(OUT) // 1024), file=sys.stderr)
    if problems:
        print("\nPROBLEMS:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
