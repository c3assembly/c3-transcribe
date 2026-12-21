"""Checks the hand-checked accuracy test: the names score (accuracy.py) and the draft (make_reference.py).

    python -m unittest discover -s tests -v

No network, no API keys, no audio.
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import accuracy  # noqa: E402
import make_reference  # noqa: E402


class NameTests(unittest.TestCase):
    TERMS = ["Lorne", "C3 Church", "Nipawin"]

    def test_counts_each_name_said_and_how_many_the_model_got(self):
        ref = "and pastor lorne said c three church is great lorne amen"
        hyp = "and pastor lauren said C3 Church is great Lorne amen"
        found, total, missed = accuracy.name_hits(ref, hyp, self.TERMS)
        self.assertEqual((found, total), (2, 3))
        self.assertEqual(missed, ["lorne"])

    def test_a_name_said_once_but_written_twice_counts_once(self):
        self.assertEqual(accuracy.name_hits("lorne", "lorne lorne", self.TERMS)[:2], (1, 1))

    def test_no_names_in_the_clip(self):
        self.assertEqual(accuracy.name_hits("hello there", "hello there", self.TERMS), (0, 0, []))

    def test_reads_the_glossary_without_comments(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "glossary.txt"
            f.write_text("# header\nC3\n\nLorne   # pastor\n# Tebbett\n", encoding="utf-8")
            self.assertEqual(accuracy.read_terms(f), ["C3", "Lorne"])
            self.assertEqual(accuracy.read_terms(Path(tmp) / "missing.txt"), [])


class DraftTests(unittest.TestCase):
    def test_marks_where_the_two_models_disagree(self):
        text, marks = make_reference.draft("and pastor lauren said".split(), "and pastor lorne said".split(),
                                           "NEMOTRON")
        self.assertEqual(text, "and pastor [DEEPGRAM: lauren | NEMOTRON: lorne] said")
        self.assertEqual(marks, 1)

    def test_a_word_only_one_model_heard(self):
        text, _ = make_reference.draft("so we".split(), "so so we".split(), "NEMOTRON")
        self.assertIn("[DEEPGRAM: (nothing) | NEMOTRON: so]", text)


if __name__ == "__main__":
    unittest.main()
