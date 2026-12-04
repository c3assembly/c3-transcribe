# Backend plan: automatic processing on a VPS

Status: **phase 1 is built**. That covers the upload page, job queue, worker with retries, notifications and the server setup script; see [deploy.md](deploy.md) to install it. Phases 2–4 below are still plans.

## Why a VPS

A small virtual server at about $6–12/month suits this better than serverless hosting:
- **Large files:** service recordings are about 800 MB as WAV. Many serverless platforms limit uploads and run time.
- **Reuses our code as-is:** the existing Python scripts and ffmpeg run unchanged.
- **Light load:** the heavy work happens at Deepgram, Groq and Anthropic. The server only uploads, converts audio and waits.

Suggested size: 2 vCPU, 4 GB RAM, 80 GB+ disk, running Ubuntu LTS. Any mainstream provider (Hetzner, DigitalOcean, Linode, etc.) is fine.

## How it works

```
 Staff member                       VPS
 ────────────                       ───────────────────────────────────────────────
 Upload page  ──(HTTPS, resumable)──> web app ──> saves file to /data/uploads
 (browser)                              │        adds a row to the jobs table: "queued"
                                        ▼
                                     worker (always running, restarts itself)
                                        │  picks the oldest queued job
                                        │  runs: trim → process.py (transcribe → merge → review)
                                        │  updates status at each step
                                        ▼
 Email / Slack  <── "Ready: 6 spots to check" ── job "done" (or "failed" + reason)
 Review page    <── listening list with an audio player that jumps to each spot
```

### Parts

| Part | Suggested tool | Notes |
|---|---|---|
| HTTPS and domain | Caddy | Sets up and renews HTTPS certificates automatically |
| Upload page and job status | FastAPI (Python), the same language as our scripts | Staff-only login |
| Large uploads | tus resumable uploads (`tusd`) | An 800 MB upload can resume if the church Wi-Fi drops. Uploading FLAC or MP3 instead of WAV also cuts the size by 2–10× |
| Job list | SQLite table: `id, file, status, step, attempts, error, created, finished` | Enough at our volume. No Redis or other queue service needed |
| Worker | Python loop run as a `systemd` service | `systemd` restarts it if it crashes or the server reboots |
| Notifications | Email or a Slack webhook | Says when a job is done or failed, with a link |

## Making sure every upload gets processed

1. **Every upload is recorded before anything else.** The jobs table is the source of truth. If the worker is down, the job waits as "queued" and runs when it's back.
2. **Retries are safe.** `process.py` skips steps already finished, so a retry never pays twice for the same transcription.
3. **Jobs left halfway are restarted.** On startup, the worker puts any job stuck in "running" back in the queue.
4. **Automatic retries:** up to 3 attempts, waiting 1, 5 and then 15 minutes, for problems like a network error or a service outage. After that the job is marked "failed", the error is saved, and someone is notified.
5. **Bad files are rejected at upload.** `ffprobe` checks that it's real audio or video and reads its length.
6. **Duplicate uploads are caught.** Each file's fingerprint (SHA-256) is stored, so uploading the same file twice reuses the first result.
7. **Health check:** a daily message if anything has been queued for more than an hour, or if disk space is low.

## Trimming the start and end

**Goal:** cut the recording down to the part we want, such as the sermon, removing pre-service music, countdowns and walk-out music.

The transcript is what makes this work, so trimming happens **after** transcription:

1. **Transcribe the whole recording.** This costs about 3 cents more than transcribing only the trimmed part.
2. **Ask Claude where the part starts and ends.** It reads the transcript as timestamped lines, about 12k tokens for a service, or roughly $0.05–0.10. The instruction can change per recording type:
   - "the sermon, from when the speaker starts preaching to the final amen"
   - "the whole service, from the welcome to the dismissal"
   - "the podcast conversation, without pre-roll chatter or sound checks"

   Claude returns the start and end times, the first and last sentence of the part, and how sure it is.
3. **Adjust the cut points.** Each cut moves to the nearest quiet moment (found with ffmpeg `silencedetect`), with a little padding, so no word is cut in half.
4. **Cut without re-transcribing.** ffmpeg cuts the audio, and the existing transcript is cut and its timestamps shifted to match. The AI review then covers only the kept part, which also lowers its cost.
5. **Confirm on the web page.** The review page shows the suggested start and end with audio previews. Someone presses "Looks right" or nudges the times. Low-confidence answers always wait for that confirmation.

### Why not simpler rules

| Approach | Problem |
|---|---|
| Cut at the first and last speech | Worship songs are transcribed as words too, so a rule can't tell singing from preaching |
| Detect music with an audio classifier (e.g. inaSpeechSegmenter) | Free and runs on the server, but it only knows "music vs. speech", not "the sermon". Could be added later to help Claude |
| Fixed times ("sermon starts at 35:00") | Breaks whenever the service runs differently |

## Build order

| Phase | What | Rough effort |
|---|---|---|
| 1 | VPS setup, worker and jobs table, simple upload page, email when done | 1–2 days |
| 2 | Review page: the listening list with an audio player that jumps to each spot; buttons to accept a version or type a fix; downloads the final `.srt` | 2–3 days |
| 3 | AI trimming (`trim.py`) and the confirm-the-cut screen | 1–2 days |
| 4 | Resumable uploads, duplicate detection, daily health check, auto-delete source audio after N days | 1 day |

## Open questions

1. **Who uploads?** Only the production team, or other staff and volunteers too? This decides how logins work.
2. **Where do recordings come from?** If they already go into a shared folder (Dropbox, Google Drive or a NAS), the server could pick them up from there automatically, with no upload page at all.
3. **What should "trimmed" mean** for services and for podcasts: sermon only, whole service, or something else?
4. **Where do finished files go?** Download from the page, or automatically into a shared folder or the video editing workflow?
5. **Do you have a domain** we can use, such as a `transcribe.` subdomain of the church site?
