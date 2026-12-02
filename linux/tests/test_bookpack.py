"""bookOS Recap + Who's who: book packs (linux/bookpack.py). AC1-AC6, AC9, AC15.

A tiny EPUB is built in the test (zipfile), so no book is committed.
Run on the Mac:  python3 -m unittest discover -s linux/tests
"""
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import bookpack  # noqa: E402

CONTAINER = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""


def opf(items):
    man = "".join('<item id="%s" href="text/%s.xhtml" media-type="application/xhtml+xml"/>' % (i, i) for i in items)
    spine = "".join('<itemref idref="%s"/>' % i for i in items)
    return ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Test</dc:title></metadata>'
            '<manifest>%s</manifest><spine>%s</spine></package>' % (man, spine))


def xhtml(title, paras, matter="bodymatter"):
    body = "".join("<p>%s</p>" % p for p in paras)
    return ('<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml" '
            'xmlns:epub="http://www.idpf.org/2007/ops"><head><title>%s</title>'
            '<style>p { color: red }</style><script>var x = 1;</script></head>'
            '<body epub:type="%s"><section><h2>%s</h2>%s</section></body></html>' % (title, matter, title, body))


CH1 = [
    "It was a fine morning in London when the news reached the village.",
    "“I shall go,” said Elizabeth, “whatever my mother thinks.”",
    "Mr. Darcy arrived at Netherfield late in the evening, and nobody spoke to him.",
    "However pleasant the evening, Elizabeth would not dance with Mr. Darcy.",
    "Darcy stood alone by the window of Netherfield, looking at London on the map.",
    "Mrs. Bennet was delighted.",
]
CH2 = [
    "Elizabeth walked to Netherfield through the mud.",
    "“You are wet,” cried Darcy.",
    "Mr. Darcy then proposed, and Elizabeth refused him at once.",
]


def make_epub(path, chapters=None):
    """chapters: [(id, title, paragraphs, matter)] in spine order."""
    if chapters is None:
        chapters = [
            ("titlepage", "Test", ["Test", "A novel"], "frontmatter"),
            ("ch1", "I", CH1, "bodymatter"),
            ("ch2", "II", CH2, "bodymatter"),
            ("colophon", "Colophon", ["Set in Georgia by nobody in particular."], "backmatter"),
        ]
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("OEBPS/content.opf", opf([c[0] for c in chapters]))
        for cid, title, paras, matter in chapters:
            z.writestr("OEBPS/text/%s.xhtml" % cid, xhtml(title, paras, matter))
    return path


def chapter_text(ch):
    return bookpack.chapter_text(ch["paragraphs"])


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.epub = make_epub(os.path.join(self.tmp.name, "Test Book.epub"))

    def tearDown(self):
        self.tmp.cleanup()


class ReadBookTest(Base):                                                    # AC1
    def test_chapters_in_spine_order_with_zip_hrefs(self):
        chs = bookpack.read_book(self.epub)
        self.assertEqual([c["href"] for c in chs], ["OEBPS/text/ch1.xhtml", "OEBPS/text/ch2.xhtml"])
        self.assertEqual([c["title"] for c in chs], ["I", "II"])
        self.assertEqual(chs[0]["paragraphs"][1], CH1[0])     # [0] is the heading

    def test_head_script_style_ignored_and_matter_skipped(self):
        text = json.dumps(bookpack.read_book(self.epub))
        for junk in ("color: red", "var x", "Colophon", "A novel"):
            self.assertNotIn(junk, text)


class SplitPartsTest(unittest.TestCase):                                     # AC2
    def paras(self, n, words=400):
        return [" ".join(["word%d" % i] * words) for i in range(n)]

    def check_contiguous(self, parts, paras):
        self.assertEqual(parts[0]["start"], 0.0)
        self.assertEqual(parts[-1]["end"], 1.0)
        for a, b in zip(parts, parts[1:]):
            self.assertAlmostEqual(a["end"], b["start"])
        text = bookpack.chapter_text(paras)
        for p in parts:   # start/end really are where the part's text sits in the chapter
            i = text.index(p["text"])
            self.assertAlmostEqual(i / len(text), p["start"], places=6)

    def test_paragraph_aligned_parts(self):
        paras = self.paras(10)                       # 4000 words -> 1600 + 1600 + 800
        parts = bookpack.split_parts(paras)
        self.assertEqual([len(p["text"].split()) for p in parts], [1600, 1600, 800])
        self.check_contiguous(parts, paras)

    def test_short_tail_joins_previous(self):
        paras = self.paras(5)                        # 1600 + 400 -> one part of 2000
        parts = bookpack.split_parts(paras)
        self.assertEqual(len(parts), 1)
        self.check_contiguous(parts, paras)


