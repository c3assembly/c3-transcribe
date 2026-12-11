"""Checks where trim.py decides to cut. No audio, no network.

    python -m unittest discover -s tests -v
"""

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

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


class TrimFilesTests(unittest.TestCase):
    """Which files trim.run writes. ffmpeg is faked, so no audio is needed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def recording(self, words, duration=150.0, reviewed=False):
        data = self.out / "S" / "data"
        data.mkdir(parents=True, exist_ok=True)
        for kind in ("combined",) + (("reviewed",) if reviewed else ()):
            (data / f"S.{kind}.m.norm.json").write_text(json.dumps({"words": words, "duration": duration}),
                                                        encoding="utf-8")

    def run_trim(self):
        made = []

        def fake_ffmpeg(cmd, **_):
            Path(cmd[-1]).write_bytes(b"mp3")
            made.append(cmd)

        with mock.patch.object(trim.subprocess, "run", fake_ffmpeg), redirect_stdout(io.StringIO()):
            trim.run(Path("S.mp3"), self.out)
        return made, sorted(p.name for p in (self.out / "S").iterdir() if p.is_file())

    def test_nothing_to_cut_makes_no_trimmed_copy(self):
        self.recording(talk(0, 150), reviewed=True)
        made, files = self.run_trim()
        self.assertEqual(made, [])
        self.assertEqual(files, ["S.trim.txt"])
        self.assertIn("nothing was cut", (self.out / "S" / "S.trim.txt").read_text(encoding="utf-8"))
        self.assertIsNone(trim.reviewed_captions(self.out, "S"))
        self.assertFalse((self.out / "S" / "S.trimmed.reviewed.srt").exists())

    def test_a_cut_makes_the_trimmed_copy_and_captions(self):
        self.recording(talk(40, 60), reviewed=True)
        made, files = self.run_trim()
        self.assertEqual(len(made), 1)
        self.assertEqual(files, ["S.trim.txt", "S.trimmed.mp3", "S.trimmed.reviewed.srt", "S.trimmed.srt"])


if __name__ == "__main__":
    unittest.main()
