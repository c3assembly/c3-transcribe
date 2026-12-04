# Running it with a Claude cloud agent (no server)

A Claude Code **scheduled task** runs in Anthropic's cloud on our Claude Team plan. Each week it picks up new recordings from Dropbox, runs the whole pipeline (`process.py`: transcribe, merge, AI review) and puts the results back in Dropbox. There's no server to rent or look after.

```
Church PC                                   Claude cloud agent (weekly, or on demand)
─────────                                   ─────────────────────────────────────────
Shrink the recording to small audio   →     python cloud_run.py
Save it in Dropbox:                         downloads each file in /Inbox
Apps/PODCAST AUTOMATION TEST/Inbox/          runs process.py
                                              uploads results to /Done/<name>/
Results appear in .../Done/                    moves the recording to /Processed (or /Failed)
```

**Why the recording is shrunk first:** a 10–15 GB service video is too big to move to the cloud every week, and the cloud agent has limited disk space. Speech recognition only needs plain mono audio, which is about 10–50 MB per hour, with the same accuracy. Billing is by length, not size, so this costs nothing extra.

Recordings and transcripts stay in Dropbox. They never go into the GitHub repo.

## Dropbox folders

All inside the app's own folder, `Dropbox/Apps/PODCAST AUTOMATION TEST/`. The agent can't see anything else in the church Dropbox. On a team (business) account this folder is in the member's own folder, **C3 Assembly → Apps → PODCAST AUTOMATION TEST**, not in the shared team folders.

| Folder | What's in it |
|---|---|
| `Inbox/` | Recordings waiting to be processed |
| `Done/<name>/` | Results. Start with `<name>.review.md` (the listening list); captions are the `.srt` files |
| `Processed/` | Recordings that are finished |
| `Failed/` | Recordings that failed, with a `.log` file saying why. Fix the cause and move the recording back to `Inbox/` to try again |

If a results folder with the same name already exists (for example two weeks both called `Sunday Service`), the new results go in `Done/Sunday Service (2)/`. Nothing is overwritten.

### Safety guard

The code only allows these actions, and it checks every request to Dropbox, so a bug or a confused agent can't get around them:

- **Never deletes anything.** Deleting isn't one of the allowed actions.
- **Only touches `Inbox/`, `Done/`, `Processed/` and `Failed/`.**
- **Only reads recordings from `Inbox/`, and only adds results to `Done/` and `Failed/`.**
- **Only moves a recording from `Inbox/` to `Processed/` or `Failed/`.**
- **Never overwrites a file.** If the name is taken, the new file gets a number.

To see what a run *would* do without changing anything: `python cloud_run.py --dry-run`. The tests for the guard: `python -m unittest discover -s tests -v`.

## One-time setup

### 1. Create the Dropbox app (5 minutes)

1. Sign in to the church Dropbox account, then go to https://www.dropbox.com/developers/apps and click **Create app**.
2. Choose **Scoped access**, then **App folder** (the agent only gets its own folder), and name it `PODCAST AUTOMATION TEST`.
3. On the **Permissions** tab, tick `files.metadata.read`, `files.content.read` and `files.content.write`, then click **Submit**.
4. On the **Settings** tab, copy the **App key** and **App secret** into `.env` on this PC as `DROPBOX_APP_KEY=` and `DROPBOX_APP_SECRET=`.
5. Connect it:
   ```
   python dropbox_setup.py            (opens a link: click Allow, copy the code)
   python dropbox_setup.py THE_CODE   (saves the token in .env; it isn't shown)
   python cloud_run.py --check        (should say "Dropbox connected")
   ```

### 2. Connect GitHub to Claude

The agent copies the code from the private repo `marchji2415/c3-transcribe`. In Claude Code, run `/web-setup`, or go to https://claude.ai/connect-github and allow access to that repo.

### 3. Set up the cloud environment

At https://claude.ai/code, open the environment settings (the environment is called "Default"):

- **Setup script:**
  ```bash
  apt-get update && apt-get install -y ffmpeg
  pip install -r requirements.txt
  ```
- **Network access:** Limited (with package managers allowed), plus these allowed domains:
  ```
  api.deepgram.com
  api.groq.com
  api.dropboxapi.com
  content.dropboxapi.com
  ```
  `api.anthropic.com` is already allowed.
- **Keys:**
  - Put `DEEPGRAM_API_KEY`, `GROQ_API_KEY`, `DROPBOX_APP_KEY`, `DROPBOX_APP_SECRET` and `DROPBOX_REFRESH_TOKEN` in as **environment variables**. `ANTHROPIC_API_KEY` is optional: add it only to turn on the AI review.
  - Make separate keys just for this agent, with a spending limit where the service offers one. Anything in an environment variable can be read inside the agent's workspace, so a separate key can be switched off without affecting anything else.
  - *Later:* Deepgram and Groq could move to "network secrets", which the agent never sees. That needs a small code change and a test first.

### 4. Create the scheduled task

Claude can create it from Claude Code. The plan is:
- **Name:** C3 weekly transcription
- **Schedule:** weekly, for example Sunday 3 pm Toronto time. There's also a **Run now** button and a link the church PC can call to start it right away.
- **Repo:** `marchji2415/c3-transcribe`
- **Instructions:** run `python cloud_run.py`, then report what was done or what failed. Don't change code or commit.

### 5. Test

1. Put the 1-minute test clip in `Inbox/`.
2. Press **Run now**.
3. Check `Done/`.

Then try a full service.

## Things to know

- **It's a preview feature.** Limits such as the maximum run time aren't published, so the first full-service test is what tells us it fits.
- **It belongs to one person's Claude account.** If that person leaves, it stops. Set it up from a shared production account if possible.
- **It can occasionally pause** to ask permission for an unusual action. The run's page on claude.ai shows this.
- **AI review is off for now.** Without `ANTHROPIC_API_KEY` the agent skips it and delivers the transcripts and captions (`.combined.*` is the best version). Add the key later to turn it on.
- **Cost:** each run uses a little of the Team plan, plus about $0.25 per service in transcription costs (about $0.30 more with the AI review). Deepgram's share comes from the free credit.
- **Retries:** if a run is interrupted before it finishes, the recording stays in `Inbox/` and is picked up next time. That re-transcribes it, which costs about $0.25 more.