class FindPeopleTest(Base):                                                  # AC3
    def test_people_need_evidence_and_two_mentions(self):
        people = {p["name"]: p for p in bookpack.find_people(bookpack.read_book(self.epub))}
        self.assertEqual(set(people), {"Mr. Darcy", "Elizabeth"})
        self.assertIn("Darcy", people["Mr. Darcy"]["aliases"])
        for not_people in ("London", "Netherfield", "However", "It", "I", "Mrs. Bennet"):
            self.assertNotIn(not_people, people)

    def test_real_book_shapes(self):
        """Regressions found on Pride and Prejudice: pronouns after a quote,
        possessives, titles before an honorific, an alias shared by a rare form."""
        paras = [
            "“Yes,” said he. “You must come to the ball. She will be there.”",
            "“Do you?” said she. “They are all invited.”",
            "Mr. Darcy’s horse was ready, and Mr. Darcy rode to town.",
            "The letter was from the Right Honourable Lady Catherine, who wrote often.",
            "Lady Catherine replied at once, and Lady Catherine was angry.",
            "Darcy said nothing. “Come,” said Darcy, and Mr. Fitzwilliam Darcy left.",
            "Miss Darcy waved at Mr. Darcy once.",
        ] + ["Mr. Darcy walked to the house again, and Darcy smiled."] * 6
        epub = make_epub(os.path.join(self.tmp.name, "shapes.epub"), [("c1", "One", paras, "bodymatter")])
        people = {p["name"]: p for p in bookpack.find_people(bookpack.read_book(epub))}
        for not_people in ("He", "She", "You", "They", "Do", "Yes", "Come",
                           "Mr. Darcy’s", "Right Honourable Lady Catherine"):
            self.assertNotIn(not_people, people)
        self.assertIn("Lady Catherine", people)
        darcy = next(p for p in people.values() if "Darcy" in p["aliases"] or p["name"] == "Mr. Darcy")
        self.assertIn("Mr. Darcy", [darcy["name"]] + darcy["aliases"])
        self.assertIn("Darcy", darcy["aliases"])            # the common form wins over rare Miss Darcy

    def test_merges_follow_usage_and_noise_is_dropped(self):
        paras = (["Elizabeth smiled, and Elizabeth said nothing to anyone at all."] * 8
                 + ["Miss Elizabeth Bennet was announced.", "Miss Bennet came in.", "Miss Bennet sat down.",
                    "Mary read, and Mary said it was very fine indeed.", "Mary played.",
                    "Miss Mary King was rich, said Wickham.", "Mary King left.",
                    "The Miss Bennets were there.", "The Miss Bennets left.",
                    "Passing through Meryton, thought she, is easy.", "Meryton was busy, said Kitty.",
                    "Her Ladyship said so.", "Her Ladyship said no.", "Lady Lucas came. Lady Lucas went.",
                    "They walked to St. James and back.", "St. James was grand, said Kitty."])
        epub = make_epub(os.path.join(self.tmp.name, "noise.epub"), [("c1", "One", paras, "bodymatter")])
        people = {p["name"]: p for p in bookpack.find_people(bookpack.read_book(epub))}
        self.assertIn("Elizabeth", people)                  # most used form names the person
        self.assertIn("Mary", people)                       # not swallowed by rare "Mary King"
        for noise in ("Meryton", "Ladyship", "St. James", "James", "Miss Bennets", "Lady"):
            self.assertNotIn(noise, people)
        for p in people.values():
            self.assertNotIn("Lady", p["aliases"])

    def test_war_and_peace_shapes(self):
        """Regressions found on War and Peace (Penguin): contractions, a city that
        'continued' once, nationalities next to a speaking Emperor."""
        paras = (["‘Well, I’ve seen it,’ said Pierre. ‘So I’ll go.’", "‘But I’ve no idea,’ said Natasha. ‘Then I’ll stay.’",
                  "Natasha laughed, said Pierre, and went on.",
                  "Meanwhile and then Moscow continued to go through the motions of life.",
                  "‘You know I’ve said so,’ said Pierre.", "‘And I’ll said so,’ said Natasha."]
                 + ["By then Moscow was burning, and in Moscow the bells rang."] * 30
                 + [
                  "At once the Russian Emperor said a few words.", "Later the Russian Emperor said more.",
                  "Then the Russian army retreated, and the Russian guns were silent."])
        epub = make_epub(os.path.join(self.tmp.name, "wp.epub"), [("c1", "One", paras, "bodymatter")])
        people = {p["name"] for p in bookpack.find_people(bookpack.read_book(epub))}
        self.assertTrue({"Pierre", "Natasha"} <= people, people)
        for noise in ("I’ve", "I’ll", "Moscow", "Russian"):
            self.assertNotIn(noise, people)

    def test_a_different_title_is_a_different_person(self):
        paras = (["Wickham smiled, said Kitty, and Wickham left."] * 4
                 + ["Mr. Wickham bowed.", "Mr. Wickham sat.", "Mrs. Wickham laughed.", "Mrs. Wickham sang.",
                    "Mr. Denny came. Mr. Denny went.", "Mr. Gardiner came. Mr. Gardiner went.",
                    "Then Mr said nothing."])
        epub = make_epub(os.path.join(self.tmp.name, "titles.epub"), [("c1", "One", paras, "bodymatter")])
        people = bookpack.find_people(bookpack.read_book(epub))
        forms = {p["name"]: set([p["name"]] + p["aliases"]) for p in people}
        wick = next(f for f in forms.values() if "Mr. Wickham" in f)
        self.assertNotIn("Mrs. Wickham", wick)
        for f in forms.values():
            self.assertNotIn("Mr", f)
            self.assertFalse({"Mr. Denny", "Mr. Gardiner"} <= f)


