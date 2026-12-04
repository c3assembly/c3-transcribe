"""Process every new recording in the Dropbox Inbox. This is what the Claude cloud agent runs.

Usage:
    python cloud_run.py              process everything in /Inbox
    python cloud_run.py --check      only check the Dropbox connection and list the Inbox
    python cloud_run.py --dry-run    show what would happen (names, folders) without changing anything

Dropbox layout (inside the app's own folder, Dropbox/Apps/<app name>/):
    /Inbox/<file>          recordings waiting (put small audio here, not 15 GB video)
    /Done/<stem>/          results: <stem>.review.md, captions (.srt) and transcripts (.txt).
                           If that folder already exists (same name as an earlier week), the
                           results go to "/Done/<stem> (2)/" and so on. Nothing is overwritten.
    /Processed/<file>      the recording, moved here once it's done
    /Failed/<file>         the recording, moved here if it failed; <file>.log says why.
                           To try again, move it back to /Inbox.

Safety guard (the Dropbox class enforces it on every request, so a bug can't get around it):
    - never deletes: only list, read, download, upload, create folder and move are allowed
    - only touches /Inbox, /Done, /Processed and /Failed
    - downloads only from /Inbox; uploads only into /Done and /Failed
    - moves only a file from /Inbox to /Processed or /Failed
    - uploads never overwrite: an existing file is kept and the new one is renamed

Needs DROPBOX_APP_KEY, DROPBOX_APP_SECRET and DROPBOX_REFRESH_TOKEN (see dropbox_setup.py),
plus DEEPGRAM_API_KEY and GROQ_API_KEY. The AI review only runs if ANTHROPIC_API_KEY is set.
Exit code 0 = everything worked (or nothing to do), 1 = something failed.
"""

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import requests

from common import SCRIPT_DIR, load_key, recording_dir

API = "https://api.dropboxapi.com/2"
CONTENT = "https://content.dropboxapi.com/2"
AUDIO = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".webm", ".mp4", ".mov", ".mkv"}
PROCESS_TIMEOUT = 90 * 60

# --- Safety guard -------------------------------------------------------------------------------

FOLDERS = ("/inbox", "/done", "/processed", "/failed")
READ_ENDPOINTS = {"files/list_folder", "files/list_folder/continue", "files/get_metadata"}
WRITE_ENDPOINTS = {"files/create_folder_v2", "files/move_v2"}  # upload/download use their own methods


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
        if endpoint not in READ_ENDPOINTS | WRITE_ENDPOINTS:
            raise Blocked(f"Dropbox action {endpoint!r} isn't allowed")
        if endpoint == "files/move_v2":
            check_move(args["from_path"], args["to_path"])
        elif "path" in args:
            check_path(args["path"])
            if args.get("recursive"):
                raise Blocked("Recursive listing isn't needed")
        if self.dry_run and endpoint in WRITE_ENDPOINTS:
            print(f"    [dry run] would {endpoint.split('/')[1]}: {args}")
            return {}
        r = requests.post(f"{API}/{endpoint}", headers=self.auth, json=args, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f"Dropbox {endpoint} failed ({r.status_code}): {r.text[:300]}")
        return r.json()

    def exists(self, path: str) -> bool:
        try:
            self.call("files/get_metadata", {"path": path})
            return True
        except RuntimeError as e:
            if "not_found" in str(e):
                return False
            raise

    def list_files(self, folder: str) -> list[dict]:
        try:
            page = self.call("files/list_folder", {"path": folder})
        except RuntimeError as e:
            if "not_found" in str(e):
                self.call("files/create_folder_v2", {"path": folder})
                return []
            raise
        entries = page["entries"]
        while page["has_more"]:
            page = self.call("files/list_folder/continue", {"cursor": page["cursor"]})
            entries += page["entries"]
        return [e for e in entries if e[".tag"] == "file"]

    def download(self, path: str, dest: Path) -> None:
        check_path(path, ("/inbox",))
        # json.dumps escapes non-ASCII, which the Dropbox-API-Arg header requires.
        headers = {**self.auth, "Dropbox-API-Arg": json.dumps({"path": path})}
        with requests.post(f"{CONTENT}/files/download", headers=headers, stream=True, timeout=600) as r:
            if r.status_code != 200:
                raise RuntimeError(f"Download of {path} failed ({r.status_code}): {r.text[:300]}")
            with open(dest, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)

    def upload(self, local: Path, path: str) -> None:
        check_path(path, ("/done", "/failed"))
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

    def results_folder(self, stem: str) -> str:
        """A /Done folder no earlier week (or other file in this run) is using."""
        stem = stem.strip().rstrip(".") or "recording"
        for n in range(1, 1000):
            path = f"/Done/{stem}" + ("" if n == 1 else f" ({n})")
            if path.lower() not in self.claimed and not self.exists(path):
                self.claimed.add(path.lower())
                return path
        raise RuntimeError(f"Too many results folders named {stem!r}")


