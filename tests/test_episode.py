"""Checks episode.py: finding the message from the session's answer, falling back safely, and building the audio.

    python -m unittest discover -s tests -v

The last test builds a real (tiny) episode with ffmpeg from generated tones; it's skipped without ffmpeg.
No network, no API keys.
"""

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import episode  # noqa: E402

# A 60-minute "service": welcome chatter, then the message from 10:00 to 50:00, then communion.
WELCOME = "Good morning church turn and say hi to someone you have not met yet".split()
MESSAGE_START = "Alright. So we are in the series called Covenant, and today's message is".split()
MESSAGE_END = "Would you pray this with me? Jesus, I follow you. Amen.".split()
COMMUNION = "So here's where we see communion in scripture as we take the bread".split()


def service() -> list[dict]:
    words, t = [], 0.0

    def say(text, gap=0.4):
        nonlocal t
        for w in text:
            words.append({"word": w, "start": round(t, 3), "end": round(t + 0.3, 3), "speaker": 0})
            t += gap

    t = 60.0
    say(WELCOME * 20)                           # 1:00 to about 2:40
    t = 600.0
    say(MESSAGE_START)
    say(["teaching"] * 5900)                    # about 39 minutes of teaching
    t = 2990.0
    say(MESSAGE_END)                            # ends just before 50:00
    t = 3000.0
    say(COMMUNION * 10)
    return words


ANSWER = {"found": True, "start_time": "10:00", "start_words": " ".join(MESSAGE_START),
          "end_time": "49:50", "end_words": " ".join(MESSAGE_END), "title": "Undeserved Privilege",
          "series": "Covenant", "speaker": "Ps Katie", "description": "About covenant.", "reason": "Series intro."}


class TimelineTests(unittest.TestCase):
    def test_lines_every_15_seconds_with_times(self):
        lines = episode.timeline(service()).splitlines()
        self.assertTrue(lines[0].startswith("[1:00] Good morning church"))
        self.assertIn("[10:00] Alright. So we are in the series", episode.timeline(service()))
        self.assertTrue(all(re.match(r"\[\d+:\d\d\] ", l) for l in lines))

    def test_parse_time(self):
        self.assertEqual(episode.parse_time("7:49"), 469)
        self.assertEqual(episode.parse_time("1:02:03"), 3723)
        for bad in ("7.49", "", "abc", 469, None):
            self.assertIsNone(episode.parse_time(bad), bad)


class FindWordsTests(unittest.TestCase):
    def test_ignores_case_and_punctuation(self):
        words = service()
        i = episode.find_words(words, "alright so we are in the SERIES called covenant", 600)
        self.assertEqual(words[i]["word"], "Alright.")

    def test_end_quote_gives_its_last_word(self):
        words = service()
        i = episode.find_words(words, " ".join(MESSAGE_END), 2990, last=True)
        self.assertEqual(words[i]["word"], "Amen.")

    def test_picks_the_occurrence_nearest_the_time(self):
        words = service()
        i = episode.find_words(words, "turn and say hi to someone", 150)
        self.assertGreater(words[i]["start"], 90)
        self.assertLess(abs(words[i]["start"] - 150), 10)

    def test_not_found_far_from_the_time(self):
        self.assertIsNone(episode.find_words(service(), " ".join(MESSAGE_START), 1800))
        self.assertIsNone(episode.find_words(service(), "words nobody said at all", 600))


class CheckTests(unittest.TestCase):
    def test_good_answer(self):
        problems, found = episode.check(ANSWER, service())
        self.assertEqual(problems, [])
        self.assertIsNotNone(found)

    def test_no_message(self):
        self.assertEqual(episode.check({"found": False, "reason": "worship only"}, service()), ([], None))

    def test_problems_are_listed(self):
        bad = dict(ANSWER, title="", series=3)
        problems = " | ".join(episode.check(bad, service())[0])
        for expected in ('"title" must be a non-empty string', '"series" must be a string'):
            self.assertIn(expected, problems)
        bad = dict(ANSWER, start_time="ten", end_words="never said this anywhere")
        problems = " | ".join(episode.check(bad, service())[0])
        self.assertIn('"start_time" must look like', problems)
        self.assertIn("aren't in the transcript", problems)
        self.assertTrue(episode.check(["nope"], service())[0])


