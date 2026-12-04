"""One-time Dropbox connection. Saves DROPBOX_REFRESH_TOKEN into .env (the token is never printed).

Before this: create the app at https://www.dropbox.com/developers/apps (see docs/cloud-agent.md)
and put DROPBOX_APP_KEY and DROPBOX_APP_SECRET in .env.

    python dropbox_setup.py          prints a link: open it, click Allow, copy the code
    python dropbox_setup.py CODE     swaps the code for a long-lived token and saves it in .env
"""

import sys
from urllib.parse import urlencode

import requests

from common import SCRIPT_DIR, load_key

ENV = SCRIPT_DIR / ".env"


def save_setting(name: str, value: str) -> None:
    lines = ENV.read_text(encoding="utf-8").splitlines() if ENV.exists() else []
    lines = [ln for ln in lines if not ln.strip().startswith(name + "=")] + [f"{name}={value}"]
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    app_key, app_secret = load_key("DROPBOX_APP_KEY"), load_key("DROPBOX_APP_SECRET")
    if len(sys.argv) < 2:
        url = "https://www.dropbox.com/oauth2/authorize?" + urlencode(
            {"client_id": app_key, "response_type": "code", "token_access_type": "offline"})
        print(f"1. Open this link, sign in to the church Dropbox and click Allow:\n\n   {url}\n")
        print("2. Copy the code it shows, then run:  python dropbox_setup.py THE_CODE")
        return

    r = requests.post("https://api.dropboxapi.com/oauth2/token", timeout=30, data={
        "code": sys.argv[1].strip(), "grant_type": "authorization_code",
        "client_id": app_key, "client_secret": app_secret})
    if r.status_code != 200:
        sys.exit(f"Dropbox refused the code ({r.status_code}): {r.text[:200]}\n"
                 "Codes expire after a few minutes and work once. Run without a code to get a new link.")
    save_setting("DROPBOX_REFRESH_TOKEN", r.json()["refresh_token"])
    print(f"Connected. Token saved in {ENV} (not shown). Test it with:  python cloud_run.py --check")


if __name__ == "__main__":
    main()