class PhonePackTest(Base):
    def setUp(self):
        super().setUp()
        self.pack = bookpack.build_phone_pack(self.epub)
        self.chapters = {c["href"]: c for c in bookpack.read_book(self.epub)}

    def test_recap_quotes_are_verbatim_and_positioned(self):                 # AC4
        for ch in self.pack["chapters"]:
            text = chapter_text(self.chapters[ch["href"]])
            self.assertEqual(ch["line"]["at"], 1.0)
            self.assertIn(ch["line"]["text"], text)
            for part in ch["parts"]:
                self.assertLessEqual(len(part["recap"]), 2)
                self.assertGreaterEqual(len(part["recap"]), 1)
                for q in part["recap"]:
                    self.assertIn(q["text"], text)
                    end = (text.index(q["text"]) + len(q["text"])) / len(text)
                    self.assertAlmostEqual(q["at"], end, places=6)
        first = self.pack["chapters"][0]["parts"][0]["recap"][0]["text"]
        self.assertFalse(first.startswith("“"), "narrative outranks dialogue: " + first)

    def test_dialogue_inside_a_long_quote_is_still_dialogue(self):          # AC4
        paras = [
            "“Mr. Darcy is here. Elizabeth must see him. Mr. Darcy and Elizabeth will talk at length today.”",
            "Mr. Darcy spoke with Elizabeth in the garden for a long while that afternoon.",
        ] + ["Elizabeth said little to Mr. Darcy."] * 3
        epub = make_epub(os.path.join(self.tmp.name, "quote.epub"), [("c1", "One", paras, "bodymatter")])
        recap = bookpack.build_phone_pack(epub)["chapters"][0]["parts"][0]["recap"]
        self.assertEqual(recap[0]["text"], paras[1])        # narrative first, though fewer names

    def test_single_quote_dialogue(self):                                    # AC4 (Penguin style)
        paras = [
            "‘Mr. Darcy is here. Elizabeth can’t see him. Mr. Darcy and Elizabeth will talk at length today.’",
            "Mr. Darcy spoke with Elizabeth in the garden for a long while that afternoon.",
        ] + ["Elizabeth said little to Mr. Darcy."] * 3
        epub = make_epub(os.path.join(self.tmp.name, "single.epub"), [("c1", "One", paras, "bodymatter")])
        recap = bookpack.build_phone_pack(epub)["chapters"][0]["parts"][0]["recap"]
        self.assertEqual(recap[0]["text"], paras[1])

    def test_people_notes(self):                                             # AC5
        people = {p["name"]: p for p in self.pack["people"]}
        eliz = people["Elizabeth"]["notes"]
        self.assertEqual(eliz[0]["kind"], "intro")
        self.assertEqual(eliz[0]["text"], CH1[1])
        self.assertTrue(all(n["kind"] == "mention" for n in eliz[1:]))
        for p in self.pack["people"]:
            names = [p["name"]] + p["aliases"]
            for n in p["notes"]:
                self.assertTrue(any(x in n["text"] for x in names), n["text"])
                self.assertIn(n["text"], chapter_text(self.chapters[n["href"]]))

    def test_notes_are_capped_and_reach_the_end(self):                       # AC5
        paras = ["Mr. Lee spoke to the crowd, number %d." % i for i in range(300)]
        epub = make_epub(os.path.join(self.tmp.name, "lee.epub"), [("c1", "One", paras, "bodymatter")])
        lee = next(p for p in bookpack.build_phone_pack(epub)["people"] if p["name"] == "Mr. Lee")
        self.assertLessEqual(len(lee["notes"]), 40)
        self.assertEqual(lee["notes"][-1]["text"], paras[-1])

    def test_pack_header(self):                                              # AC6
        self.assertEqual(self.pack["version"], 1)
        self.assertEqual(self.pack["source"], "phone")
        self.assertEqual(self.pack["book"], {"file": "Test Book.epub", "size": os.path.getsize(self.epub)})
        self.assertEqual(bookpack.validate_pack(self.pack), [])


