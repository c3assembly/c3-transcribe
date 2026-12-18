# Running it with a Claude cloud agent (no server)

A Claude Code **scheduled task** runs in Anthropic's cloud on our Claude Team plan. A few times a day it looks for new recordings in the church's shared Dropbox folder, runs the pipeline (`process.py`: transcribe, merge, and the AI review if it's on) and puts the results in the app's own Dropbox folder. There's no server to rent or look after, and nobody has to copy files anywhere.

```
Campuses upload as usual                    Claude cloud agent (scheduled, or Run now)
────────────────────────                    ─────────────────────────────────────────
Shared folder "2026"                        python cloud_run.py
  Midtown / Hamilton / Etobicoke   ──read─►   finds recordings it hasn't done yet
  (read only: never changed)                  downloads a copy, shrinks it to mono audio
                                              transcribes and merges (process.py)
App folder (ours)                  ◄─write─   results to /Done/<campus>/<name>/
  /Assets (intro, outro)           ──read─►   the session reviews unsure spots and finds the message
                                              episode: intro + message + outro (episode.py)
                                              a small note in /Processed so it's done once
```

**Read only, twice over:** the Dropbox app has "App folder" access, so Dropbox itself won't let it change anything outside its own folder. On top of that, the safety guard only allows listing and downloading through the shared link.

**Why it's shrunk in the cloud:** each campus WAV is 0.2–1.8 GB. Speech recognition only needs plain mono audio (about 30 MB per hour) with the same accuracy, so the agent shrinks each copy before transcribing and deletes the big file straight away. Billing is by length, not size.

**One at a time, at most 4 per run:** `--max 4` (the default) covers one service from each of the four campuses. Anything left waits for the next run.

Recordings and transcripts stay in Dropbox. They never go into the GitHub repo.

## Settings for the run

| Setting | Where | Example |
|---|---|---|
| Shared folder link | `SOURCE_LINK` environment variable (never in GitHub) | a **view-only** link to the "2026" folder |
| Only recordings uploaded from | `--since` in the task's instructions | `--since 2026-12-06` (so it doesn't redo all of 2026) |
| Campus folders | `--folders` | `--folders Midtown,Hamilton,Etobicoke` (sub-folders like `Etobicoke/OCT` are skipped) |
| Most per run | `--max` | `--max 4` (the default) |

`python cloud_run.py --check` lists what's new without doing anything, and `--dry-run` also shows where results would go.

## Dropbox folders

Results go inside the app's own folder, `Dropbox/Apps/PODCAST AUTOMATION TEST/`. The agent can't see anything else in the church Dropbox. On a team (business) account this folder is in the member's own folder, **C3 Assembly → Apps → PODCAST AUTOMATION TEST**, not in the shared team folders.

| Folder | What's in it |
|---|---|
| `Inbox/` | Optional: drop a recording here by hand and the next run picks it up |
| `Assets/` | **You put the intro and outro here** (any audio file with "intro" or "outro" in its name). Read only: the run never changes it |
| `Done/<campus>/<name>/` | Only what the team uses: the episode, `<name>.episode.mp3`, `.episode.srt` (for Spotify) and `.episode.txt` (title, description, where it was cut), plus `<name>.transcript.txt`, the whole service (the AI-reviewed version when the review is on) |
| `Done/<campus>/<name>/extras/` | Everything else, kept for troubleshooting: each model's transcript and captions, the trimmed audio, `<name>.review.md`. Safe to ignore |
| `Processed/` | One small `<campus> - <file> [id].json` note per shared-folder recording that's done, so it isn't done twice. Hand-dropped Inbox recordings move here too |
| `Failed/` | The same for recordings that failed, with a `.log` saying why. To try again, delete the `.json` note from `Failed/` (Inbox files: move back to `Inbox/`) |

If a results folder with the same name already exists (for example two weeks both called `Sunday Service`), the new results go in `Done/Sunday Service (2)/`. Nothing is overwritten.

### Naming the recordings

Name each upload **`YYYY-MM-DD Service`**: the date of the service, then which service. For example:

```
2026-12-14 1st Service.wav
2026-12-14 2nd Service.wav
2026-12-24 Christmas Eve.wav
```