class PlanTests(unittest.TestCase):
    def test_cuts_to_the_message_just_around_the_quoted_words(self):
        p = episode.plan(service(), 3600, ANSWER)
        self.assertTrue(p.sermon)
        self.assertAlmostEqual(p.start, 600 - episode.PAD_BEFORE)
        last = 2990 + 0.4 * (len(MESSAGE_END) - 1) + 0.3
        self.assertAlmostEqual(p.end, last + episode.PAD_AFTER, places=2)
        self.assertEqual(p.info["title"], "Undeserved Privilege")

    def test_applause_may_run_until_the_next_talking(self):
        p = episode.plan(service(), 3600, ANSWER)
        last = 2990 + 0.4 * (len(MESSAGE_END) - 1) + 0.3
        self.assertAlmostEqual(p.speech_end, last, places=2)
        self.assertEqual(p.tail, 3000.0)                           # communion starts at 50:00

    def test_a_lone_shout_doesnt_stop_the_applause(self):
        words = service()
        words.insert(next(i for i, w in enumerate(words) if w["start"] >= 3000),
                     {"word": "Amen!", "start": 2995.0, "end": 2995.3, "speaker": 1})
        self.assertEqual(episode.plan(words, 3600, ANSWER).tail, 3000.0)

    def test_applause_is_kept_at_most_12_seconds(self):
        words = [w for w in service() if w["start"] < 3000]        # nothing said after the message
        p = episode.plan(words, 3600, ANSWER)
        self.assertAlmostEqual(p.tail, p.speech_end + episode.APPLAUSE_MAX, places=2)
        self.assertEqual(episode.plan(words, p.speech_end + 3, ANSWER).tail, p.speech_end + 3)   # recording ends

    def test_cut_never_includes_part_of_a_neighbouring_word(self):
        words = service()
        p = episode.plan(words, 3600, dict(ANSWER, start_words="teaching teaching teaching teaching",
                                           start_time="10:05"))
        before = [w for w in words if w["start"] < p.start]
        self.assertLessEqual(before[-1]["end"], p.start)

    def test_falls_back_to_the_whole_service_when_unsure(self):
        cases = {"no answer": None,
                 "broken answer": dict(ANSWER, start_words="words nobody said"),
                 "no message": {"found": False, "reason": "worship night"},
                 "too short": dict(ANSWER, end_words="teaching teaching teaching teaching teaching teaching",
                                   end_time="12:00"),
                 "second half": dict(ANSWER, start_words=" ".join(COMMUNION[:8]), start_time="50:00",
                                     end_time="51:00", end_words=" ".join(COMMUNION[-6:]))}
        for name, answer in cases.items():
            with mock.patch.object(episode, "SERMON_MIN", 30 if name == "second half" else episode.SERMON_MIN):
                p = episode.plan(service(), 3600, answer)
            self.assertFalse(p.sermon, name)
            self.assertLess(p.start, 120, name)   # the whole service, dead air trimmed
            self.assertGreater(p.end, 3000, name)
            self.assertTrue(p.why, name)


