"""Process new recordings from Dropbox. This is what the Claude cloud agent runs.

Usage:
    python cloud_run.py                  process new recordings (at most --max per run)
    python cloud_run.py --check          only check the connections and list what's new
    python cloud_run.py --dry-run        show what would happen without changing anything
    python cloud_run.py --since 2026-12-06 --folders Midtown,Hamilton,Etobicoke --max 4
    python cloud_run.py --agent-review   ... and leave the AI review and the message finder to the Claude session
    python cloud_run.py --finish-review  check that session's answers, make the episode, upload the new files

The podcast episode (episode.py): intro + the message (sermon) + outro, levelled, with captions.
  - The intro and outro come from the app's /Assets folder: any audio file with "intro" or "outro" in its
    name. Read only. Without them the episode is just the message.
  - With --agent-review the session also reads sermon.md (the transcript as a timeline) and writes
    sermon.json: where the message starts and ends. The episode is made at --finish-review and cut
    from the original recording, which is kept in the review job until then.
  - Without --agent-review, or if the answer doesn't look right, the episode is the whole service with
    dead air trimmed, and <name>.episode.txt says why. Nobody has to check it for the run to work.

AI review, two ways:
  - ANTHROPIC_API_KEY set (and no --agent-review): process.py reviews through the API (about $0.30 per service).
  - --agent-review: the Claude session running this script does the review itself, free on the Claude plan.
    After uploading each recording's results as usual, the run saves a review job in review_jobs/ and
    lists batch files (data/<stem>.review/batch_NN.md). The session reads each batch and writes the
    answer file named in it, then runs --finish-review. That checks every answer (all spots answered,
    right format), applies them and uploads <name>.review.md and the .reviewed.* files to the same
    /Done folder. If an answer is wrong it says what, changes nothing, and can be run again.

Where recordings come from:
  1. The church's shared folder, read straight from its shared link (SOURCE_LINK). READ ONLY:
     the run only lists and downloads there, never changes anything. It looks at audio files
     directly inside each campus folder (--folders; default: every folder in the link), uploaded
     on or after --since. Each one is processed once, then remembered (see /Processed below).
  2. The app's own /Inbox, for anything dropped in by hand.

Dropbox layout of results (inside the app's own folder, Dropbox/Apps/<app name>/):
    /Done/<campus>/<name>/  only what the team uses: the episode (<name>.episode.mp3/.srt/.txt:
                            audio, captions for Spotify, title, description and where it was cut)
                            and <name>.transcript.txt (the whole service; the reviewed one when the
                            AI review is on). See placement().
        extras/             everything else: each model's transcript and captions (.txt/.srt),
                            the trimmed audio (<name>.trimmed.mp3, dead air cut from start and end;
                            when nothing was cut, only <name>.trim.txt, saying so), <name>.review.md.
                            If <name>/ already exists, the results go to "<name> (2)/" and so on.
                            Nothing is overwritten.
    /Processed/             recordings from /Inbox once done, plus one small "<campus> - <file>
                            [id].json" note per shared-folder recording, so it isn't done twice.
    /Failed/                the same when it failed, with a .log saying why. To try a shared-folder
                            recording again, delete its .json note from /Failed.

Safety guard (the Dropbox class enforces it on every request, so a bug can't get around it):
    - never deletes: only list, read, download, upload, create folder and move are allowed
    - the shared folder: only listing and downloading (no write action can take a shared link)
    - in the app folder, only touches /Inbox, /Done, /Processed, /Failed and (read only) /Assets
    - downloads only from /Inbox and /Assets; uploads only into /Done and /Failed (plus .json notes in
      /Processed); never creates, uploads to or moves anything in /Assets
    - moves only a file from /Inbox to /Processed or /Failed
    - uploads never overwrite: an existing file is kept and the new one is renamed

Needs DROPBOX_APP_KEY, DROPBOX_APP_SECRET and DROPBOX_REFRESH_TOKEN (see dropbox_setup.py),
plus DEEPGRAM_API_KEY and OPENROUTER_API_KEY. SOURCE_LINK is optional (without it only /Inbox is read).
The AI review only runs if ANTHROPIC_API_KEY is set.
Exit code 0 = everything worked (or nothing to do), 1 = something failed.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import requests

import episode
import review
import slack_message
import trim
from common import SCRIPT_DIR, load_key, recording_dir, timed

API = "https://api.dropboxapi.com/2"
CONTENT = "https://content.dropboxapi.com/2"
AUDIO = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".webm", ".mp4", ".mov", ".mkv"}
PROCESS_TIMEOUT = 90 * 60
SHRINK_TIMEOUT = 30 * 60
MAX_UPLOAD = 145_000_000  # single-request Dropbox uploads stop at 150 MB
REVIEW_JOBS = SCRIPT_DIR / "review_jobs"  # local only: recordings waiting for the session's review
ASSETS = "/Assets"  # intro and outro audio, read only
EXTRAS = "extras"   # inside each Done folder: everything the team doesn't need day to day
NOTE_ID = re.compile(r"\[([A-Za-z0-9_-]+)\]\.json$")

# --- Safety guard -------------------------------------------------------------------------------

FOLDERS = ("/inbox", "/done", "/processed", "/failed", "/assets")  # /assets: read only (intro, outro)
READ_ENDPOINTS = {"files/list_folder", "files/list_folder/continue", "files/get_metadata"}
WRITE_ENDPOINTS = {"files/create_folder_v2", "files/move_v2"}  # upload/download use their own methods
SHARED_LINK_ENDPOINTS = {"files/list_folder"}  # the only request that may name the shared folder
# View-only links for the Slack message: only ever for a folder in /Done, never anything else.
SHARE_ENDPOINTS = {"sharing/create_shared_link_with_settings", "sharing/list_shared_links"}


class Blocked(RuntimeError):
    """The safety guard refused a Dropbox action."""


def _top(path: str) -> str:
    """The top-level folder of a Dropbox path ('/Done/x/y.srt' -> '/done'), after basic checks."""
    if not path.startswith("/") or "\\" in path or "/../" in path + "/" or "/./" in path + "/":
        raise Blocked(f"Not a clean Dropbox path: {path!r}")
    return "/" + path.split("/")[1].lower()


def check_path(path: str, allowed=FOLDERS) -> None:
    if _top(path) not in allowed:
        raise Blocked(f"{path!r} is outside {', '.join(allowed)}")


def check_move(src: str, dest: str) -> None:
    src_parts, dest_parts = src.split("/"), dest.split("/")
    if _top(src) != "/inbox" or len(src_parts) != 3:
        raise Blocked(f"Can only move a file straight out of /Inbox, not {src!r}")
    if _top(dest) not in ("/processed", "/failed") or len(dest_parts) != 3:
        raise Blocked(f"Can only move into /Processed or /Failed, not {dest!r}")


def check_upload(path: str) -> None:
    if _top(path) == "/processed":
        if len(path.split("/")) != 3 or not path.endswith(".json"):
            raise Blocked(f"Only .json notes may be added to /Processed, not {path!r}")
        return
    check_path(path, ("/done", "/failed"))


def check_shared_path(path: str) -> None:
    """A path inside the shared folder ('' is its top, '/Midtown/a.wav' a file in it)."""
    if path and (not path.startswith("/") or "\\" in path or "/../" in path + "/" or "/./" in path + "/"):
        raise Blocked(f"Not a clean shared-folder path: {path!r}")


# --- Dropbox client -----------------------------------------------------------------------------

class Dropbox:
    def __init__(self, dry_run: bool = False):
        self.dry_run = dry_run
        self.claimed: set[str] = set()  # /Done folders handed out in this run
        r = requests.post("https://api.dropboxapi.com/oauth2/token", timeout=30, data={
            "grant_type": "refresh_token", "refresh_token": load_key("DROPBOX_REFRESH_TOKEN"),
            "client_id": load_key("DROPBOX_APP_KEY"), "client_secret": load_key("DROPBOX_APP_SECRET")})
        if r.status_code != 200:
            sys.exit(f"Dropbox sign-in failed ({r.status_code}): {r.text[:200]}. Run dropbox_setup.py again.")
        self.auth = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def call(self, endpoint: str, args: dict) -> dict:
        if endpoint not in READ_ENDPOINTS | WRITE_ENDPOINTS | SHARE_ENDPOINTS:
            raise Blocked(f"Dropbox action {endpoint!r} isn't allowed")
        if endpoint in SHARE_ENDPOINTS:
            check_path(args.get("path", ""), ("/done",))
        if args.get("recursive"):
            raise Blocked("Recursive listing isn't needed")
        if "shared_link" in args:
            if endpoint not in SHARED_LINK_ENDPOINTS:
                raise Blocked(f"{endpoint!r} can't be used on the shared folder (it's read only)")
            check_shared_path(args.get("path", ""))
        elif endpoint == "files/move_v2":
            check_move(args["from_path"], args["to_path"])
        elif "path" in args:
            check_path(args["path"])
            if endpoint in WRITE_ENDPOINTS and _top(args["path"]) == "/assets":
                raise Blocked("/Assets is read only")
        if self.dry_run and endpoint in WRITE_ENDPOINTS | SHARE_ENDPOINTS:
            print(f"    [dry run] would {endpoint.split('/')[1]}: {args}")
            return {}
        r = requests.post(f"{API}/{endpoint}", headers=self.auth, json=args, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f"Dropbox {endpoint} failed ({r.status_code}): {r.text[:300]}")
        return r.json()

    def folder_link(self, path: str) -> str:
        """A view-only link to a /Done folder, for people in the church's Dropbox team only.

        Empty if Dropbox won't make one (e.g. the app lacks the sharing.write permission): the Slack
        message then just names the folder. Never fails the run.
        """
        try:
            settings = {"audience": "team", "access": "viewer", "allow_download": True}
            return self.call("sharing/create_shared_link_with_settings",
                             {"path": path, "settings": settings}).get("url", "")
        except RuntimeError as e:
            if "shared_link_already_exists" in str(e):
                try:
                    links = self.call("sharing/list_shared_links", {"path": path, "direct_only": True})["links"]
                    return links[0]["url"] if links else ""
                except RuntimeError as e2:
                    e = e2
            print(f"Slack: no Dropbox link for {path} ({str(e)[:200]})", flush=True)
            return ""

    def exists(self, path: str) -> bool:
        try:
            self.call("files/get_metadata", {"path": path})
            return True
        except RuntimeError as e:
            if "not_found" in str(e):
                return False
            raise

    def _list(self, args: dict) -> list[dict]:
        page = self.call("files/list_folder", args)
        entries = page["entries"]
        while page["has_more"]:
            page = self.call("files/list_folder/continue", {"cursor": page["cursor"]})
            entries += page["entries"]
        return entries

    def list_files(self, folder: str) -> list[dict]:
        try:
            entries = self._list({"path": folder})
        except RuntimeError as e:
            if "not_found" in str(e):
                self.call("files/create_folder_v2", {"path": folder})
                return []
            raise
        return [e for e in entries if e[".tag"] == "file"]

    def list_shared(self, link: str, path: str = "") -> list[dict]:
        """List one folder of the shared folder (read only)."""
        return self._list({"path": path, "shared_link": {"url": link}})

    def _stream_to(self, url: str, headers: dict, dest: Path, what: str) -> None:
        with requests.post(url, headers=headers, stream=True, timeout=600) as r:
            if r.status_code != 200:
                raise RuntimeError(f"Download of {what} failed ({r.status_code}): {r.text[:300]}")
            with open(dest, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)

    def download(self, path: str, dest: Path) -> None:
        check_path(path, ("/inbox", "/assets"))
        # json.dumps escapes non-ASCII, which the Dropbox-API-Arg header requires.
        self._stream_to(f"{CONTENT}/files/download",
                        {**self.auth, "Dropbox-API-Arg": json.dumps({"path": path})}, dest, path)

    def download_shared(self, link: str, path: str, dest: Path) -> None:
        """Download a copy of one file from the shared folder. Read only: nothing changes there."""
        check_shared_path(path)
        self._stream_to(f"{CONTENT}/sharing/get_shared_link_file",
                        {**self.auth, "Dropbox-API-Arg": json.dumps({"url": link, "path": path})},
                        dest, f"shared folder {path}")

    def upload(self, local: Path, path: str) -> None:
        check_upload(path)
        if self.dry_run:
            print(f"    [dry run] would upload {path}")
            return
        # "add" + autorename: if the file already exists, keep it and save this one as "name (1)".
        # Single-request upload handles files up to 150 MB; results are a few MB at most.
        headers = {**self.auth, "Content-Type": "application/octet-stream",
                   "Dropbox-API-Arg": json.dumps({"path": path, "mode": "add", "autorename": True, "mute": True})}
        r = requests.post(f"{CONTENT}/files/upload", headers=headers, data=local.read_bytes(), timeout=300)
        if r.status_code != 200:
            raise RuntimeError(f"Upload to {path} failed ({r.status_code}): {r.text[:300]}")

    def move(self, src: str, dest: str) -> None:
        self.call("files/move_v2", {"from_path": src, "to_path": dest, "autorename": True})

    def results_folder(self, stem: str, campus: str = "") -> str:
        """A /Done folder no earlier week (or other file in this run) is using."""
        stem = stem.strip().rstrip(".") or "recording"
        base = f"/Done/{campus}/{stem}" if campus else f"/Done/{stem}"
        for n in range(1, 1000):
            path = base + ("" if n == 1 else f" ({n})")
            if path.lower() not in self.claimed and not self.exists(path):
                self.claimed.add(path.lower())
                return path
        raise RuntimeError(f"Too many results folders named {stem!r}")

    def done_ids(self) -> set[str]:
        """Shared-folder recordings already handled (their notes in /Processed and /Failed)."""
        ids = set()
        for folder in ("/Processed", "/Failed"):
            for e in self.list_files(folder):
                m = NOTE_ID.search(e["name"])
                if m:
                    ids.add(m.group(1))
        return ids


# --- Finding new recordings in the shared folder ---------------------------------------------

def find_shared(dbx: Dropbox, link: str, folders: list[str], since: str) -> list[dict]:
    """Audio files directly inside the chosen campus folders, uploaded on/after `since`, oldest first."""
    wanted = {f.lower() for f in folders}
    found = []
    for top in dbx.list_shared(link):
        if top[".tag"] != "folder" or (wanted and top["name"].lower() not in wanted):
            continue
        for e in dbx.list_shared(link, f"/{top['name']}"):
            if e[".tag"] != "file" or Path(e["name"]).suffix.lower() not in AUDIO:
                continue
            if since and e.get("server_modified", "")[:10] < since:
                continue
            found.append({"campus": top["name"], "name": e["name"], "path": f"/{top['name']}/{e['name']}",
                          "id": e["id"].removeprefix("id:"), "size": e.get("size", 0),
                          "uploaded": e.get("server_modified", "")})
    return sorted(found, key=lambda i: i["uploaded"])


def note_name(item: dict) -> str:
    safe = re.sub(r'[\\/:*?"<>|]', "_", f"{item['campus']} - {item['name']}")
    return f"{safe} [{item['id']}].json"


# --- Processing ---------------------------------------------------------------------------------

def has_key(name: str) -> bool:
    try:
        load_key(name)
        return True
    except SystemExit:
        return False


def shrink(src: Path, dest: Path) -> None:
    """Small mono speech audio (about 30 MB per hour). Same accuracy, much less to upload."""
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-map", "0:a:0",
                    "-ac", "1", "-ar", "16000", "-b:a", "64k", str(dest)],
                   check=True, capture_output=True, timeout=SHRINK_TIMEOUT)


def run_process(audio: Path, work: Path, review: bool) -> tuple[bool, str, Path]:
    out = work / "output"
    cmd = [sys.executable, str(SCRIPT_DIR / "process.py"), str(audio), "--out", str(out)]
    r = subprocess.run(cmd + ([] if review else ["--no-review"]),
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=PROCESS_TIMEOUT)
    log = (r.stdout + r.stderr).strip()
    print(log, flush=True)
    return r.returncode == 0, log, out


def make_trim(audio: Path, out: Path, source: Path) -> str:
    """Trimmed audio + shifted captions. A problem here never fails the transcript."""
    try:
        trim.run(audio, out, source)
        return ""
    except (SystemExit, Exception) as e:
        print(f"Trim skipped: {e}", flush=True)
        return " (trim skipped, see log)"


def fetch_assets(dbx: Dropbox, dest: Path) -> tuple[Path | None, Path | None]:
    """Download the intro and outro from /Assets (any audio file with "intro" / "outro" in its name).

    Read only: a missing /Assets folder isn't created, it just means no intro or outro.
    """
    try:
        entries = dbx._list({"path": ASSETS})
    except RuntimeError as e:
        if "not_found" in str(e):
            return None, None
        raise
    audio = sorted((e for e in entries if e[".tag"] == "file" and Path(e["name"]).suffix.lower() in AUDIO),
                   key=lambda e: e["name"].lower())
    found = []
    for kind in ("intro", "outro"):
        match = next((e for e in audio if kind in e["name"].lower()), None)
        if match is None:
            found.append(None)
            continue
        dest.mkdir(parents=True, exist_ok=True)
        local = dest / f"{kind}{Path(match['name']).suffix.lower()}"
        if not local.exists():
            dbx.download(f"{ASSETS}/{match['name']}", local)
        found.append(local)
    return found[0], found[1]


def make_episode(dbx: Dropbox, audio: Path, out: Path, source: Path, work: Path) -> str:
    """Intro + message + outro (episode.py). A problem here never fails the transcript."""
    try:
        intro, outro = fetch_assets(dbx, work / "assets")
        return "; " + episode.run(audio, out, source, intro, outro)
    except (SystemExit, Exception) as e:
        print(f"Episode skipped: {e}", flush=True)
        return " (episode skipped, see log)"


def placement(names: list[str], stem: str, final: bool) -> dict[str, str]:
    """Where each result file goes inside its Done folder: {file name: path in the folder}.

    The top holds only what the team uses: the episode (.mp3, .txt, .srt) and, once the AI review
    is over (`final`), one transcript of the whole service as <stem>.transcript.txt (the reviewed
    one if there is one). Everything else goes in extras/, so nothing is lost for troubleshooting.
    """
    top = {f"{stem}.episode.{ext}" for ext in ("mp3", "txt", "srt")}
    transcript = None
    if final:
        for kind in ("reviewed", "combined"):
            found = sorted(n for n in names if n.startswith(f"{stem}.{kind}.") and n.endswith(".txt"))
            if found:
                transcript = found[0]
                break
    return {n: n if n in top else f"{stem}.transcript.txt" if n == transcript else f"{EXTRAS}/{n}"
            for n in names}


def upload_results(dbx: Dropbox, audio: Path, out: Path, folder: str, review: bool, agent: bool = False) -> str:
    # Upload the readable results (top level of the recording folder), not the raw JSON in data/.
    # With --agent-review the review isn't done yet, so the transcript for the top comes at --finish-review.
    results = sorted(p for p in recording_dir(out, audio.stem).iterdir() if p.is_file())
    where = placement([p.name for p in results], audio.stem, final=not agent)
    too_big = [f.name for f in results if f.stat().st_size > MAX_UPLOAD]
    for f in results:
        if f.name not in too_big:
            dbx.upload(f, f"{folder}/{where[f.name]}")
    reviewed = any(f.name.endswith(".review.md") for f in results)
    note = ("" if reviewed or agent else " (AI review skipped, see log)" if review
            else " (AI review off: no ANTHROPIC_API_KEY)")
    if too_big:
        note += f" (too big to upload: {', '.join(too_big)})"
    return f"{len(results) - len(too_big)} files in {folder}/" + note


# --- AI review by the Claude session running this script (--agent-review) --------------------------

def save_review_job(audio: Path, out: Path, folder: str, source: Path) -> str:
    """Keep what the review and the episode need and write the session's tasks. Never fails the recording.

    The original recording is moved into the job (the episode is cut from it once the session has
    said where the message is) and deleted when the job is finished.
    """
    try:
        job = REVIEW_JOBS / re.sub(r'[\\/:*?"<>|]+', " - ", folder.strip("/"))
        if job.exists():
            shutil.rmtree(job)
        rec = recording_dir(out, audio.stem)
        uploaded = sorted(p.name for p in rec.iterdir() if p.is_file())
        shutil.copytree(rec, job / "output" / audio.stem, ignore=shutil.ignore_patterns("*.mp3", "*.wav"))
        kept = job / "source" / f"original{source.suffix.lower()}"
        kept.parent.mkdir()
        shutil.move(str(source), str(kept))
        (job / "job.json").write_text(json.dumps({"audio": audio.name, "folder": folder, "uploaded": uploaded,
                                                  "source": kept.relative_to(job).as_posix()},
                                                 indent=1), encoding="utf-8")
        pairs = review.export(Path(audio.name), job / "output")
        episode.export(Path(audio.name), job / "output")
        return f" (AI review: {len(pairs)} batch(es) and the message finder waiting for this session)"
    except (SystemExit, Exception) as e:
        print(f"Review job not saved: {e}", flush=True)
        return " (AI review job not saved, see log)"


def pending_jobs() -> list[tuple[Path, dict]]:
    return [(j.parent, json.loads(j.read_text(encoding="utf-8"))) for j in sorted(REVIEW_JOBS.glob("*/job.json"))]


def print_review_todo() -> None:
    jobs = pending_jobs()
    if not jobs:
        return
    print("\n=== AI review for this session ===")
    print("For each file below: read it and write ONLY the JSON answer to the answer file it names.\n"
          "Then run: python cloud_run.py --finish-review")
    for job, info in jobs:
        folder = review.session_dir(Path(info["audio"]), job / "output")
        batches = sorted(folder.glob("batch_*.md"))
        print(f"{info['folder']}: {len(batches)} review batch(es) and the message finder")
        tasks = [(b, folder / b.name.replace("batch_", "answer_").replace(".md", ".json")) for b in batches]
        tasks.append(episode.task_paths(Path(info["audio"]), job / "output"))
        for task, answer in tasks:
            print(f"  read  {task}\n  write {answer}" + ("   (already written)" if answer.exists() else ""))


def finish_reviews(dbx: Dropbox) -> list[tuple[str, bool, str, dict | None]]:
    summary = []
    for job, info in pending_jobs():
        audio, out = Path(info["audio"]), job / "output"
        problems = episode.answer_problems(audio, out)   # checked first: nothing is applied unless all are fine
        try:
            with timed("apply review answers"):
                report, review_problems = review.import_answers(audio, out) if not problems else (None, [])
        except (SystemExit, Exception) as e:
            report, review_problems = None, [str(e)]
        problems += review_problems
        if problems:
            summary.append((info["folder"], False, "answers need fixing, nothing uploaded:\n    - "
                            + "\n    - ".join(problems), None))
            continue
        source = job / info["source"] if info.get("source") else None
        with timed("episode"):
            made = (make_episode(dbx, audio, out, source, job) if source and source.exists()
                    else " (episode skipped: the original recording wasn't kept)")
        rec = recording_dir(out, audio.stem)
        files = sorted(p for p in rec.iterdir() if p.is_file())
        where = placement([p.name for p in files], audio.stem, final=True)
        # New files, plus the transcript for the top (it may be the combined one, already in extras/).
        new = [p for p in files if p.name not in info["uploaded"] or where[p.name] == f"{audio.stem}.transcript.txt"]
        with timed("upload"):
            for f in new:
                dbx.upload(f, f"{info['folder']}/{where[f.name]}")
        first = report.read_text(encoding="utf-8").splitlines()[2] if report else ""
        brief = slack_message.episode_brief(rec, audio.stem, info["folder"])   # before the job is moved away
        if not dbx.dry_run:
            for kept in ("source", "assets"):   # the big audio files aren't needed any more
                shutil.rmtree(job / kept, ignore_errors=True)
            done = REVIEW_JOBS / "_done" / job.name
            if done.exists():
                shutil.rmtree(done)
            done.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(job), str(done))
        summary.append((info["folder"], True, f"{len(new)} file(s) uploaded{made}. {first}", brief))
    return summary


def process_inbox(dbx: Dropbox, entry: dict, work: Path, review: bool,
                  agent: bool = False) -> tuple[bool, str, dict | None]:
    name = entry["name"]
    audio = work / name
    print(f"\n=== Inbox: {name} ({entry['size'] / 1e6:.0f} MB) ===", flush=True)
    with timed("download"):
        dbx.download(entry["path_lower"], audio)
    with timed("transcribe + merge (process.py)"):
        ok, log, out = run_process(audio, work, review)
    if not ok:
        log_file = work / f"{name}.log"
        log_file.write_text(log, encoding="utf-8")
        dbx.upload(log_file, f"/Failed/{name}.log")
        dbx.move(entry["path_display"], f"/Failed/{name}")
        return False, (log.splitlines()[-1] if log else "process.py failed"), None
    with timed("trim"):
        trimmed = make_trim(audio, out, audio)
    if not agent:   # with --agent-review the episode is made once the session has found the message
        with timed("episode"):
            trimmed += make_episode(dbx, audio, out, audio, work)
    folder = dbx.results_folder(audio.stem)
    with timed("upload"):
        msg = upload_results(dbx, audio, out, folder, review, agent) + trimmed
    if agent:
        msg += save_review_job(audio, out, folder, audio)
    dbx.move(entry["path_display"], f"/Processed/{name}")
    return True, msg, episode_brief(out, audio.stem, folder, agent)


def process_shared(dbx: Dropbox, link: str, item: dict, work: Path, review: bool,
                   agent: bool = False) -> tuple[bool, str, dict | None]:
    print(f"\n=== {item['path']} ({item['size'] / 1e6:.0f} MB) ===", flush=True)
    original = work / "download" / f"original{Path(item['name']).suffix.lower()}"
    original.parent.mkdir()
    with timed("download"):
        dbx.download_shared(link, item["path"], original)
    audio = work / f"{Path(item['name']).stem}.mp3"
    with timed("shrink"):
        shrink(original, audio)  # the original is kept until the end: the trimmed episode is cut from it
    print(f"Shrunk to {audio.stat().st_size / 1e6:.0f} MB", flush=True)

    with timed("transcribe + merge (process.py)"):
        ok, log, out = run_process(audio, work, review)
    note = {"source": item["path"], "id": item["id"], "size": item["size"], "uploaded": item["uploaded"],
            "processed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ok": ok}
    note_file = work / "note.json"
    if not ok:
        log_file = work / "run.log"
        log_file.write_text(log, encoding="utf-8")
        dbx.upload(log_file, f"/Failed/{note_name(item)[:-5]}.log")
        note_file.write_text(json.dumps(note, indent=1), encoding="utf-8")
        dbx.upload(note_file, f"/Failed/{note_name(item)}")
        return False, (log.splitlines()[-1] if log else "process.py failed"), None
    with timed("trim"):
        trimmed = make_trim(audio, out, original)
    if not agent:   # with --agent-review the episode is made once the session has found the message
        with timed("episode"):
            trimmed += make_episode(dbx, audio, out, original, work)
    folder = dbx.results_folder(audio.stem, item["campus"])
    with timed("upload"):
        msg = upload_results(dbx, audio, out, folder, review, agent) + trimmed
    if agent:
        msg += save_review_job(audio, out, folder, original)
    note["results"] = folder
    note_file.write_text(json.dumps(note, indent=1), encoding="utf-8")
    dbx.upload(note_file, f"/Processed/{note_name(item)}")
    return True, msg, episode_brief(out, audio.stem, folder, agent)


def episode_brief(out: Path, stem: str, folder: str, agent: bool) -> dict | None:
    """For the Slack message. None with --agent-review: the episode is made later, at --finish-review."""
    return None if agent else slack_message.episode_brief(recording_dir(out, stem), stem, folder)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--check", action="store_true", help="only test the connections and list what's new")
    p.add_argument("--dry-run", action="store_true", help="show the plan without changing anything in Dropbox")
    p.add_argument("--since", default="", help="shared folder: only files uploaded on/after this date (YYYY-MM-DD)")
    p.add_argument("--folders", default="", help="shared folder: comma-separated campus folders (default: all)")
    p.add_argument("--max", type=int, default=4, help="most recordings per run (default 4: one per campus)")
    p.add_argument("--agent-review", action="store_true",
                   help="leave the AI review to the Claude session running this (free on the Claude plan)")
    p.add_argument("--finish-review", action="store_true",
                   help="check the session's review answers and upload the reviewed files (nothing else)")
    args = p.parse_args()
    if args.since and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.since):
        sys.exit("--since must look like 2026-12-06")
    folders = [f.strip() for f in args.folders.split(",") if f.strip()]
    limit = max(args.max, 0)

    dbx = Dropbox(dry_run=args.dry_run)
    if args.finish_review:
        summary = finish_reviews(dbx)
        print("\n=== AI review summary ===")
        for label, ok, msg, _ in summary:
            print(f"{'DONE  ' if ok else 'FIX   '} {label}: {msg}")
        if not summary:
            print("No review jobs waiting.")
        elif not args.dry_run:
            add_links(dbx, summary)
            slack_message.send(slack_message.report(
                [slack_message.line(label, ok, msg, brief, fixing=not ok) for label, ok, msg, brief in summary]))
        if not all(ok for _, ok, _, _ in summary):
            print("Fix the answer files listed above, then run --finish-review again.")
            sys.exit(1)
        return

    files = dbx.list_files("/Inbox")
    inbox = [e for e in files if Path(e["name"]).suffix.lower() in AUDIO]
    skipped = [e["name"] for e in files if e not in inbox]
    print(f"Dropbox connected. Inbox: {len(inbox)} recording(s)" + (f", ignoring {skipped}" if skipped else ""))
    for e in inbox:
        print(f"  - {e['name']} ({e['size'] / 1e6:.0f} MB)")

    link, new = None, []
    if has_key("SOURCE_LINK"):
        link = load_key("SOURCE_LINK")
        found = find_shared(dbx, link, folders, args.since)
        done = dbx.done_ids()
        new = [i for i in found if i["id"] not in done]
        print(f"Shared folder ({', '.join(folders) or 'all folders'}"
              f"{', since ' + args.since if args.since else ''}): "
              f"{len(found)} recording(s), {len(new)} not done yet")
        for i in new:
            print(f"  - {i['path']} ({i['size'] / 1e6:.0f} MB, uploaded {i['uploaded'][:10]})")
    else:
        print("No SOURCE_LINK set: only the Inbox is checked.")

    queue = [("inbox", e) for e in inbox] + [("shared", i) for i in new]
    todo, waiting = queue[:limit], queue[limit:]
    if waiting:
        print(f"This run does {len(todo)}; {len(waiting)} more wait for the next run (--max {args.max}).")
    if args.check or not todo:
        return

    if args.dry_run:
        print("\nDry run: nothing is downloaded, processed or changed.")
        for kind, e in todo:
            if kind == "inbox":
                print(f"  {e['name']}\n    results  -> {dbx.results_folder(Path(e['name']).stem)}/\n"
                      f"    recording -> /Processed/{e['name']}")
            else:
                print(f"  {e['path']}\n    results -> {dbx.results_folder(Path(e['name']).stem, e['campus'])}/\n"
                      f"    note    -> /Processed/{note_name(e)}")
        return

    agent = args.agent_review
    review = has_key("ANTHROPIC_API_KEY") and not agent
    print("AI review: " + ("by this Claude session (--agent-review)" if agent else "on (API)" if review
                           else "off (no ANTHROPIC_API_KEY), transcripts and captions only"))
    summary = []
    for kind, entry in todo:
        label = entry["name"] if kind == "inbox" else entry["path"]
        with tempfile.TemporaryDirectory(prefix="c3-") as tmp:  # one file at a time keeps disk use small
            try:
                if kind == "inbox":
                    ok, msg, brief = process_inbox(dbx, entry, Path(tmp), review, agent)
                else:
                    ok, msg, brief = process_shared(dbx, link, entry, Path(tmp), review, agent)
            except Exception as e:  # keep going with the others; this one is tried again next run
                ok, msg, brief = False, f"{type(e).__name__}: {e}", None
            summary.append((label, ok, msg, brief))

    print("\n=== Summary ===")
    for label, ok, msg, _ in summary:
        print(f"{'DONE  ' if ok else 'FAILED'} {label}: {msg}")
    if waiting:
        print(f"{len(waiting)} recording(s) left for the next run.")
    post_summary(dbx, summary, len(waiting), agent)
    if agent:
        print_review_todo()
    if not all(ok for _, ok, _, _ in summary):
        sys.exit(1)


def add_links(dbx: Dropbox, summary: list) -> None:
    """Give each finished recording's Slack line a link to its Done folder (when Dropbox allows it)."""
    for _, _, _, brief in summary:
        if brief and brief.get("folder"):
            brief["link"] = dbx.folder_link(brief["folder"])


def post_summary(dbx: Dropbox, summary: list, waiting: int, agent: bool) -> None:
    """Slack: every recording; with --agent-review only the failures (--finish-review announces the rest)."""
    shown = [s for s in summary if not (agent and s[1])]
    if not shown:
        return
    add_links(dbx, shown)
    notes = []
    if len(shown) < len(summary):
        notes.append(f"{len(summary) - len(shown)} other(s) are with Claude for review; "
                     "another message follows when their episodes are ready.")
    if waiting:
        notes.append(f"{waiting} more recording(s) wait for the next run.")
    slack_message.send(slack_message.report(
        [slack_message.line(label, ok, msg, brief) for label, ok, msg, brief in shown], " ".join(notes)))


def cli() -> None:
    """main(), but a run that stops with an error still tells the Slack channel (then fails as before)."""
    try:
        main()
    except Exception as e:
        if not {"--check", "--dry-run"} & set(sys.argv):
            slack_message.send(slack_message.crashed(e))
        raise


if __name__ == "__main__":
    cli()