- **Date first, year-month-day.** The names then sort by date everywhere: Dropbox, `Done/`, Slack. Use the date of the service, not of the upload.
- **No campus in the name.** The campus folder it's uploaded to already says that (`Done/Midtown/2026-12-14 1st Service/`).
- **No speaker or sermon title.** Claude finds those in the recording and puts them in `.episode.txt`.
- **Don't use** `/ \ : * ? " < > |`. Spaces and hyphens are fine.
- **One file per service**, straight in the campus folder (not a sub-folder). Recorded in parts? Upload the part with the message.

The code doesn't read the name; it only uses it for the results folder and file names. Other names (like the desk's `260201_0185_34`) still work, they're just harder for people to find.

### Safety guard

The code only allows these actions, and it checks every request to Dropbox, so a bug or a confused agent can't get around them:

- **Never deletes anything.** Deleting isn't one of the allowed actions.
- **The shared folder is read only:** the only actions that can name it are "list" and "download a copy".
- **In its own folder, only touches `Inbox/`, `Done/`, `Processed/`, `Failed/` and `Assets/`.** `Assets/` is read only: nothing is created, added or moved there.
- **Only adds results to `Done/` and `Failed/`** (plus the small `.json` notes in `Processed/`).
- **Only moves a recording from `Inbox/` to `Processed/` or `Failed/`.**
- **Never overwrites a file.** If the name is taken, the new file gets a number.

To see what a run *would* do without changing anything: `python cloud_run.py --dry-run`. The tests for the guard: `python -m unittest discover -s tests -v`.

## One-time setup

### 1. Create the Dropbox app (5 minutes)

