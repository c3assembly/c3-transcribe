"""Checks the Dropbox safety guard and the Inbox -> Done/Processed flow against a fake Dropbox.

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
from cloud_run import Blocked, Dropbox  # noqa: E402


class Resp:
    def __init__(self, status=200, body=None, content=b""):
        self.status_code, self._body, self.content = status, body or {}, content
        self.text = json.dumps(self._body)

    def json(self):
        return self._body

    def iter_content(self, _size):
        yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeDropbox:
    """An in-memory app folder. Paths are matched case-insensitively, like Dropbox."""

    def __init__(self, files=None, folders=("/Inbox",), shared=None):
        self.files = {p.lower(): (p, data) for p, data in (files or {}).items()}
        # The church's shared folder: {"/Midtown/a.wav": (data, uploaded, id)}. Must never change.
        self.shared = dict(shared or {})
        self.folders = {f.lower() for f in folders}
        self.requests = []  # (endpoint, args) for everything except sign-in
        self.can_share = False   # like an app without the sharing.write permission
        self.links = {}          # share links that already exist: {path lower: url}

    def _parent_folders(self, path):
        parts = path.split("/")
        for i in range(2, len(parts)):
            self.folders.add("/".join(parts[:i]).lower())

    def post(self, url, headers=None, json=None, data=None, **_):
        if url.endswith("/oauth2/token"):
            return Resp(body={"access_token": "fake"})
        endpoint = url.split("/2/", 1)[1]
        args = json if json is not None else __import__("json").loads(headers["Dropbox-API-Arg"])
        self.requests.append((endpoint, args))
        if endpoint == "files/list_folder" and "shared_link" in args:
            folder = args["path"]
            entries, subfolders = [], set()
            for path, (d, uploaded, fid) in self.shared.items():
                parent, name = path.rsplit("/", 1)
                if parent == folder:
                    entries.append({".tag": "file", "name": name, "id": fid, "size": len(d),
                                    "server_modified": uploaded})
                elif folder == "":
                    subfolders.add(path.split("/")[1])
            entries += [{".tag": "folder", "name": s} for s in sorted(subfolders)]
            return Resp(body={"entries": entries, "has_more": False})
        if endpoint == "sharing/create_shared_link_with_settings":
            if not self.can_share:
                return Resp(401, {"error_summary": "missing_scope/", "error": {"required_scope": "sharing.write"}})
            k = args["path"].lower()
            if k in self.links:
                return Resp(409, {"error_summary": "shared_link_already_exists/metadata/"})
            self.links[k] = f"https://dropbox.test/{k.strip('/')}"
            return Resp(body={"url": self.links[k]})
        if endpoint == "sharing/list_shared_links":
            k = args["path"].lower()
            return Resp(body={"links": [{"url": self.links[k]}] if k in self.links else [], "has_more": False})
        if endpoint == "sharing/get_shared_link_file":
            return Resp(content=self.shared[args["path"]][0])
        if endpoint == "files/list_folder":
            folder = args["path"].lower()
            if folder not in self.folders:
                return Resp(409, {"error_summary": "path/not_found/"})
            entries = [{".tag": "file", "name": p.split("/")[-1], "path_display": p, "path_lower": k,
                        "size": len(d)} for k, (p, d) in self.files.items() if k.rsplit("/", 1)[0] == folder]
            return Resp(body={"entries": entries, "has_more": False})
        if endpoint == "files/get_metadata":
            k = args["path"].lower()
            return Resp(body={}) if k in self.files or k in self.folders else Resp(409, {"error_summary": "path/not_found/"})
        if endpoint == "files/create_folder_v2":
            self.folders.add(args["path"].lower())
            return Resp(body={})
        if endpoint == "files/download":
            return Resp(content=self.files[args["path"].lower()][1])
        if endpoint == "files/upload":
            assert args["mode"] == "add", "uploads must never overwrite"
            path = args["path"]
            n = 1
            while path.lower() in self.files:  # autorename like Dropbox does
                stem, dot, ext = args["path"].rpartition(".")
                path, n = f"{stem} ({n}).{ext}", n + 1
            self._parent_folders(path)
            self.files[path.lower()] = (path, data)
            return Resp(body={})
        if endpoint == "files/move_v2":
            display, data = self.files.pop(args["from_path"].lower())
            self._parent_folders(args["to_path"])
            self.files[args["to_path"].lower()] = (args["to_path"], data)
            return Resp(body={})
        return Resp(400, {"error_summary": f"fake has no {endpoint}"})

    def names(self, folder):
        return sorted(p for k, (p, _) in self.files.items() if k.startswith(folder.lower() + "/"))


M = "nova-3+nemotron-3.5"


def fake_process(results=(f".combined.{M}.txt", f".combined.{M}.srt"), fail=False):
    """Stands in for process.py: writes result files where cloud_run expects them."""
    def run(cmd, **_):
        audio, out = Path(cmd[2]), Path(cmd[4])
        if not fail:
            folder = out / audio.stem
            folder.mkdir(parents=True)
            for r in results:
                (folder / (audio.stem + r)).write_text("result")
        return mock.Mock(returncode=1 if fail else 0, stdout="log line", stderr="")
    return run


class Base(unittest.TestCase):
    def setUp(self):
        self.slack = []   # Slack messages the run would post; nothing is ever sent from a test
        self.patches = [mock.patch.object(cloud_run, "load_key", lambda name: "fake"),
                        mock.patch.object(cloud_run.slack_message, "send", self.slack.append)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def connect(self, fake, dry_run=False):
        with mock.patch.object(cloud_run.requests, "post", fake.post):
            return Dropbox(dry_run=dry_run)

    def run_main(self, fake, *argv, process=None, has_anthropic=False, real_episode=False):
        keys = {"ANTHROPIC_API_KEY"} if has_anthropic else set()
        if fake.shared:
            keys.add("SOURCE_LINK")
        make_episode = cloud_run.make_episode if real_episode else (lambda *a: "")
        with mock.patch.object(cloud_run.requests, "post", fake.post), \
             mock.patch.object(cloud_run.subprocess, "run", process or fake_process()), \
             mock.patch.object(cloud_run, "shrink", lambda src, dest: dest.write_bytes(src.read_bytes())), \
             mock.patch.object(cloud_run, "make_trim", lambda *a: ""), \
             mock.patch.object(cloud_run, "make_episode", make_episode), \
             mock.patch.object(cloud_run, "has_key", lambda name: name in keys), \
             mock.patch.object(sys, "argv", ["cloud_run.py", *argv]), \
             mock.patch("builtins.print"):
            try:
                cloud_run.main()
                return 0
            except SystemExit as e:
                return e.code


class GuardTests(Base):
    def test_delete_and_other_actions_are_blocked(self):
        dbx = self.connect(FakeDropbox())
        for endpoint in ("files/delete_v2", "files/permanently_delete", "files/delete_batch",
                         "files/copy_v2", "files/move_batch_v2", "sharing/create_shared_link"):
            with self.assertRaises(Blocked, msg=endpoint):
                dbx.call(endpoint, {"path": "/Inbox/a.wav"})

    def test_paths_outside_the_four_folders_are_blocked(self):
        dbx = self.connect(FakeDropbox())
        for path in ("", "/", "/Other", "/Other/a.wav", "/Inbox/../Other", "Inbox", "/Inbox\\..\\x",
                     "/Inboxes/a.wav"):
            with self.assertRaises(Blocked, msg=path):
                dbx.call("files/list_folder", {"path": path})

    def test_recursive_listing_is_blocked(self):
        with self.assertRaises(Blocked):
            self.connect(FakeDropbox()).call("files/list_folder", {"path": "/Done", "recursive": True})

    def test_moves_only_from_inbox_to_processed_or_failed(self):
        dbx = self.connect(FakeDropbox())
        bad = [("/Done/a/a.txt", "/Processed/a.txt"), ("/Processed/a.wav", "/Inbox/a.wav"),
               ("/Inbox/a.wav", "/Done/a.wav"), ("/Inbox/a.wav", "/Other/a.wav"),
               ("/Inbox/sub/a.wav", "/Processed/a.wav"), ("/Inbox/a.wav", "/Processed/sub/a.wav")]
        for src, dest in bad:
            with self.assertRaises(Blocked, msg=f"{src} -> {dest}"):
                dbx.move(src, dest)

    def test_downloads_only_from_inbox_and_uploads_only_to_done_or_failed(self):
        dbx = self.connect(FakeDropbox())
        with self.assertRaises(Blocked):
            dbx.download("/Processed/a.wav", Path("unused"))
        for dest in ("/Inbox/a.wav", "/Processed/a.wav", "/Other/a.txt"):
            with self.assertRaises(Blocked, msg=dest):
                dbx.upload(Path(__file__), dest)

    def test_assets_can_be_read_but_never_changed(self):
        fake = FakeDropbox(files={"/Assets/Intro.wav": b"intro"}, folders=("/Assets",))
        dbx = self.connect(fake)
        with mock.patch.object(cloud_run.requests, "post", fake.post):
            dbx.download("/Assets/Intro.wav", Path(self.tmp_file()))
        for action in (lambda: dbx.upload(Path(__file__), "/Assets/Intro.wav"),
                       lambda: dbx.upload(Path(__file__), "/Assets/new.wav"),
                       lambda: dbx.call("files/create_folder_v2", {"path": "/Assets/x"}),
                       lambda: dbx.move("/Assets/Intro.wav", "/Processed/Intro.wav"),
                       lambda: dbx.move("/Inbox/a.wav", "/Assets/a.wav")):
            with self.assertRaises(Blocked):
                action()
        self.assertEqual(fake.files["/assets/intro.wav"][1], b"intro")

    def tmp_file(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        return Path(d.name) / "f"

    def test_share_links_only_for_done(self):
        fake = FakeDropbox()
        fake.can_share = True
        dbx = self.connect(fake)
        with mock.patch.object(cloud_run.requests, "post", fake.post):
            self.assertEqual(dbx.folder_link("/Done/Midtown/S"), "https://dropbox.test/done/midtown/s")
            for path in ("/Inbox", "/Processed/x.json", "/Assets", "/Failed/a.log", "/Done/../Inbox"):
                with self.assertRaises(Blocked, msg=path):
                    dbx.call("sharing/create_shared_link_with_settings", {"path": path})
        (args,) = [a for e, a in fake.requests if e == "sharing/create_shared_link_with_settings"]
        self.assertEqual(args["settings"], {"audience": "team", "access": "viewer", "allow_download": True})

    def test_fetch_assets_finds_intro_and_outro_by_name(self):
        fake = FakeDropbox(files={"/Assets/Assembly Podcast Intro.wav": b"i", "/Assets/Assembly Podcast Outro.wav": b"o",
                                  "/Assets/notes.txt": b"n"}, folders=("/Assets",))
        dbx = self.connect(fake)
        dest = self.tmp_file().parent / "assets"
        with mock.patch.object(cloud_run.requests, "post", fake.post):
            intro, outro = cloud_run.fetch_assets(dbx, dest)
        self.assertEqual((intro.read_bytes(), outro.read_bytes()), (b"i", b"o"))

    def test_missing_assets_folder_is_not_created(self):
        fake = FakeDropbox(folders=())
        dbx = self.connect(fake)
        with mock.patch.object(cloud_run.requests, "post", fake.post):
            self.assertEqual(cloud_run.fetch_assets(dbx, self.tmp_file()), (None, None))
        self.assertNotIn("files/create_folder_v2", [e for e, _ in fake.requests])

    def test_upload_never_overwrites(self):
        fake = FakeDropbox(files={"/Done/a/a.txt": b"old"})
        dbx = self.connect(fake)
        with mock.patch.object(cloud_run.requests, "post", fake.post):
            dbx.upload(Path(__file__), "/Done/a/a.txt")
        self.assertEqual(fake.files["/done/a/a.txt"][1], b"old")
        self.assertIn("/done/a/a (1).txt", fake.files)


class LayoutTests(unittest.TestCase):
    """What goes at the top of a Done folder and what goes in extras/."""

    ALL = ["S.combined.M.txt", "S.combined.M.srt", "S.deepgram.nova-3.txt", "S.openrouter.n.srt",
           "S.trimmed.mp3", "S.trimmed.srt", "S.trimmed.reviewed.srt", "S.trim.txt",
           "S.episode.mp3", "S.episode.srt", "S.episode.txt", "S.review.md",
           "S.reviewed.M.txt", "S.reviewed.M.srt"]

    def test_top_is_the_episode_and_one_transcript(self):
        where = cloud_run.placement(self.ALL, "S", final=True)
        top = sorted(dest for dest in where.values() if "/" not in dest)
        self.assertEqual(top, ["S.episode.mp3", "S.episode.srt", "S.episode.txt", "S.transcript.txt"])
        self.assertEqual(where["S.reviewed.M.txt"], "S.transcript.txt")   # reviewed beats combined
        self.assertEqual(where["S.combined.M.txt"], "extras/S.combined.M.txt")
        self.assertEqual(where["S.trimmed.mp3"], "extras/S.trimmed.mp3")
        self.assertEqual(len(where), len(self.ALL))   # nothing is dropped

    def test_without_a_review_the_combined_transcript_is_used(self):
        names = ["S.combined.M.txt", "S.combined.M.srt", "S.trimmed.reviewed.srt"]
        self.assertEqual(cloud_run.placement(names, "S", final=True)["S.combined.M.txt"], "S.transcript.txt")

    def test_before_the_review_no_transcript_goes_on_top(self):
        where = cloud_run.placement(["S.combined.M.txt"], "S", final=False)
        self.assertEqual(where, {"S.combined.M.txt": "extras/S.combined.M.txt"})

    def test_dots_in_the_name_are_fine(self):
        where = cloud_run.placement(["2026.08.16 Ps K.combined.M.txt"], "2026.08.16 Ps K", final=True)
        self.assertEqual(where["2026.08.16 Ps K.combined.M.txt"], "2026.08.16 Ps K.transcript.txt")


class FlowTests(Base):
    def test_normal_run(self):
        fake = FakeDropbox(files={"/Inbox/Sunday Service.wav": b"audio", "/Inbox/notes.docx": b"doc"})
        self.assertEqual(self.run_main(fake), 0)
        # The top holds what the team uses (here: the transcript); the rest goes in extras/.
        self.assertEqual(fake.names("/Done"), ["/Done/Sunday Service/Sunday Service.transcript.txt",
                                               f"/Done/Sunday Service/extras/Sunday Service.combined.{M}.srt"])
        self.assertEqual(fake.names("/Processed"), ["/Processed/Sunday Service.wav"])
        self.assertEqual(fake.names("/Inbox"), ["/Inbox/notes.docx"])  # non-audio left alone

    def test_same_name_as_an_earlier_week_gets_a_new_folder(self):
        fake = FakeDropbox(files={"/Inbox/Sunday Service.wav": b"week 2",
                                  "/Done/Sunday Service/Sunday Service.transcript.txt": b"week 1"},
                           folders=("/Inbox", "/Done", "/Done/Sunday Service"))
        self.assertEqual(self.run_main(fake), 0)
        self.assertEqual(fake.files["/done/sunday service/sunday service.transcript.txt"][1], b"week 1")
        self.assertIn("/Done/Sunday Service (2)/Sunday Service.transcript.txt", fake.names("/Done"))

    def test_same_stem_different_type_in_one_run(self):
        fake = FakeDropbox(files={"/Inbox/Service.wav": b"a", "/Inbox/Service.mp4": b"b"})
        self.assertEqual(self.run_main(fake), 0)
        folders = {"/".join(p.split("/")[:3]) for p in fake.names("/Done")}
        self.assertEqual(folders, {"/Done/Service", "/Done/Service (2)"})

    def test_failure_moves_to_failed_with_log(self):
        fake = FakeDropbox(files={"/Inbox/bad.wav": b"x"})
        self.assertEqual(self.run_main(fake, process=fake_process(fail=True)), 1)
        self.assertEqual(fake.names("/Failed"), ["/Failed/bad.wav", "/Failed/bad.wav.log"])
        self.assertEqual(fake.names("/Done"), [])

    def test_review_off_without_anthropic_key(self):
        seen = []

        def capture(cmd, **kw):
            seen.append(cmd)
            return fake_process()(cmd, **kw)
        self.run_main(FakeDropbox(files={"/Inbox/a.wav": b"x"}), process=capture)
        self.assertIn("--no-review", seen[0])

    def test_dry_run_changes_nothing(self):
        fake = FakeDropbox(files={"/Inbox/a.wav": b"x"}, folders=())
        before = dict(fake.files)
        calls = []
        self.assertEqual(self.run_main(fake, "--dry-run", process=lambda *a, **k: calls.append(a)), 0)
        self.assertEqual(fake.files, before)
        self.assertEqual(calls, [])  # nothing processed
        writes = [e for e, _ in fake.requests if e not in cloud_run.READ_ENDPOINTS]
        self.assertEqual(writes, [])

    def test_no_request_ever_deletes(self):
        fake = FakeDropbox(files={"/Inbox/a.wav": b"x", "/Inbox/b.wav": b"y"})
        self.run_main(fake)
        self.assertFalse([e for e, _ in fake.requests if "delete" in e])



def shared_files():
    return {"/Midtown/Nov 29 2nd service.wav": (b"mid", "2026-12-06T15:00:00Z", "id:mid1"),
            "/Midtown/old week.wav": (b"old", "2026-11-22T15:00:00Z", "id:old1"),
            "/Midtown/notes.txt": (b"txt", "2026-12-06T15:00:00Z", "id:txt1"),
            "/Etobicoke/ETO 1st.m4a": (b"eto", "2026-12-06T18:00:00Z", "id:eto1"),
            "/Events/gala.wav": (b"gala", "2026-12-06T12:00:00Z", "id:gala1")}


class SharedFolderTests(Base):
    ARGS = ("--since", "2026-12-06", "--folders", "Midtown,Etobicoke")

    def test_shared_folder_can_only_be_listed_and_downloaded(self):
        dbx = self.connect(FakeDropbox())
        link = {"url": "https://example.invalid/link"}
        for endpoint, args in (("files/create_folder_v2", {"path": "/Midtown/x", "shared_link": link}),
                               ("files/move_v2", {"from_path": "/Midtown/a.wav", "to_path": "/Midtown/b.wav",
                                                  "shared_link": link}),
                               ("files/get_metadata", {"path": "/Midtown/a.wav", "shared_link": link}),
                               ("files/list_folder", {"path": "", "shared_link": link, "recursive": True}),
                               ("files/list_folder", {"path": "/Midtown/../x", "shared_link": link})):
            with self.assertRaises(Blocked, msg=endpoint):
                dbx.call(endpoint, args)
        with self.assertRaises(Blocked):
            dbx.download_shared("link", "Midtown/../../x", Path("unused"))

    def test_processed_only_takes_json_notes(self):
        dbx = self.connect(FakeDropbox())
        for dest in ("/Processed/a.wav", "/Processed/sub/a.json"):
            with self.assertRaises(Blocked, msg=dest):
                dbx.upload(Path(__file__), dest)

    def test_new_recordings_are_processed_once_and_the_shared_folder_never_changes(self):
        fake = FakeDropbox(shared=shared_files())
        before = dict(fake.shared)
        self.assertEqual(self.run_main(fake, *self.ARGS), 0)
        self.assertEqual(fake.names("/Done"), [
            "/Done/Etobicoke/ETO 1st/ETO 1st.transcript.txt", f"/Done/Etobicoke/ETO 1st/extras/ETO 1st.combined.{M}.srt",
            "/Done/Midtown/Nov 29 2nd service/Nov 29 2nd service.transcript.txt",
            f"/Done/Midtown/Nov 29 2nd service/extras/Nov 29 2nd service.combined.{M}.srt"])
        self.assertEqual(fake.names("/Processed"), ["/Processed/Etobicoke - ETO 1st.m4a [eto1].json",
                                                    "/Processed/Midtown - Nov 29 2nd service.wav [mid1].json"])
        note = json.loads(fake.files["/processed/midtown - nov 29 2nd service.wav [mid1].json"][1])
        self.assertEqual(note["results"], "/Done/Midtown/Nov 29 2nd service")
        self.assertEqual(fake.shared, before)
        shared_requests = [e for e, a in fake.requests
                           if "shared_link" in a or (e.startswith("sharing/") and e not in cloud_run.SHARE_ENDPOINTS)]
        self.assertEqual(set(shared_requests), {"files/list_folder", "sharing/get_shared_link_file"})
        # Links for the Slack message only ever name our own /Done folders.
        link_paths = [a["path"] for e, a in fake.requests if e in cloud_run.SHARE_ENDPOINTS]
        self.assertTrue(link_paths and all(p.startswith("/Done/") for p in link_paths))

        calls = []
        self.assertEqual(self.run_main(fake, *self.ARGS, process=lambda *a, **k: calls.append(a)), 0)
        self.assertEqual(calls, [])  # second run: nothing new
        self.assertEqual(fake.shared, before)

    def test_at_most_max_per_run_rest_waits(self):
        fake = FakeDropbox(shared=shared_files())
        self.assertEqual(self.run_main(fake, *self.ARGS, "--max", "1"), 0)
        self.assertEqual(len(fake.names("/Processed")), 1)
        self.assertIn("[mid1]", fake.names("/Processed")[0])  # oldest upload first
        self.assertEqual(self.run_main(fake, *self.ARGS, "--max", "1"), 0)
        self.assertEqual(len(fake.names("/Processed")), 2)

    def test_failure_is_noted_in_failed_and_not_retried(self):
        fake = FakeDropbox(shared={"/Midtown/bad.wav": (b"x", "2026-12-06T15:00:00Z", "id:bad1")})
        self.assertEqual(self.run_main(fake, process=fake_process(fail=True)), 1)
        self.assertEqual(fake.names("/Failed"), ["/Failed/Midtown - bad.wav [bad1].json",
                                                 "/Failed/Midtown - bad.wav [bad1].log"])
        calls = []
        self.assertEqual(self.run_main(fake, process=lambda *a, **k: calls.append(a)), 0)
        self.assertEqual(calls, [])

    def test_dry_run_with_shared_folder_changes_nothing(self):
        fake = FakeDropbox(shared=shared_files(), folders=("/Inbox", "/Processed", "/Failed"))
        before = dict(fake.files)
        calls = []
        self.assertEqual(self.run_main(fake, *self.ARGS, "--dry-run", process=lambda *a, **k: calls.append(a)), 0)
        self.assertEqual((fake.files, calls), (before, []))
        self.assertFalse([e for e, _ in fake.requests if e not in cloud_run.READ_ENDPOINTS])


if __name__ == "__main__":
    unittest.main()