def make_audio(dest: Path, *pieces: tuple[str, float]) -> None:
    """A test recording from pieces: ("speech", secs) is a tone, ("applause", secs) noise, ("quiet", secs) near silence."""
    sources = {"speech": "sine=frequency=220:sample_rate=44100", "applause": "anoisesrc=color=pink:amplitude=0.3",
               "quiet": "anoisesrc=color=pink:amplitude=0.001"}
    cmd, chains = ["ffmpeg", "-v", "error", "-y"], []
    for k, (kind, secs) in enumerate(pieces):
        cmd += ["-f", "lavfi", "-t", str(secs), "-i", sources[kind]]
        chains.append(f"[{k}:a]aformat=sample_rates=44100:channel_layouts=stereo,"
                      f"volume={0.5 if kind == 'speech' else 1}[a{k}]")
    joined = "".join(f"[a{k}]" for k in range(len(pieces))) + f"concat=n={len(pieces)}:v=0:a=1[out]"
    subprocess.run(cmd + ["-filter_complex", ";".join(chains + [joined]), "-map", "[out]", str(dest)], check=True)


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class ApplauseTests(unittest.TestCase):
    """applause_end on generated audio: the message's last words end at 5 s."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def end(self, *pieces, base=6.5, limit=17.0):
        make_audio(self.dir / "rec.wav", *pieces)
        return episode.applause_end(self.dir / "rec.wav", 5.0, base, limit)

    def test_keeps_the_applause_until_the_room_quiets(self):
        # 0.5 s pause after "amen", 6 s of applause, then quiet: ends 0.5 s after the applause.
        self.assertAlmostEqual(self.end(("speech", 5), ("quiet", 0.5), ("applause", 6), ("quiet", 10)),
                               12.0, delta=0.25)

    def test_no_applause_keeps_the_usual_end(self):
        self.assertEqual(self.end(("speech", 5), ("quiet", 15)), 6.5)

    def test_long_applause_stops_at_the_limit(self):
        self.assertEqual(self.end(("speech", 5), ("applause", 15)), 17.0)
        self.assertEqual(self.end(("speech", 5), ("applause", 15), limit=9.0), 9.0)   # someone starts talking

    def test_unreadable_audio_keeps_the_usual_end(self):
        (self.dir / "broken.wav").write_bytes(b"not audio")
        self.assertEqual(episode.applause_end(self.dir / "broken.wav", 5.0, 6.5, 17.0), 6.5)


class MessageEndTests(unittest.TestCase):
    """message_end: the usual end, moved later for applause, never cutting a word in two."""

    def setUp(self):
        self.words = [{"word": "amen", "start": 4.5, "end": 5.0}, {"word": "yeah", "start": 9.0, "end": 9.6}]
        self.plan = episode.Plan(0.0, 6.5, True, "", {}, speech_end=5.0, tail=17.0)

    def end(self, heard: float) -> float:
        with mock.patch.object(episode, "applause_end", return_value=heard):
            return episode.message_end(self.plan, self.words, Path("rec.wav"))

    def test_keeps_the_applause(self):
        self.assertEqual(self.end(12.0), 12.0)

    def test_no_applause_keeps_the_usual_end(self):
        self.assertEqual(self.end(6.5), 6.5)

    def test_a_shout_in_the_applause_is_kept_whole(self):
        self.assertEqual(self.end(9.3), 9.6)

    def test_a_shout_past_the_limit_is_left_out(self):
        self.plan.tail = 9.4
        self.assertEqual(self.end(9.3), 9.0)


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class BuildTests(unittest.TestCase):
    """A real, tiny episode: 2 s intro + a 15.5 s cut from a 20 s 'recording' + 3 s outro."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        for name, secs, freq, vol in (("intro.wav", 2, 440, 0.05), ("outro.wav", 3, 660, 0.05),
                                      ("original.wav", 20, 220, 0.5)):
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={secs}",
                            "-af", f"volume={vol}", "-ac", "2", str(self.dir / name)], check=True)
        self.out = self.dir / "output"
        data = self.out / "Service" / "data"
        data.mkdir(parents=True)
        words = [{"word": w, "start": 1.0 + i, "end": 1.5 + i, "speaker": i % 2}
                 for i, w in enumerate("hello all. So our series is Covenant and today we learn to trust God "
                                       "every day amen. Now communion.".split())]
        merged = {"duration": 20.0, "words": words}
        (data / "Service.combined.m.norm.json").write_text(json.dumps(merged), encoding="utf-8")
        answer = {"found": True, "start_time": "0:03", "start_words": "So our series is Covenant and",
                  "end_time": "0:16", "end_words": "trust God every day amen.", "title": "Trust",
                  "series": "Covenant", "speaker": "", "description": "About trust.", "reason": "test"}
        review_dir = data / "Service.review"
        review_dir.mkdir()
        (review_dir / "sermon.md").write_text("task", encoding="utf-8")
        (review_dir / "sermon.json").write_text(json.dumps(answer), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_builds_levelled_episode_with_shifted_captions(self):
        with mock.patch.object(episode, "SERMON_MIN", 1):
            summary = episode.run(Path("Service.mp3"), self.out, self.dir / "original.wav",
                                  self.dir / "intro.wav", self.dir / "outro.wav")
        folder = self.out / "Service"
        mp3 = folder / "Service.episode.mp3"
        length = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                       "default=nw=1:nk=1", str(mp3)], capture_output=True, text=True).stdout)
        # "So" starts at 3.0 (cut 0.5 s before, where "all." ends at 2.5); "amen." ends at 17.5 (+1.5 s pad,
        # but "Now" starts at 18.0, so the cut is at 18.0).
        cut = 18.0 - 2.5
        self.assertAlmostEqual(length, 2 + cut + 3, delta=0.15)
        self.assertIn("message 0:02–0:18", summary)

        srt = (folder / "Service.episode.srt").read_text(encoding="utf-8")
        self.assertNotIn("[Speaker", srt)                           # ready for Spotify
        self.assertNotIn("communion", srt)
        first = srt.splitlines()[1].split(" --> ")[0]
        self.assertEqual(first, "00:00:02,500")                     # 2 s intro + "So" 0.5 s into the cut
        info = (folder / "Service.episode.txt").read_text(encoding="utf-8")
        self.assertIn("Title: Trust", info)
        self.assertIn("Series: Covenant", info)

        loud = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(mp3), "-af",
                               "loudnorm=print_format=json", "-f", "null", "-"], capture_output=True, text=True)
        measured = json.loads(loud.stderr[loud.stderr.rindex("{"):loud.stderr.rindex("}") + 1])
        self.assertAlmostEqual(float(measured["input_i"]), episode.LUFS, delta=1.5)
        self.assertLessEqual(float(measured["input_tp"]), -0.5)

    def test_keeps_the_applause_after_the_message(self):
        # The same words, but after "amen." (ends 17.5 s) the room applauds for 6 s, then goes quiet.
        data = self.out / "Service" / "data" / "Service.combined.m.norm.json"
        merged = json.loads(data.read_text(encoding="utf-8"))
        merged["words"] = [w for w in merged["words"] if w["start"] < 18]
        merged["duration"] = 30.0
        data.write_text(json.dumps(merged), encoding="utf-8")
        make_audio(self.dir / "original.wav", ("speech", 17.5), ("applause", 6), ("quiet", 6.5))
        with mock.patch.object(episode, "SERMON_MIN", 1):
            episode.run(Path("Service.mp3"), self.out, self.dir / "original.wav",
                        self.dir / "intro.wav", self.dir / "outro.wav")
        folder = self.out / "Service"
        length = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                                       "default=nw=1:nk=1", str(folder / "Service.episode.mp3")],
                                      capture_output=True, text=True).stdout)
        self.assertAlmostEqual(length, 2 + (24.0 - 2.5) + 3, delta=0.3)   # cut 0.5 s after the applause
        self.assertIn("s of applause/room sound after it", (folder / "Service.episode.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
