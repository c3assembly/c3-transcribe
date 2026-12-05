# Setting up the server

This puts the upload page online. Staff log in, drop a recording, and about 2 minutes later get the transcript, the captions and the short listening list. The server processes every upload automatically.

**Time:** about 30 minutes the first time. **Cost:** about $6–12/month for the server, plus about $0.55 per service for transcription and review.

## What you need

- **A VPS** running **Ubuntu 24.04** (22.04 also works) with at least 2 vCPU, 4 GB RAM and 80 GB disk. Any mainstream provider works: Hetzner, DigitalOcean, Linode, Vultr and so on. When you create it, add your SSH key or note the root password.
- **A web address** for it, such as `transcribe.yourchurch.org`. You need access to the church's DNS settings, wherever the domain is managed.
- **API keys:** Deepgram and OpenRouter (copy them from your `.env`), plus an **Anthropic API key** for the AI reviewer. Create that key at https://platform.claude.com/settings/keys. A server can't use the browser sign-in (`ant auth login`), so it needs a key.

## Step 1: point the web address at the server

In the domain's DNS settings, add a record:

| Type | Name | Value |
|---|---|---|
| A | `transcribe` | the server's IP address (shown in the VPS dashboard) |

It usually works within a few minutes, but can take up to an hour. HTTPS setup in step 3 needs this to be working first.

## Step 2: copy the code to the server

On this PC, open **Git Bash** and run:

```bash
cd "/path/to/Transcribing"   # the folder with README.md in it
tar czf ../c3-transcribe.tgz --exclude=./output --exclude=./benchmark --exclude=./uploads --exclude=./logs \
    --exclude='./jobs.db*' --exclude=./.env --exclude=__pycache__ --exclude=./.venv .
scp ../c3-transcribe.tgz root@SERVER_IP:/tmp/
```

This makes a small package (about 50 KB) with only the code and docs. Your `.env` keys, recordings and test data stay on this PC. Replace `SERVER_IP` with the server's address.

## Step 3: install

Log in to the server and run the setup script, using your web address:

```bash
ssh root@SERVER_IP
mkdir -p /opt/c3-transcribe
tar xzf /tmp/c3-transcribe.tgz -C /opt/c3-transcribe
bash /opt/c3-transcribe/deploy/setup.sh transcribe.yourchurch.org
```

The script:
- installs Python, ffmpeg and Caddy (which handles HTTPS automatically)
- creates a locked-down `c3` user to run the app
- installs the Python packages
- creates `.env` with a random secret and a **team password**, and prints the password once, so save it
- starts two background services that come back automatically after a crash or reboot: `c3-web` (the page) and `c3-worker` (the processing)
- turns on the firewall, allowing only SSH and the website

## Step 4: add the API keys

```bash
nano /opt/c3-transcribe/.env
```

Fill in `DEEPGRAM_API_KEY`, `OPENROUTER_API_KEY` and `ANTHROPIC_API_KEY`, then save with Ctrl+O, Enter and Ctrl+X. Then restart:

```bash
systemctl restart c3-web c3-worker
```

**Optional notifications** go in the same file:
- **Slack:** `SLACK_WEBHOOK_URL` (create an "incoming webhook" in Slack)
- **Email:** the `SMTP_...` settings plus `NOTIFY_EMAIL`

Either way you get a message with a link when a recording is ready or has failed.

## Step 5: try it

1. Open `https://transcribe.yourchurch.org` and log in with your name and the team password.
2. Drop in a short recording.
3. Watch it go through the stages: *queued*, then *transcribing*, *merging* and *AI review*, then *done*.
4. Open it and download the files. Start with `review.md`.

Share the address and team password with the people who should upload.

---

## Day to day

| Task | How |
|---|---|
| Watch what the worker is doing | `journalctl -u c3-worker -f` (Ctrl+C to stop watching) |
| Check both services are running | `systemctl status c3-web c3-worker` |
| A recording failed | Open it on the site to see the error, fix the cause (often a missing or expired key), then press **Try again** |
| Change the team password | Edit `APP_PASSWORD` in `.env`, then `systemctl restart c3-web` |
| Edit the word list | Edit `glossary.txt` on this PC and deploy an update, or edit `/opt/c3-transcribe/glossary.txt` on the server directly |
| Check disk space | `df -h /` (a WAV service is about 800 MB; uploads are kept in `/opt/c3-transcribe/uploads`) |
| Back up | Copy `/opt/c3-transcribe/output/` and `jobs.db` |

### Updating to a new version

Repeat **step 2** on this PC, then on the server:

```bash
tar xzf /tmp/c3-transcribe.tgz -C /opt/c3-transcribe
bash /opt/c3-transcribe/deploy/setup.sh transcribe.yourchurch.org
```

Re-running the script is safe. It keeps your `.env`, password, uploads and results, and only installs what changed. A recording that was processing during the update resumes on its own.

Copying a new version overwrites `glossary.txt` on the server with the one on this PC. If you edit the word list on the server, copy those changes back to this PC first.

## How it keeps every upload safe

- Each upload is saved to the job list **before** anything else happens. If the worker is stopped, jobs wait in the queue and run when it's back.
- If processing fails, for example from a network glitch or a service outage, it **retries automatically** after 1 minute and again after 5 minutes. After 3 failed attempts, the team gets a message.
- **Retries never pay twice:** finished steps are skipped.
- **Duplicates are caught:** uploading the same file twice points you to the first result.
- Files that aren't audio or video are rejected straight away.

## Troubleshooting

| Problem | Fix |
|---|---|
| The site doesn't load, or shows a certificate error | Check the DNS record from step 1 (`ping transcribe.yourchurch.org` should show the server's IP), then `systemctl restart caddy` and `journalctl -u caddy -n 50` |
| "502 Bad Gateway" | The web app isn't running: `journalctl -u c3-web -n 50`. Usually `APP_PASSWORD` or `SECRET_KEY` is missing from `.env` |
| A job says "AI review skipped" | `ANTHROPIC_API_KEY` is missing or wrong. The merged transcript is still there. Fix the key and restart the worker so new uploads get reviewed. To review that recording too, run on the server: `cd /opt/c3-transcribe && sudo -u c3 .venv/bin/python review.py uploads/<file name>` |
| Jobs fail with "No API key" | Fill in the keys in `.env` (step 4) and restart the worker |
| Large uploads stop partway | Usually Wi-Fi. Try a wired connection, or upload an MP3 or FLAC instead of a WAV (5–10× smaller) |

## Security notes

- **HTTPS everywhere:** Caddy gets and renews the certificate automatically.
- **One shared team password.** Change it if someone leaves the team. Per-person accounts can come later if needed.
- **`.env` is readable only by the server's admin and the app.**
- **Firewall:** only SSH (22), HTTP (80) and HTTPS (443) are open, and the app itself listens only inside the server.
- **Audio goes to Deepgram, Groq and Anthropic for processing.** Anthropic receives only transcript text, never the audio. Check that this fits your church's policy on recordings.

## Not built yet

These are listed in [backend-plan.md](backend-plan.md):
- the interactive review page (audio player that jumps to each spot)
- AI trimming of the start and end
- uploads that resume after a dropped connection
- automatic cleanup of old uploads
