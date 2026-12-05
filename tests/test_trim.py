"""Checks where trim.py decides to cut. No audio, no network.

    python -m unittest discover -s tests -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import trim  # noqa: E402


def word(start, conf=0.9):
    return {"word": "x", "start": start, "end": start + 0.4, "confidence": conf}


def talk(start, seconds):
    return [word(start + i * 0.5) for i in range(int(seconds * 2))]


class TrimPlanTests(unittest.TestCase):
    def test_cuts_dead_air_but_ignores_stray_words(self):
        words = [word(5), word(20)] + talk(40, 60) + [word(130, conf=0.3)]
        start, end = trim.plan(words, 150)
        self.assertAlmostEqual(start, 39.0)  # 1 s before the speech, not at the stray words
        self.assertAlmostEqual(end, 40 + 59.5 + 0.4 + 2.0)  # 2 s after, low-confidence word ignored

    def test_speech_from_start_to_end_is_not_cut(self):
        self.assertEqual(trim.plan(talk(0, 150), 150), (0.0, 150))

    def test_tiny_cuts_are_skipped(self):
        self.assertEqual(trim.plan(talk(2.5, 145), 150), (0.0, 150))

    def test_too_little_speech_keeps_everything(self):
        self.assertEqual(trim.plan([word(1), word(50)], 150), (0.0, 150))

    def test_captions_shift_to_the_trimmed_audio(self):
        words = talk(40, 10)
        shifted = trim.shifted_words(words, 39.0, 60.0)
        self.assertAlmostEqual(shifted[0]["start"], 1.0)
        self.assertEqual(len(shifted), len(words))
        self.assertEqual(trim.shifted_words(words, 45.0, 46.0)[0]["start"], 0.0)


if __name__ == "__main__":
    unittest.main()
