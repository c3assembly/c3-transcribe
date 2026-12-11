"""Checks the in-session AI review: export -> answers -> import, and the cloud run's --agent-review flow.

    python -m unittest discover -s tests -v

No network, no API keys, nothing is sent anywhere.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cloud_run  # noqa: E402
import episode  # noqa: E402
import review  # noqa: E402
from test_cloud_run import Base, FakeDropbox  # noqa: E402

MODEL = "nova-3+nemotron-3.5"
TEXT = "welcome to see three church today we read from the book of genesis and we pray together amen"


def make_recording(out: Path, stem: str = "Service") -> None:
    """A merged transcript with two unsure spots and one silent gap, as merge.py would leave it."""
    words = [{"word": w, "start": i * 1.0, "end": i * 1.0 + 0.5, "speaker": 0, "confidence": 0.95}
             for i, w in enumerate(TEXT.split())]
    data = out / stem / "data"
    data.mkdir(parents=True)
    merged = {"provider": "combined", "model": MODEL, "duration": 30.0, "elapsed_s": 1.0, "cost_usd": 0.05,
              "text": TEXT, "segments": [], "words": words}
    (data / f"{stem}.combined.{MODEL}.norm.json").write_text(json.dumps(merged), encoding="utf-8")
    flags = [{"id": 1, "kind": "disagree", "start": 2.0, "end": 3.5, "w0": 2, "w1": 4,
              "deepgram": "see three", "whisper": "C3", "chosen": "deepgram", "deepgram_confidence": 0.5},
             {"id": 2, "kind": "disagree", "start": 10.0, "end": 10.5, "w0": 10, "w1": 11,
              "deepgram": "book", "whisper": "look", "chosen": "deepgram"},
             {"id": 3, "kind": "silent_gap", "start": 20.0, "end": 29.0, "w0": 18, "w1": 18,
              "deepgram": "", "whisper": "", "chosen": "none"}]
    (data / f"{stem}.flags.json").write_text(json.dumps({"transcript": f"{stem}.combined.{MODEL}", "flags": flags}),
                                             encoding="utf-8")


def spot(i, text, confidence="high", listen=False, verdict="other"):
    return {"id": i, "verdict": verdict, "text": text, "confidence": confidence, "listen": listen, "reason": "r"}


GOOD = {"spots": [spot(1, "C3"), spot(2, "book", verdict="deepgram")], "new_terms": ["Genesis"]}


class ValidateTests(unittest.TestCase):
    def test_good_answer_passes(self):
        self.assertEqual(review.validate(GOOD, [1, 2]), [])

    def test_old_whisper_verdict_still_accepted(self):
        self.assertEqual(review.validate({"spots": [spot(1, "x", verdict="whisper")]}, [1]), [])

    def test_problems_are_listed(self):
        bad = {"spots": [spot(1, "x", confidence="sure"), spot(1, "x"), spot(7, "x"), {"id": "2"}],
               "new_terms": "Genesis"}
        problems = " | ".join(review.validate(bad, [1, 2]))
        for expected in ("new_terms", "spot 1: missing or wrong confidence", "spot 1 is answered twice",
                         "spot 7 isn't in this batch", "no whole-number id", "no answer for spot(s) 2"):
            self.assertIn(expected, problems)

    def test_not_an_object(self):
        self.assertTrue(review.validate(["nope"], [1]))


class SessionReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        self.audio = Path("Service.mp3")
        make_recording(self.out)

    def tearDown(self):
        self.tmp.cleanup()

    def test_export_writes_self_contained_batches(self):
        pairs = review.export(self.audio, self.out)
        self.assertEqual(len(pairs), 1)  # the silent gap isn't sent: it always goes to a person
        batch, answer = pairs[0]
        text = batch.read_text(encoding="utf-8")
        self.assertIn("SECOND model (Nemotron)", text)
        self.assertIn('SECOND: "C3"', text)
        self.assertIn(answer.as_posix(), text)
        self.assertIn("1 to 2, 2 spots", text)
        self.assertNotIn("Whisper", text)

    def test_import_applies_sure_fixes_and_costs_nothing(self):
        (pair,) = review.export(self.audio, self.out)
        pair[1].write_text(json.dumps(GOOD), encoding="utf-8")
        (self.out / "Service" / "Service.trim.txt").write_text("trim", encoding="utf-8")
        with mock.patch("builtins.print"):
            report, problems = review.import_answers(self.audio, self.out)
        self.assertEqual(problems, [])
        rec = self.out / "Service"
        txt = (rec / f"Service.reviewed.{MODEL}.txt").read_text(encoding="utf-8")
        self.assertIn("welcome to C3 church", txt)
        md = report.read_text(encoding="utf-8")
        self.assertIn("included in the Claude plan", md)
        self.assertIn("It fixed **1** and confirmed **1**", md)
        self.assertIn("Genesis", md)
        self.assertTrue((rec / "Service.trimmed.reviewed.srt").exists())

    def test_missing_or_broken_answers_change_nothing(self):
        (pair,) = review.export(self.audio, self.out)
        _, problems = review.import_answers(self.audio, self.out)
        self.assertIn("not written yet", problems[0])
        pair[1].write_text("{not json", encoding="utf-8")
        _, problems = review.import_answers(self.audio, self.out)
        self.assertIn("not valid JSON", problems[0])
        self.assertFalse(list((self.out / "Service").glob("*.reviewed.*")))
        self.assertFalse((self.out / "Service" / "Service.review.md").exists())


def process_with_merge(cmd, **_):
    """Stands in for process.py: leaves a merged transcript and its unsure spots."""
    audio, out = Path(cmd[2]), Path(cmd[4])
    make_recording(out, audio.stem)
    rec = out / audio.stem
    (rec / f"{audio.stem}.combined.{MODEL}.txt").write_text(TEXT, encoding="utf-8")
    return mock.Mock(returncode=0, stdout="log line", stderr="")


class AgentReviewFlowTests(Base):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        jobs = Path(self.tmp.name) / "review_jobs"
        self.patches.append(mock.patch.object(cloud_run, "REVIEW_JOBS", jobs))
        self.patches[-1].start()
        self.jobs = jobs

    def tearDown(self):
        super().tearDown()
        self.tmp.cleanup()

    def test_agent_review_end_to_end(self):
        shared = {"/Midtown/Service.wav": (b"audio", "2026-12-06T10:00:00Z", "id:abc")}
        assets = {"/Assets/Podcast Intro.wav": b"intro", "/Assets/Podcast Outro.wav": b"outro"}
        fake = FakeDropbox(shared=shared, files=assets, folders=("/Inbox", "/Assets"))
        self.assertEqual(self.run_main(fake, "--agent-review", process=process_with_merge,
                                       has_anthropic=True), 0)
        first = fake.names("/Done")
        # Before the review, everything goes in extras/: the top is kept for what the team uses.
        self.assertIn("/Done/Midtown/Service/extras/Service.combined.nova-3+nemotron-3.5.txt", first)
        self.assertFalse([p for p in first if "/extras/" not in p])
        (batch,) = self.jobs.glob("*/output/Service/data/Service.review/batch_01.md")
        sermon_task = batch.with_name("sermon.md")
        self.assertIn("[0:00] welcome to see three church", sermon_task.read_text(encoding="utf-8"))
        (kept,) = self.jobs.glob("*/source/original.wav")   # kept to cut the episode from
        self.assertEqual(kept.read_bytes(), b"audio")

        # Before the session answers, finishing fails and uploads nothing.
        self.assertEqual(self.run_main(fake, "--finish-review"), 1)
        self.assertEqual(fake.names("/Done"), first)
        batch.with_name("answer_01.json").write_text(json.dumps(GOOD), encoding="utf-8")
        self.assertEqual(self.run_main(fake, "--finish-review"), 1)   # the message finder isn't answered yet
        self.assertEqual(fake.names("/Done"), first)

        built = []

        def fake_build(parts, dest, title=""):
            built.append(([p.path.name for p in parts], title))
            dest.write_bytes(b"episode")
        batch.with_name("sermon.json").write_text(json.dumps({"found": False, "reason": "too short to tell"}),
                                                  encoding="utf-8")
        with mock.patch.object(episode, "build_audio", fake_build), \
             mock.patch.object(episode, "audio_duration", lambda p: 2.0):
            self.assertEqual(self.run_main(fake, "--finish-review", real_episode=True), 0)
        added = sorted(set(fake.names("/Done")) - set(first))
        self.assertEqual(added, ["/Done/Midtown/Service/Service.episode.mp3",
                                 "/Done/Midtown/Service/Service.episode.srt",
                                 "/Done/Midtown/Service/Service.episode.txt",
                                 "/Done/Midtown/Service/Service.transcript.txt",   # the reviewed one
                                 "/Done/Midtown/Service/extras/Service.review.md",
                                 f"/Done/Midtown/Service/extras/Service.reviewed.{MODEL}.srt"])
        (reviewed,) = self.jobs.glob(f"_done/*/output/Service/Service.reviewed.{MODEL}.txt")
        self.assertEqual(fake.files["/done/midtown/service/service.transcript.txt"][1], reviewed.read_bytes())
        self.assertEqual(built, [(["intro.wav", "original.wav", "outro.wav"], "")])
        self.assertIn("⚠", fake.files["/done/midtown/service/service.episode.txt"][1].decode("utf-8"))
        self.assertEqual(fake.shared, shared)  # the church's folder is never changed
        self.assertEqual(fake.names("/Assets"), sorted(assets))   # nor the assets
        self.assertFalse(list(self.jobs.glob("*/job.json")))  # the job is filed under _done
        self.assertFalse(list(self.jobs.glob("_done/*/source")))  # and the big original is deleted
        self.assertEqual(self.run_main(fake, "--finish-review"), 0)  # nothing left: a no-op

    def test_bad_sermon_answer_blocks_until_fixed(self):
        fake = FakeDropbox(shared={"/Midtown/Service.wav": (b"audio", "2026-12-06T10:00:00Z", "id:abc")})
        self.run_main(fake, "--agent-review", process=process_with_merge)
        (batch,) = self.jobs.glob("*/output/Service/data/Service.review/batch_01.md")
        batch.with_name("answer_01.json").write_text(json.dumps(GOOD), encoding="utf-8")
        bad = {"found": True, "start_time": "0:01", "start_words": "words nobody said", "end_time": "0:15",
               "end_words": "pray together amen", "title": "t", "description": "d", "reason": "r"}
        batch.with_name("sermon.json").write_text(json.dumps(bad), encoding="utf-8")
        first = fake.names("/Done")
        self.assertEqual(self.run_main(fake, "--finish-review"), 1)
        self.assertEqual(fake.names("/Done"), first)
        self.assertTrue(list(self.jobs.glob("*/job.json")))   # still waiting, can be fixed and run again

    def test_agent_review_never_calls_the_api(self):
        seen = []

        def spy(cmd, **kw):
            seen.append(cmd)
            return process_with_merge(cmd, **kw)
        fake = FakeDropbox(files={"/Inbox/a.wav": b"x"})
        self.run_main(fake, "--agent-review", process=spy, has_anthropic=True)
        self.assertIn("--no-review", seen[0])


if __name__ == "__main__":
    unittest.main()