1. Sign in to the church Dropbox account, then go to https://www.dropbox.com/developers/apps and click **Create app**.
2. Choose **Scoped access**, then **App folder** (the agent only gets its own folder), and name it `PODCAST AUTOMATION TEST`.
3. On the **Permissions** tab, tick `files.metadata.read`, `files.content.read`, `files.content.write`, `sharing.read` (to read the shared folder) and `sharing.write` (for the Slack message's link to each Done folder), then click **Submit**. A permission added later only takes effect after connecting again (`python dropbox_setup.py`) and replacing `DROPBOX_REFRESH_TOKEN` in the cloud environment.
4. On the **Settings** tab, copy the **App key** and **App secret** into `.env` on this PC as `DROPBOX_APP_KEY=` and `DROPBOX_APP_SECRET=`.
5. Connect it:
   ```
   python dropbox_setup.py            (opens a link: click Allow, copy the code)
   python dropbox_setup.py THE_CODE   (saves the token in .env; it isn't shown)
   python cloud_run.py --check        (should say "Dropbox connected")
   ```

### 2. Connect GitHub to Claude

The agent copies the code from the repo `c3assembly/c3-transcribe` (public, in the C3 Assembly GitHub organization). In Claude Code, run `/web-setup`, or go to https://claude.ai/connect-github and allow access to that repo. The GitHub account used must be a member of `c3assembly`, and the C3 Assembly organization must be allowed in the connection.

### 3. Set up the cloud environment

At https://claude.ai/code, open the environment settings (the environment is called "Podcast_Automation". The "Default" environment is empty; don't use it):

- **Setup script:**
  ```bash
  apt-get update && apt-get install -y ffmpeg
  pip install "requests>=2.31" "jiwer>=4.0" "whisper-normalizer>=1.0" "anthropic>=2.17"
  ```
  The setup script runs before the repo is in place, so it can't use `requirements.txt`. List the packages instead.
- **Network access:** Limited (with package managers allowed), plus these allowed domains:
  ```
  api.deepgram.com
  openrouter.ai
  api.dropboxapi.com
  content.dropboxapi.com
  hooks.slack.com
  ```
  `api.anthropic.com` is already allowed. `hooks.slack.com` is only needed for the Slack message.
- **Keys:**
  - Put `DEEPGRAM_API_KEY`, `OPENROUTER_API_KEY`, `DROPBOX_APP_KEY`, `DROPBOX_APP_SECRET` `DROPBOX_REFRESH_TOKEN` and `SOURCE_LINK` (the view-only shared-folder link) in as **environment variables**. `ANTHROPIC_API_KEY` is optional: add it only to turn on the AI review. `SLACK_WEBHOOK_URL` is optional: add it to get the Slack message (step 6).
  - Make separate keys just for this agent, with a spending limit where the service offers one. Anything in an environment variable can be read inside the agent's workspace, so a separate key can be switched off without affecting anything else.
  - *Later:* Deepgram and OpenRouter could move to "network secrets", which the agent never sees. That needs a small code change and a test first.

### 4. Create the scheduled task

Claude can create it from Claude Code. The plan is:
- **Name:** C3 weekly transcription
- **Schedule:** weekly, for example Sunday 3 pm Toronto time. There's also a **Run now** button and a link the church PC can call to start it right away.
- **Repo:** `c3assembly/c3-transcribe`
- **Instructions:**
  0. Run each `python cloud_run.py` command in the background and wait for it to finish. A command in the foreground stops after at most 10 minutes, and with 4 recordings a command can take longer: in the Dec 7 test `--finish-review` took about 2¾ minutes for one recording. If a command was stopped anyway, run it again: finished recordings aren't redone.
  1. Run `python cloud_run.py --agent-review --since <start date> --folders Midtown,Hamilton,Etobicoke --max 4`.
  2. It lists files to read (review batches and `sermon.md`, the message finder). Read each one and write ONLY the JSON answer to the file it names.
  3. Run `python cloud_run.py --finish-review`. If it lists problems with an answer, fix that answer and run it again.
  4. Report what was done or what failed. Don't change code or commit.

### 5. Test

1. Put the 1-minute test clip in `Inbox/`.
2. Press **Run now**.
3. Check `Done/`.

Then try a full service.

### 6. Slack message (optional)

After each run, the code (`slack_message.py`) posts a short message to one Slack channel, so nobody has to check Dropbox:

```
C3 podcast, Sun 14 Dec 2026
✅ Midtown: Nov 29 2nd service: “Walking in Faith” (41:20) is ready. In Done/Midtown/Nov 29 2nd service/
⚠️ Hamilton: Sunday: “Sunday Service” (1:32:10) is the whole service, not just the message: <why>. Listen before publishing.
❌ Etobicoke: ETO 1st: failed (<reason>). Details are in the run log on claude.ai and in Dropbox /Failed.
```

- **When:** with `--agent-review`, the first step only posts failures. `--finish-review` posts one line per finished episode, or 🔧 if Claude's answers need fixing; a ✅ follows once it has fixed them. A run that stops with an error posts that too. Nothing is posted when there was nothing new, or for `--check` and `--dry-run`.
- **Each ✅/⚠️ line links to its Done folder**: a view-only link that only people signed in to the church's Dropbox team can open. The safety guard allows links for `/Done` folders only. Without the `sharing.write` permission there's no link and the line just names the folder.
- **It can't break a run.** Without `SLACK_WEBHOOK_URL` nothing is sent. If Slack can't be reached, the log says so and the run carries on.
- **Set up:**
  1. At https://api.slack.com/apps: **Create New App**, then **From scratch** (or "starter app"; not "AI agent"). Pick the workspace.
  2. **Incoming Webhooks**: turn it **On**, **Add New Webhook**, pick the channel, **Allow**, copy the address (`https://hooks.slack.com/services/...`).
  3. Put it in the cloud environment as `SLACK_WEBHOOK_URL` and add `hooks.slack.com` to the allowed domains (step 3 above). To try it from a PC, put it in `.env` and run `python slack_message.py --test`.
- **The address is like a password:** anyone who has it can post to the channel. Keep it out of GitHub and chat. If it leaks, delete the webhook in Slack and make a new one.
- **Free Slack plans allow 10 apps.** If the workspace is full, remove an unused app first.

## Things to know

- **It's a preview feature.** Limits such as the maximum run time aren't published. The Dec 7 test (a 29-minute recording, start to finish) took about 7 minutes, well inside what a run allows.
- **Run times are in the log.** Every step prints a `[time] <step>: <seconds> s` line (download, shrink, transcribe, merge, trim, episode, upload), so a slow run shows where the time went.
- **It belongs to one person's Claude account.** If that person leaves, it stops. Set it up from a shared production account if possible.
- **It can occasionally pause** to ask permission for an unusual action. The run's page on claude.ai shows this.
- **AI review and message finder run in the session** (`--agent-review`), so no `ANTHROPIC_API_KEY` is needed. Without `--agent-review` and without the key, the run skips the review, and the episode is the whole service (dead air trimmed).
- **Cost:** each run uses a little of the Team plan, plus about $0.26 per service in transcription costs (Deepgram's $0.21 comes from the free credit). The session review, the message finder and the episode cost nothing extra.
- **Retries:** if a run is interrupted before it finishes, the recording stays in `Inbox/` and is picked up next time. That re-transcribes it, which costs about $0.25 more.