def mac_pack():
    return {"version": 1, "source": "mac", "book": {"file": "x.epub", "size": 10},
            "chapters": [{"href": "a.xhtml", "title": "I", "line": {"text": "They meet.", "at": 1.0},
                          "parts": [{"start": 0.0, "end": 1.0, "recap": [{"text": "They meet.", "at": 1.0}]}]}],
            "people": [{"name": "Anna", "aliases": [], "notes": [
                {"href": "a.xhtml", "at": 1.0, "text": "Anna arrives.", "kind": "fact"}]}]}


class ValidateTest(unittest.TestCase):                                       # AC6
    def test_accepts_mac_pack(self):
        self.assertEqual(bookpack.validate_pack(mac_pack()), [])

    def test_rejects_malformed(self):
        bad = []
        p = mac_pack(); del p["chapters"]; bad.append(p)
        p = mac_pack(); p["source"] = "cloud"; bad.append(p)
        p = mac_pack(); p["chapters"][0]["parts"][0]["recap"][0]["at"] = 1.5; bad.append(p)
        p = mac_pack(); p["people"][0]["notes"][0]["kind"] = "gossip"; bad.append(p)
        p = mac_pack(); p["version"] = 2; bad.append(p)
        bad.append([])
        for p in bad:
            self.assertNotEqual(bookpack.validate_pack(p), [], p)


class PackForTest(unittest.TestCase):                                        # AC9
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.books = os.path.join(self.tmp.name, "Books")
        self.packs = os.path.join(self.tmp.name, "packs")
        os.makedirs(self.books); os.makedirs(self.packs)
        self.name = "x.epub"
        self.bid = bookpack.book_id(self.name)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, path, obj):
        with open(path, "w") as fh:
            fh.write(obj if isinstance(obj, str) else json.dumps(obj))

    def test_book_id_matches_the_shells(self):
        self.assertEqual(bookpack.book_id("x.epub"), "3e377c037a44")   # sha1("x.epub")[:12], as bookos.py book_id

    def test_mac_first_then_phone_then_none(self):
        self.assertIsNone(bookpack.pack_for(self.books, self.packs, self.name))
        phone = dict(mac_pack(), source="phone")
        self.put(os.path.join(self.packs, self.bid + ".json"), phone)
        self.assertEqual(bookpack.pack_for(self.books, self.packs, self.name)["source"], "phone")
        self.put(os.path.join(self.books, "x.pack.json"), mac_pack())
        self.assertEqual(bookpack.pack_for(self.books, self.packs, self.name)["source"], "mac")

    def test_invalid_mac_pack_falls_back(self):
        self.put(os.path.join(self.books, "x.pack.json"), "{not json")
        self.put(os.path.join(self.packs, self.bid + ".json"), dict(mac_pack(), source="phone"))
        self.assertEqual(bookpack.pack_for(self.books, self.packs, self.name)["source"], "phone")


class SpeedTest(unittest.TestCase):                                          # AC15
    def test_120k_words_under_15s(self):
        names = ["Mr. Hale", "Margaret", "Mr. Thornton", "Bessy", "Dixon", "Mrs. Hale"]
        para = " ".join("The mill was loud and %s said nothing at all about it." % n for n in names)
        chapters = [("c%d" % i, str(i), [para] * 20, "bodymatter") for i in range(60)]  # ~120k words
        with tempfile.TemporaryDirectory() as d:
            epub = make_epub(os.path.join(d, "big.epub"), chapters)
            t0 = time.time()
            pack = bookpack.build_phone_pack(epub)
            dt = time.time() - t0
        self.assertEqual(bookpack.validate_pack(pack), [])
        self.assertLess(dt, 15, "%.1fs" % dt)


if __name__ == "__main__":
    unittest.main()
