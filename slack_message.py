"""Post a short Slack message when a cloud run finishes, so nobody has to check Dropbox.

Usage:
    python slack_message.py --test      send a test message (checks SLACK_WEBHOOK_URL works)

Needs SLACK_WEBHOOK_URL: a Slack "Incoming Webhook" for one channel (environment variable or .env).
  - Without it, nothing is sent and the run carries on as usual.
  - A message that can't be sent never fails the run; the log says so.
  - The webhook address works like a password for the channel, so it's never printed or logged,
    and it's only ever sent to hooks.slack.com.

What cloud_run.py posts:
  - a normal run: one line per recording (ready, ⚠ whole service used, or failed)
  - --agent-review: only failures; the finished episodes are announced by --finish-review
  - --finish-review: one line per episode, or that Claude's answers need fixing
  - a run that stops with an error: what the error was
  - nothing when there was nothing to do, and nothing for --check or --dry-run

(backend/notify.py is the old upload server's version; the cloud run doesn't use it.)
"""

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

import requests

from common import load_key

WEBHOOK_PREFIX = "https://hooks.slack.com/"
TIMEOUT = 20
AUDIO_EXT = re.compile(r"\.(wav|mp3|m4a|aac|flac|ogg|opus|webm|mp4|mov|mkv)$", re.IGNORECASE)


def webhook() -> str | None:
    try:
        return load_key("SLACK_WEBHOOK_URL")
    except SystemExit:
        return None


def send(text: str) -> bool:
    """Post text to the channel. True if Slack accepted it. Never raises."""
    url = webhook()
    if not url:
        print("Slack: no SLACK_WEBHOOK_URL set, no message sent.", flush=True)
        return False
    if not url.startswith(WEBHOOK_PREFIX):
        print(f"Slack: SLACK_WEBHOOK_URL doesn't start with {WEBHOOK_PREFIX}, no message sent.", flush=True)
        return False
    try:
        r = requests.post(url, json={"text": text}, timeout=TIMEOUT)
    except Exception as e:   # the error text can contain the address, so only its type is shown
        print(f"Slack: message not sent ({type(e).__name__}).", flush=True)
        return False
    if r.status_code != 200:
        print(f"Slack: message not sent (HTTP {r.status_code}: {r.text[:100]}).", flush=True)
        return False
    print("Slack: message sent.", flush=True)
    return True


# --- What the message says -----------------------------------------------------------------------

def episode_brief(folder: Path, stem: str, done_folder: str) -> dict:
    """Title, length and any ⚠ from <stem>.episode.txt. Empty title if no episode was made."""
    brief = {"title": "", "length": "", "warning": "", "folder": done_folder}
    f = folder / f"{stem}.episode.txt"
    if not f.exists():
        return brief
    lines = f.read_text(encoding="utf-8").splitlines()
    for text in lines:
        if text.startswith("Title: ") and not brief["title"]:
            brief["title"] = text[len("Title: "):].strip()
        m = re.match(r"Episode: (\S+) long", text)
        if m:
            brief["length"] = m.group(1)
    if lines and lines[0].startswith("⚠"):
        brief["warning"] = lines[0].lstrip("⚠ ").strip()
    return brief


def name(label: str) -> str:
    """'/Midtown/Nov 29 2nd service.wav' or '/Done/Midtown/Nov 29 2nd service' -> 'Midtown: Nov 29 2nd service'."""
    label = AUDIO_EXT.sub("", label.strip("/"))
    if label.lower().startswith("done/"):
        label = label[len("done/"):]
    return label.replace("/", ": ", 1)


def line(label: str, ok: bool, msg: str, brief: dict | None = None, fixing: bool = False) -> str:
    who = f"*{name(label)}*"
    if fixing:
        return (f"🔧 {who}: Claude's review answers need fixing, so nothing is uploaded yet. "
                "It should fix them and try again. If no ✅ follows, open the run on claude.ai.")
    if not ok:
        reason = msg.strip().splitlines()[0][:300] if msg.strip() else "unknown error"
        return f"❌ {who}: failed ({reason}). Details are in the run log on claude.ai and in Dropbox /Failed."
    where = ""
    if brief and brief.get("folder"):
        folder = f"{brief['folder'].lstrip('/')}/"
        where = f" In <{brief['link']}|{folder}>" if brief.get("link") else f" In {folder}"
    if not brief or not brief.get("title"):
        return f"⚠️ {who}: transcript and captions are ready, but no episode was made (see the run log).{where}"
    episode = f"“{brief['title']}”" + (f" ({brief['length']})" if brief.get("length") else "")
    if brief.get("warning"):
        return (f"⚠️ {who}: {episode} is the whole service, not just the message: {brief['warning']} "
                f"Listen before publishing.{where}")
    return f"✅ {who}: {episode} is ready.{where}"


def report(lines: list[str], footer: str = "") -> str:
    head = f"*C3 podcast*, {datetime.now().strftime('%a %d %b %Y')}"
    return "\n".join([head, *lines] + ([footer] if footer else []))


def crashed(error: BaseException) -> str:
    detail = (f"{type(error).__name__}: {error}".splitlines() or [""])[0][:300]
    return report([f"❌ The run stopped with an error: {detail}",
                   "Nothing after that point was done. Open the run on claude.ai for the full log."])


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--test", action="store_true", help="send a test message")
    args = p.parse_args()
    if not args.test:
        p.print_help()
        return
    ok = send(report(["👋 Test message: the podcast pipeline can post here."]))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
