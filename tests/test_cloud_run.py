"""Checks the Dropbox safety guard and the Inbox -> Done/Processed flow against a fake Dropbox.

    python -m unittest discover -s tests -v

No network, no API keys, nothing is sent anywhere.
"""

import json
import sys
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

    def __init__(self, files=None, folders=("/Inbox",)):
        self.files = {p.lower(): (p, data) for p, data in (files or {}).items()}
        self.folders = {f.lower() for f in folders}
        self.requests = []  # (endpoint, args) for everything except sign-in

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


def fake_process(results=(".txt", ".srt"), fail=False):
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
        self.patches = [mock.patch.object(cloud_run, "load_key", lambda name: "fake")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def connect(self, fake, dry_run=False):
        with mock.patch.object(cloud_run.requests, "post", fake.post):
            return Dropbox(dry_run=dry_run)

    def run_main(self, fake, *argv, process=None, has_anthropic=False):
        with mock.patch.object(cloud_run.requests, "post", fake.post), \
             mock.patch.object(cloud_run.subprocess, "run", process or fake_process()), \
             mock.patch.object(cloud_run, "has_key", lambda name: has_anthropic), \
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

    def test_upload_never_overwrites(self):
        fake = FakeDropbox(files={"/Done/a/a.txt": b"old"})
        dbx = self.connect(fake)
        with mock.patch.object(cloud_run.requests, "post", fake.post):
            dbx.upload(Path(__file__), "/Done/a/a.txt")
        self.assertEqual(fake.files["/done/a/a.txt"][1], b"old")
        self.assertIn("/done/a/a (1).txt", fake.files)


class FlowTests(Base):
    def test_normal_run(self):
        fake = FakeDropbox(files={"/Inbox/Sunday Service.wav": b"audio", "/Inbox/notes.docx": b"doc"})
        self.assertEqual(self.run_main(fake), 0)
        self.assertEqual(fake.names("/Done"), ["/Done/Sunday Service/Sunday Service.srt",
                                               "/Done/Sunday Service/Sunday Service.txt"])
        self.assertEqual(fake.names("/Processed"), ["/Processed/Sunday Service.wav"])
        self.assertEqual(fake.names("/Inbox"), ["/Inbox/notes.docx"])  # non-audio left alone

    def test_same_name_as_an_earlier_week_gets_a_new_folder(self):
        fake = FakeDropbox(files={"/Inbox/Sunday Service.wav": b"week 2",
                                  "/Done/Sunday Service/Sunday Service.txt": b"week 1"},
                           folders=("/Inbox", "/Done", "/Done/Sunday Service"))
        self.assertEqual(self.run_main(fake), 0)
        self.assertEqual(fake.files["/done/sunday service/sunday service.txt"][1], b"week 1")
        self.assertIn("/Done/Sunday Service (2)/Sunday Service.txt", fake.names("/Done"))

    def test_same_stem_different_type_in_one_run(self):
        fake = FakeDropbox(files={"/Inbox/Service.wav": b"a", "/Inbox/Service.mp4": b"b"})
        self.assertEqual(self.run_main(fake), 0)
        folders = {p.rsplit("/", 1)[0] for p in fake.names("/Done")}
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


if __name__ == "__main__":
    unittest.main()
