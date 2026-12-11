"""Checks the Slack message: what it says, when the cloud run posts it, and that sending can't break a run.

    python -m unittest discover -s tests -v

Nothing is sent anywhere: requests.post and slack_message.send are replaced in every test.
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cloud_run  # noqa: E402
import episode  # noqa: E402
import slack_message  # noqa: E402
from common import recording_dir  # noqa: E402
from test_cloud_run import Base, FakeDropbox, fake_process  # noqa: E402
from test_review import GOOD, process_with_merge  # noqa: E402

HOOK = "https://hooks.slack.com/services/T000/B000/secretsecret"

MESSAGE_TXT = """Title: Walking in Faith
Series: Faith Over Fear
Speaker: Ps Katie

Description:
A message about trust.

Episode: 41:20 long = the message (12:00–50:40 of the recording), intro 12 s, outro 15 s.
Starts: "today we are"
Ends: "in Jesus name amen"
Why: teaching starts after the welcome
"""

WHOLE_TXT = """⚠ The message finder wasn't sure where the message ends.

Title: Sunday Service

Description:
(none)

Episode: 1:32:10 long = the whole service (0:05–1:32:00, dead air trimmed), no intro, no outro.
"""


class SendTests(unittest.TestCase):
    def send(self, url, post):
        with mock.patch.object(slack_message, "webhook", lambda: url), \
             mock.patch.object(slack_message.requests, "post", post), \
             mock.patch("builtins.print") as printed:
            ok = slack_message.send("hello")
        return ok, " ".join(str(c) for c in printed.call_args_list)

    def test_no_webhook_sends_nothing(self):
        post = mock.Mock()
        ok, _ = self.send(None, post)
        self.assertFalse(ok)
        post.assert_not_called()

    def test_only_ever_posts_to_slack(self):
        post = mock.Mock()
        ok, _ = self.send("https://example.com/steal", post)
        self.assertFalse(ok)
        post.assert_not_called()

    def test_sent(self):
        post = mock.Mock(return_value=mock.Mock(status_code=200, text="ok"))
        ok, _ = self.send(HOOK, post)
        self.assertTrue(ok)
        self.assertEqual(post.call_args.kwargs["json"], {"text": "hello"})

    def test_slack_refusing_is_reported_not_raised(self):
        ok, log = self.send(HOOK, mock.Mock(return_value=mock.Mock(status_code=404, text="no_service")))
        self.assertFalse(ok)
        self.assertIn("no_service", log)

    def test_network_error_never_shows_the_address(self):
        def boom(url, **_):
            raise ConnectionError(f"could not reach {url}")
        ok, log = self.send(HOOK, boom)
        self.assertFalse(ok)
        self.assertIn("ConnectionError", log)
        self.assertNotIn("secretsecret", log)


class WordingTests(unittest.TestCase):
    def brief(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "Svc.episode.txt").write_text(text, encoding="utf-8")
            return slack_message.episode_brief(Path(tmp), "Svc", "/Done/Midtown/Svc")

    def test_names(self):
        self.assertEqual(slack_message.name("/Midtown/Nov 29 2nd service.wav"), "Midtown: Nov 29 2nd service")
        self.assertEqual(slack_message.name("/Done/Midtown/Nov 29 2nd service"), "Midtown: Nov 29 2nd service")
        self.assertEqual(slack_message.name("Sunday.WAV"), "Sunday")

    def test_message_found(self):
        brief = self.brief(MESSAGE_TXT)
        self.assertEqual((brief["title"], brief["length"], brief["warning"]), ("Walking in Faith", "41:20", ""))
        text = slack_message.line("/Midtown/Svc.wav", True, "", brief)
        self.assertTrue(text.startswith("✅ *Midtown: Svc*"))
        self.assertIn("“Walking in Faith” (41:20) is ready. In Done/Midtown/Svc/", text)

    def test_whole_service_is_flagged(self):
        brief = self.brief(WHOLE_TXT)
        self.assertEqual(brief["warning"], "The message finder wasn't sure where the message ends.")
        text = slack_message.line("/Midtown/Svc.wav", True, "", brief)
        self.assertTrue(text.startswith("⚠️"))
        self.assertIn("whole service", text)
        self.assertIn("Listen before publishing", text)

    def test_link_makes_the_folder_clickable(self):
        brief = dict(self.brief(MESSAGE_TXT), link="https://dropbox.test/x")
        self.assertIn("is ready. In <https://dropbox.test/x|Done/Midtown/Svc/>",
                      slack_message.line("/Midtown/Svc.wav", True, "", brief))

    def test_no_episode(self):
        with tempfile.TemporaryDirectory() as tmp:
            brief = slack_message.episode_brief(Path(tmp), "Svc", "/Done/Svc")
        self.assertIn("no episode was made", slack_message.line("Svc.wav", True, "", brief))

    def test_failed_and_fixing(self):
        self.assertTrue(slack_message.line("a.wav", False, "Deepgram: 401\nmore").startswith("❌ *a*: failed (Deepgram: 401)"))
        self.assertTrue(slack_message.line("/Done/a", False, "x", fixing=True).startswith("🔧 *a*"))

    def test_report_has_a_heading(self):
        text = slack_message.report(["line one"], "footer")
        self.assertTrue(text.startswith("*C3 podcast*, "))
        self.assertTrue(text.endswith("line one\nfooter"))


def write_episode_txt(text):
    """Stands in for episode.run: leaves <stem>.episode.txt where the real one would."""
    def run(audio, out, *a, **k):
        (recording_dir(out, audio.stem) / f"{audio.stem}.episode.txt").write_text(text, encoding="utf-8")
        return "; episode"
    return run


class RunPostsTests(Base):
    def test_normal_run_posts_one_line_per_recording(self):
        fake = FakeDropbox(files={"/Inbox/Sunday.wav": b"x"})
        with mock.patch.object(episode, "run", write_episode_txt(MESSAGE_TXT)):
            self.assertEqual(self.run_main(fake, real_episode=True), 0)
        (msg,) = self.slack
        self.assertIn("✅ *Sunday*: “Walking in Faith” (41:20) is ready. In Done/Sunday/", msg)

    def test_the_line_links_to_the_done_folder(self):
        fake = FakeDropbox(files={"/Inbox/Sunday.wav": b"x"})
        fake.can_share = True
        with mock.patch.object(episode, "run", write_episode_txt(MESSAGE_TXT)):
            self.assertEqual(self.run_main(fake, real_episode=True), 0)
        self.assertIn("is ready. In <https://dropbox.test/done/sunday|Done/Sunday/>", self.slack[0])

    def test_an_existing_link_is_reused(self):
        fake = FakeDropbox(files={"/Inbox/Sunday.wav": b"x"})
        fake.can_share, fake.links = True, {"/done/sunday": "https://dropbox.test/old"}
        with mock.patch.object(episode, "run", write_episode_txt(MESSAGE_TXT)):
            self.run_main(fake, real_episode=True)
        self.assertIn("In <https://dropbox.test/old|Done/Sunday/>", self.slack[0])

    def test_without_share_permission_the_line_has_no_link(self):
        fake = FakeDropbox(files={"/Inbox/Sunday.wav": b"x"})   # can_share is False
        with mock.patch.object(episode, "run", write_episode_txt(MESSAGE_TXT)):
            self.assertEqual(self.run_main(fake, real_episode=True), 0)
        self.assertIn("is ready. In Done/Sunday/", self.slack[0])

    def test_whole_service_is_flagged_in_the_channel(self):
        fake = FakeDropbox(files={"/Inbox/Sunday.wav": b"x"})
        with mock.patch.object(episode, "run", write_episode_txt(WHOLE_TXT)):
            self.run_main(fake, real_episode=True)
        self.assertIn("⚠️ *Sunday*", self.slack[0])

    def test_failure_is_posted(self):
        fake = FakeDropbox(files={"/Inbox/bad.wav": b"x"})
        self.assertEqual(self.run_main(fake, process=fake_process(fail=True)), 1)
        (msg,) = self.slack
        self.assertIn("❌ *bad*: failed", msg)

    def test_quiet_when_there_is_nothing_to_do_or_only_looking(self):
        self.assertEqual(self.run_main(FakeDropbox()), 0)
        self.run_main(FakeDropbox(files={"/Inbox/a.wav": b"x"}), "--check")
        self.run_main(FakeDropbox(files={"/Inbox/a.wav": b"x"}, folders=()), "--dry-run")
        self.assertEqual(self.slack, [])

    def test_more_waiting_is_mentioned(self):
        fake = FakeDropbox(files={"/Inbox/a.wav": b"x", "/Inbox/b.wav": b"y"})
        self.run_main(fake, "--max", "1")
        self.assertIn("1 more recording(s) wait for the next run.", self.slack[0])

    def test_a_run_that_stops_still_tells_the_channel(self):
        with mock.patch.object(cloud_run, "main", side_effect=RuntimeError("Dropbox sign-in failed")), \
             mock.patch.object(sys, "argv", ["cloud_run.py"]):
            with self.assertRaises(RuntimeError):
                cloud_run.cli()
        (msg,) = self.slack
        self.assertIn("❌ The run stopped with an error: RuntimeError: Dropbox sign-in failed", msg)

    def test_a_dry_run_that_stops_posts_nothing(self):
        with mock.patch.object(cloud_run, "main", side_effect=RuntimeError("x")), \
             mock.patch.object(sys, "argv", ["cloud_run.py", "--dry-run"]):
            with self.assertRaises(RuntimeError):
                cloud_run.cli()
        self.assertEqual(self.slack, [])


class AgentReviewPostsTests(Base):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.patches.append(mock.patch.object(cloud_run, "REVIEW_JOBS", Path(self.tmp.name) / "review_jobs"))
        self.patches[-1].start()

    def tearDown(self):
        super().tearDown()
        self.tmp.cleanup()

    def test_review_run_waits_for_finish_review_to_announce(self):
        fake = FakeDropbox(shared={"/Midtown/Service.wav": (b"audio", "2026-12-06T10:00:00Z", "id:abc")})
        self.assertEqual(self.run_main(fake, "--agent-review", process=process_with_merge), 0)
        self.assertEqual(self.slack, [])   # the episode isn't made yet: nothing to announce

        self.assertEqual(self.run_main(fake, "--finish-review"), 1)   # no answers yet
        self.assertIn("🔧 *Midtown: Service*", self.slack[-1])

        (batch,) = cloud_run.REVIEW_JOBS.glob("*/output/Service/data/Service.review/batch_01.md")
        batch.with_name("answer_01.json").write_text(json.dumps(GOOD), encoding="utf-8")
        batch.with_name("sermon.json").write_text(json.dumps({"found": False, "reason": "too short to tell"}),
                                                  encoding="utf-8")
        with mock.patch.object(episode, "build_audio", lambda parts, dest, title="": dest.write_bytes(b"ep")), \
             mock.patch.object(episode, "audio_duration", lambda p: 2.0):
            self.assertEqual(self.run_main(fake, "--finish-review", real_episode=True), 0)
        self.assertIn("⚠️ *Midtown: Service*", self.slack[-1])
        self.assertIn("whole service", self.slack[-1])
        self.assertIn("In Done/Midtown/Service/", self.slack[-1])

        before = len(self.slack)
        self.assertEqual(self.run_main(fake, "--finish-review"), 0)   # nothing waiting: no message
        self.assertEqual(len(self.slack), before)

    def test_review_run_posts_failures_straight_away(self):
        fake = FakeDropbox(files={"/Inbox/bad.wav": b"x"})
        self.assertEqual(self.run_main(fake, "--agent-review", process=fake_process(fail=True)), 1)
        (msg,) = self.slack
        self.assertIn("❌ *bad*: failed", msg)


if __name__ == "__main__":
    unittest.main()
