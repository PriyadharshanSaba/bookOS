"""bookOS Notes AC6: rules first, then nearest-neighbour memory; unsure -> unsorted.

Uses real bge-small vectors stored in fixtures/bge-small-vectors.json (computed
once with llama-embedding on aarch64), so it runs on the Mac without the model.
Run on the Mac:  python3 -m unittest discover -s linux/tests
"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))

import notes_sort as ns  # noqa: E402

HELDOUT = ns.load(os.path.join(HERE, "..", "notes-heldout.tsv"))
ORIGINAL = ns.load(os.path.join(HERE, "..", "notes-probe.tsv"))


class RulesTest(unittest.TestCase):
    def test_rules_never_misfile_heldout(self):
        wrong = [(lab, ns.rules(t), t) for lab, t in HELDOUT if ns.rules(t) not in (None, lab)]
        self.assertEqual(wrong, [])

    def test_rules_file_most_heldout(self):
        self.assertGreaterEqual(sum(ns.rules(t) is not None for _, t in HELDOUT), 18)

    def test_intent_beats_money_words(self):
        self.assertEqual(ns.rules("remind me to pay the electricity bill on monday"), "todo")


class KnnTest(unittest.TestCase):
    MEM = [("todo", [1.0, 0.0]), ("todo", [0.9, 0.1]), ("idea", [0.0, 1.0])]

    def test_majority_of_nearest(self):
        self.assertEqual(ns.knn([0.95, 0.05], self.MEM)[0], "todo")

    def test_too_dissimilar_is_unsorted(self):
        label, best = ns.knn([0.0, 0.0], self.MEM, min_sim=0.5)
        self.assertIsNone(label)

    def test_sort_note_falls_back_to_memory(self):
        self.assertEqual(ns.sort_note("hmm", [0.0, 1.0], self.MEM), ("idea", "memory"))
        self.assertEqual(ns.sort_note("Paid 300 rupees for lunch", [0.0, 1.0], self.MEM), ("expense", "rule"))


class RealVectorsTest(unittest.TestCase):
    def test_rules_plus_memory_on_heldout(self):
        with open(os.path.join(HERE, "fixtures", "bge-small-vectors.json")) as fh:
            vec = json.load(fh)["vectors"]
        memory = [(lab, vec[t]) for lab, t in list(ns.SEEDS) + ORIGINAL]
        right = sum(ns.sort_note(t, vec[t], memory)[0] == lab for lab, t in HELDOUT)
        self.assertGreaterEqual(right, 22)


if __name__ == "__main__":
    unittest.main()
