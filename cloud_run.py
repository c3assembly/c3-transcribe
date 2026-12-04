"""Process every new recording in the Dropbox Inbox. This is what the Claude cloud agent runs.

Usage:
    python cloud_run.py            process everything in /Inbox
    python cloud_run.py --check    only check the Dropbox connection and list the Inbox

Dropbox layout (inside the app's own folder, Dropbox/Apps/<app name>/):
    /Inbox/<file>          recordings waiting (put small audio here, not 15 GB video)
    /Done/<stem>/          results: <stem>.review.md, captions (.srt) and transcripts (.txt)
    /Processed/<file>      the recording, moved here once it's done
    /Failed/<file>         the recording, moved here if it failed; <file>.log says why.
                           To try again, move it back to /Inbox.

Needs DROPBOX_APP_KEY, DROPBOX_APP_SECRET and DROPBOX_REFRESH_TOKEN (see dropbox_setup.py),
plus the keys process.py needs. Exit code 0 = everything worked (or nothing to do), 1 = something failed.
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


class Dropbox:
    def __init__(self):
        r = requests.post("https://api.dropboxapi.com/oauth2/token", timeout=30, data={
            "grant_type": "refresh_token", "refresh_token": load_key("DROPBOX_REFRESH_TOKEN"),
            "client_id": load_key("DROPBOX_APP_KEY"), "client_secret": load_key("DROPBOX_APP_SECRET")})
        if r.status_code != 200:
            sys.exit(f"Dropbox sign-in failed ({r.status_code}): {r.text[:200]}. Run dropbox_setup.py again.")
        self.auth = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def call(self, endpoint: str, args: dict) -> dict:
        r = requests.post(f"{API}/{endpoint}", headers=self.auth, json=args, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f"Dropbox {endpoint} failed ({r.status_code}): {r.text[:300]}")
        return r.json()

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
        # json.dumps escapes non-ASCII, which the Dropbox-API-Arg header requires.
        headers = {**self.auth, "Dropbox-API-Arg": json.dumps({"path": path})}
        with requests.post(f"{CONTENT}/files/download", headers=headers, stream=True, timeout=600) as r:
            if r.status_code != 200:
                raise RuntimeError(f"Download of {path} failed ({r.status_code}): {r.text[:300]}")
            with open(dest, "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)

    def upload(self, local: Path, path: str) -> None:
        # Single-request upload handles files up to 150 MB; results are a few MB at most.
        headers = {**self.auth, "Content-Type": "application/octet-stream",
                   "Dropbox-API-Arg": json.dumps({"path": path, "mode": "overwrite", "mute": True})}
        r = requests.post(f"{CONTENT}/files/upload", headers=headers, data=local.read_bytes(), timeout=300)
        if r.status_code != 200:
            raise RuntimeError(f"Upload to {path} failed ({r.status_code}): {r.text[:300]}")

    def move(self, src: str, dest: str) -> None:
        self.call("files/move_v2", {"from_path": src, "to_path": dest, "autorename": True})


def process_one(dbx: Dropbox, entry: dict, work: Path) -> tuple[bool, str]:
    name = entry["name"]
    audio = work / name
    out = work / "output"
    print(f"\n=== {name} ({entry['size'] / 1e6:.0f} MB) ===", flush=True)
    dbx.download(entry["path_lower"], audio)

    r = subprocess.run([sys.executable, str(SCRIPT_DIR / "process.py"), str(audio), "--out", str(out)],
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
    results = sorted(p for p in recording_dir(out, audio.stem).iterdir() if p.is_file())
    for f in results:
        dbx.upload(f, f"/Done/{audio.stem}/{f.name}")
    dbx.move(entry["path_display"], f"/Processed/{name}")
    reviewed = any(f.name.endswith(".review.md") for f in results)
    return True, f"{len(results)} files in /Done/{audio.stem}/" + ("" if reviewed else " (AI review skipped, see log)")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--check", action="store_true", help="only test the Dropbox connection and list the Inbox")
    args = p.parse_args()

    dbx = Dropbox()
    files = dbx.list_files("/Inbox")
    inbox = [e for e in files if Path(e["name"]).suffix.lower() in AUDIO]
    skipped = [e["name"] for e in files if e not in inbox]
    print(f"Dropbox connected. Inbox: {len(inbox)} recording(s)" + (f", ignoring {skipped}" if skipped else ""))
    for e in inbox:
        print(f"  - {e['name']} ({e['size'] / 1e6:.0f} MB)")
    if args.check or not inbox:
        return

    summary = []
    for entry in inbox:
        with tempfile.TemporaryDirectory(prefix="c3-") as tmp:  # one file at a time keeps disk use small
            try:
                ok, msg = process_one(dbx, entry, Path(tmp))
            except Exception as e:  # keep going with the other recordings
                ok, msg = False, f"{type(e).__name__}: {e}"
            summary.append((entry["name"], ok, msg))

    print("\n=== Summary ===")
    for name, ok, msg in summary:
        print(f"{'DONE  ' if ok else 'FAILED'} {name}: {msg}")
    if not all(ok for _, ok, _ in summary):
        sys.exit(1)


if __name__ == "__main__":
    main()