# --- Processing ---------------------------------------------------------------------------------

def has_key(name: str) -> bool:
    try:
        load_key(name)
        return True
    except SystemExit:
        return False


def process_one(dbx: Dropbox, entry: dict, work: Path, review: bool) -> tuple[bool, str]:
    name = entry["name"]
    audio = work / name
    out = work / "output"
    print(f"\n=== {name} ({entry['size'] / 1e6:.0f} MB) ===", flush=True)
    dbx.download(entry["path_lower"], audio)

    cmd = [sys.executable, str(SCRIPT_DIR / "process.py"), str(audio), "--out", str(out)]
    r = subprocess.run(cmd + ([] if review else ["--no-review"]),
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=PROCESS_TIMEOUT)
    log = (r.stdout + r.stderr).strip()
    print(log, flush=True)

    if r.returncode != 0:
        log_file = work / f"{name}.log"
        log_file.write_text(log, encoding="utf-8")
        dbx.upload(log_file, f"/Failed/{name}.log")
        dbx.move(entry["path_display"], f"/Failed/{name}")
        return False, log.splitlines()[-1] if log else "process.py failed"

    # Upload the readable results (top level of the recording folder), not the raw JSON in data/.
    folder = dbx.results_folder(audio.stem)
    results = sorted(p for p in recording_dir(out, audio.stem).iterdir() if p.is_file())
    for f in results:
        dbx.upload(f, f"{folder}/{f.name}")
    dbx.move(entry["path_display"], f"/Processed/{name}")
    reviewed = any(f.name.endswith(".review.md") for f in results)
    note = "" if reviewed else " (AI review skipped, see log)" if review else " (AI review off: no ANTHROPIC_API_KEY)"
    return True, f"{len(results)} files in {folder}/" + note


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--check", action="store_true", help="only test the Dropbox connection and list the Inbox")
    p.add_argument("--dry-run", action="store_true", help="show the plan without changing anything in Dropbox")
    args = p.parse_args()

    dbx = Dropbox(dry_run=args.dry_run)
    files = dbx.list_files("/Inbox")
    inbox = [e for e in files if Path(e["name"]).suffix.lower() in AUDIO]
    skipped = [e["name"] for e in files if e not in inbox]
    print(f"Dropbox connected. Inbox: {len(inbox)} recording(s)" + (f", ignoring {skipped}" if skipped else ""))
    for e in inbox:
        print(f"  - {e['name']} ({e['size'] / 1e6:.0f} MB)")
    if args.check or not inbox:
        return

    if args.dry_run:
        print("\nDry run: nothing is downloaded, processed or changed.")
        for e in inbox:
            name = e["name"]
            print(f"  {name}\n    results  -> {dbx.results_folder(Path(name).stem)}/\n"
                  f"    recording -> /Processed/{name}")
        return

    review = has_key("ANTHROPIC_API_KEY")
    print("AI review: " + ("on" if review else "off (no ANTHROPIC_API_KEY), transcripts and captions only"))
    summary = []
    for entry in inbox:
        with tempfile.TemporaryDirectory(prefix="c3-") as tmp:  # one file at a time keeps disk use small
            try:
                ok, msg = process_one(dbx, entry, Path(tmp), review)
            except Exception as e:  # keep going with the other recordings; this one stays in /Inbox
                ok, msg = False, f"{type(e).__name__}: {e}"
            summary.append((entry["name"], ok, msg))

    print("\n=== Summary ===")
    for name, ok, msg in summary:
        print(f"{'DONE  ' if ok else 'FAILED'} {name}: {msg}")
    if not all(ok for _, ok, _ in summary):
        sys.exit(1)


if __name__ == "__main__":
    main()
