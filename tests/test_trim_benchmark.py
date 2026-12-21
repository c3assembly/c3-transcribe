"""Checks trim_benchmark.py: scoring the message finder's answers against the answer key.

    python -m unittest discover -s tests -v

No network, no API keys, no audio.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import trim_benchmark as tb  # noqa: E402

# A 60-minute "service": welcome, then the message 10:00-50:00, then communion.
WELCOME = "Good morning church turn and say hi to someone you have not met yet".split()
STORY = "Last week my son asked me a question I could not answer at all".split()
MESSAGE_START = "So we are in the series called Covenant and today's message is".split()
MESSAGE_END = "Would you pray this with me Jesus I follow you Amen".split()
COMMUNION = "So here's where we see communion in scripture as we take the bread".split()


def service() -> list[dict]:
    words, t = [], 0.0

    def say(text, at=None, gap=0.4):
        nonlocal t
        t = at if at is not None else t
        for w in text:
            words.append({"word": w, "start": round(t, 3), "end": round(t + 0.3, 3), "speaker": 0})
            t += gap

    say(WELCOME * 20, at=60.0)
    say(STORY, at=580.0)                     # a story the message builds on, 20 s before the series intro
    say(MESSAGE_START, at=600.0)
    say(["teaching"] * 5900)
    say(MESSAGE_END, at=2990.0)
    say(COMMUNION * 10, at=3000.0)
    return words


WORDS, DURATION = service(), 3600.0
TRUTH = {"message": True, "start": "10:00", "end": "49:54.3"}   # "Amen" ends at 2994.3


def answer(start=MESSAGE_START, start_time="10:00", end=MESSAGE_END, end_time="49:50"):
    return {"found": True, "start_time": start_time, "start_words": " ".join(start), "end_time": end_time,
            "end_words": " ".join(end), "title": "T", "series": "", "speaker": "", "description": "D",
            "reason": "R"}


class TimeTests(unittest.TestCase):
    def test_reads_and_writes_times(self):
        self.assertEqual(tb.secs("1:31"), 91)
        self.assertEqual(tb.secs("1:02:03.5"), 3723.5)
        self.assertEqual(tb.secs(91.5), 91.5)
        self.assertIsNone(tb.secs(None))
        self.assertIsNone(tb.secs("soon"))
        self.assertEqual(tb.clock(3723.46), "1:02:03.5")
        self.assertEqual(tb.clock(91), "1:31.0")


class ScoreTests(unittest.TestCase):
    def test_right_answer_is_on_the_spot(self):
        s = tb.score(answer(), WORDS, DURATION, TRUTH)
        self.assertEqual(s.kind, "cut")
        self.assertAlmostEqual(s.start_off, 0.0)
        self.assertAlmostEqual(s.end_off, 0.0, places=1)
        self.assertTrue(s.right_start and s.right_end)

    def test_starting_at_the_story_is_early(self):
        s = tb.score(answer(start=STORY, start_time="9:40"), WORDS, DURATION, TRUTH)
        self.assertAlmostEqual(s.start_off, -20.0)
        self.assertFalse(s.right_start)
        self.assertTrue(s.right_end)

    def test_ending_at_communion_is_late(self):
        s = tb.score(answer(end=COMMUNION, end_time="50:20"), WORDS, DURATION, TRUTH)
        self.assertGreater(s.end_off, 10)
        self.assertFalse(s.right_end)

    def test_no_answer(self):
        self.assertEqual(tb.score(None, WORDS, DURATION, TRUTH).kind, "missing")

    def test_words_not_in_the_transcript_need_fixing(self):
        s = tb.score(answer(start="these words were never said".split()), WORDS, DURATION, TRUTH)
        self.assertEqual(s.kind, "invalid")
        self.assertIsNone(s.start_off)

    def test_too_short_falls_back_to_the_whole_service(self):
        s = tb.score(answer(end=["teaching"] * 6, end_time="15:00"), WORDS, DURATION, TRUTH)
        self.assertEqual(s.kind, "whole")
        self.assertFalse(s.right_start)

    def test_no_message_expected_and_found(self):
        s = tb.score({"found": False, "reason": "worship night"}, WORDS, DURATION, {"message": False})
        self.assertEqual(s.kind, "whole")
        self.assertTrue(s.right_start and s.right_end)

    def test_without_an_answer_key_only_the_kind_is_known(self):
        s = tb.score(answer(), WORDS, DURATION, {"message": True, "start": None, "end": None})
        self.assertEqual(s.kind, "cut")
        self.assertIsNone(s.start_off)
        self.assertIsNone(s.right_start)
        self.assertAlmostEqual(s.start, 600.0)


class SummaryTests(unittest.TestCase):
    def test_counts_and_medians_per_model(self):
        rows = [tb.Row("sonnet", 1, "a", tb.score(answer(), WORDS, DURATION, TRUTH)),
                tb.Row("sonnet", 2, "a", tb.score(answer(start=STORY, start_time="9:40"), WORDS, DURATION, TRUTH)),
                tb.Row("sonnet", 3, "a", tb.score(None, WORDS, DURATION, TRUTH)),
                tb.Row("opus", 1, "a", tb.score(answer(), WORDS, DURATION, TRUTH))]
        s = tb.summarise(rows)
        self.assertEqual(s["sonnet"]["tries"], 3)
        self.assertEqual(s["sonnet"]["right_start"], (1, 2))       # 1 right out of 2 scored
        self.assertEqual(s["sonnet"]["right_end"], (2, 2))
        self.assertEqual(s["sonnet"]["missing"], 1)
        self.assertAlmostEqual(s["sonnet"]["median_start"], 10.0)  # |0| and |-20|
        self.assertEqual(s["opus"]["right_start"], (1, 1))

    def test_spread_between_tries(self):
        rows = [tb.Row("sonnet", 1, "a", tb.score(answer(), WORDS, DURATION, TRUTH)),
                tb.Row("sonnet", 2, "a", tb.score(answer(start=STORY, start_time="9:40"), WORDS, DURATION, TRUTH))]
        self.assertEqual(tb.spread(rows), {("sonnet", "a"): (20.0, 0.0)})

    def test_proposal_is_the_median_cut(self):
        rows = [tb.Row("sonnet", n, "a", tb.score(a, WORDS, DURATION, {"message": True}))
                for n, a in enumerate([answer(), answer(), answer(start=STORY, start_time="9:40")], 1)]
        self.assertEqual(tb.propose(rows, "a"), (600.0, 2994.3))


class LocateTests(unittest.TestCase):
    def test_finds_the_hand_cut_episode_inside_the_recording(self):
        intro = [{"word": w, "start": i * 0.4, "end": i * 0.4 + 0.3}
                 for i, w in enumerate("welcome to the C3 Toronto podcast".split())]
        cut = [w for w in WORDS if 600.0 <= w["start"] <= 2995.0]
        outro = [{"word": w, "start": 3000 + i * 0.4, "end": 3000 + i * 0.4 + 0.3}
                 for i, w in enumerate("thanks for listening see you next week".split())]
        start, end = tb.locate(WORDS, intro + cut + outro)
        self.assertAlmostEqual(start, 600.0)
        self.assertAlmostEqual(end, 2994.3)

    def test_nothing_in_common(self):
        other = [{"word": w, "start": i, "end": i + 0.5} for i, w in enumerate("a b c d e f g h".split())]
        self.assertIsNone(tb.locate(WORDS, other))


class FilesTests(unittest.TestCase):
    def test_answers_are_found_by_model_and_try(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("sonnet.run1", "opus.run2"):
                (root / name).mkdir()
                (root / name / "rec.json").write_text(json.dumps({"found": False, "reason": "x"}), encoding="utf-8")
            (root / "opus.run2" / "broken.json").write_text("{not json", encoding="utf-8")
            found = sorted(tb.answer_files(root), key=lambda f: f[:3])
        self.assertEqual(found[0][:3], ("opus", 2, "broken"))
        self.assertEqual(found[0][3], "not valid JSON")
        self.assertEqual(found[1][:3], ("opus", 2, "rec"))
        self.assertEqual(found[2][:3], ("sonnet", 1, "rec"))


if __name__ == "__main__":
    unittest.main()
