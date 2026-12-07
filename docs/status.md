# Where we are (updated 2026-12-06)

**Speech-to-text change (2026-12-05):** Groq is dropped (we can't pay for it). The second engine now runs through **OpenRouter**. A new benchmark found Whisper through OpenRouter less accurate than on Groq, and **NVIDIA Nemotron 3.5** more accurate than anything else we've tested. So the pipeline now uses **Deepgram + Nemotron**: same accuracy as before, about 40% fewer unsure spots, about 5¢ more per hour of audio. Numbers: [results.md](results.md).

**The whole flow works in the cloud (2026-12-05).** A one-time cloud task found a WAV uploaded to a test folder, shrank it, transcribed it and saved the results to `Done/Midtown/<name>/`, in about 4 minutes and $0.22. Nothing needs installing at the church: the cloud run reads recordings straight from the shared folder (read only). What's left is in **Next** below.

**AI review without the API key (built 2026-12-06, not live yet).** The cloud Claude session can now do the review itself, so it costs nothing beyond the Claude plan. On the 48-minute 2nd Service it checked 69 unsure spots: fixed 14, confirmed 33, left 22 for a person (about 4 minutes of listening). The scheduled task doesn't use it yet; see **Next**.

**Finished episode (built 2026-12-06, not live yet).** The run can now make the podcast episode itself: intro + only the message + outro, levelled, with Spotify captions, a title and a description. The cloud session finds where the message starts and ends; if it's unsure, the episode safely falls back to the whole service. How it works and test results: [episode-method.md](episode-method.md).

**Cost:** about $0.05 per service in cash right now (Nemotron), because Deepgram's $0.21 comes out of the $200 credit. That's about $0.26 per service once the credit runs out. The breakdown is on the team board.

Setup details are in [cloud-agent.md](cloud-agent.md). The team board is https://miro.com/app/board/uXjVEGJ7JSY=/.

## Done

- **Pipeline:** Deepgram plus a second engine, merged into one transcript plus captions (`process.py`). The second engine was Groq Whisper Turbo; from 2026-12-05 it's Nemotron 3.5 through OpenRouter.
- **Dropbox app** "PODCAST AUTOMATION TEST", with App folder access, connected to the **C3 Assembly** account (`creative@c3toronto.com`, C3 Toronto team).
  - **Where to find it:** on a team account the folder sits in that member's own folder: **C3 Assembly → Apps → PODCAST AUTOMATION TEST**. It isn't in the shared team folders.
  - **Token:** the connection token is in `.env` on the production PC and in the cloud environment.
- **Safety guard** in `cloud_run.py`, covered by 13 tests (`python -m unittest discover -s tests -v`):
  - never deletes
  - only touches the four app folders
  - never overwrites
  - `--dry-run` shows the plan without changing anything
- **GitHub** is connected to Claude; the latest code is on `main`.
- **Cloud environment "Podcast_Automation"** is set up (the scheduled tasks use it; "Default" is empty): setup script, allowed domains and keys.
- **Full-service test, run from the production PC against the real Dropbox:**
  - The 48-minute 2nd Service WAV (827 MB) was shrunk to a 23 MB mono MP3.
  - Transcribing and merging took about 100 seconds and cost about $0.24.
  - Results went to `Done/2026-18-26-2ndService/` and the recording moved to `Processed/`.
- **Cloud retest with Deepgram + Nemotron (2026-12-05):** two Midtown recordings (`260124_0181_34`, `2026.08.16_Ps Katie`) went to `Done/Midtown/<name>/` in about 5.4 minutes. 146 and 123 unsure spots. Trim cut nothing from the first and 79 s from the end of Ps Katie. AI review was off.
- **In-session AI review** (`review.py --export/--import`, `cloud_run.py --agent-review` then `--finish-review`):
  - `--agent-review` delivers the transcripts as usual and leaves the unsure spots as self-contained batch files (about 40 spots each).
  - The cloud Claude writes one JSON answer per batch.
  - `--finish-review` checks every answer first. If any is missing or broken it changes nothing and lists the problems. Otherwise it adds `review.md`, the `.reviewed` transcript and captions, and `.trimmed.reviewed.srt` to the same `Done/` folder.
  - 33 tests pass, including a full cloud flow against a fake Dropbox that confirms the shared folder is never touched.
- **Subtitles for Spotify (2026-12-06):** the `.trimmed.srt` files line up with the trimmed MP3s (checked in a preview video; VLC can't show subtitles on an MP3 alone). Spotify for Creators accepts an `.srt` upload per episode (web only, Details → Upload transcript, auto-generated transcripts off). Speaker labels ("[Speaker 0]") should be removed first.

## Decided

- **No server.** A Claude Code cloud scheduled task runs on the Team plan.
- **AI review runs inside the cloud session, not through the API (2026-12-06).** The API review isn't worth the cost; the session review is included in the Claude plan.
  - Without `ANTHROPIC_API_KEY` and without `--agent-review` the run skips the review and delivers transcripts and captions. The `.combined.*` files are then the best version.
  - Adding the key still turns the API review back on, with no code change.
- **Dropbox keeps write access**, limited to the app's own folder. That's needed to deliver results and to mark recordings as done.
- **OpenRouter replaces Groq (2026-12-05).** One prepaid account and key reach many speech-to-text models, so trying a new one is a single flag.
- **Second engine is Nemotron 3.5 (2026-12-05).** It replaces Whisper Turbo. See [results.md](results.md).
- **Deepgram stays for now** while the $200 credit lasts. When it runs out, consider Nemotron alone: it was more accurate on the TED test at about a fifth of the cost, but the merge's unsure-spot flags would need a new source first.

## Next (in order)

1. **Upload the intro and outro to Dropbox:** **C3 Assembly → Apps → PODCAST AUTOMATION TEST → Assets** (create the `Assets` folder). Any audio file with "intro" or "outro" in its name is used, for example `Assembly Podcast Intro.wav` and `Assembly Podcast Outro.wav`. The run only reads that folder.
2. **Turn on the session review in the test task.** Change the instructions of "C3 transcription (test, one-time)" to run `python cloud_run.py --agent-review ...`, answer **every** file it lists (the review batches and the message finder, `sermon.md`), then run `python cloud_run.py --finish-review`.
3. **Retest** with a fresh upload to the test folder's `Midtown/` (already-done recordings are skipped). Listen to the start and end of `<name>.episode.mp3` and read `<name>.episode.txt`.
4. **Point it at the real folder.**
   - Make a **view-only** link to the shared "2026" folder and put it in `SOURCE_LINK`. The current link is public and can edit.
   - Pick a start date (`--since`) and confirm the campuses (`--folders Midtown,Hamilton,Etobicoke`).
5. **Create the weekly cloud task.** The Team Owner must turn on scheduled tasks first. Proposed settings:
   - **Name:** C3 weekly transcription
   - **When:** Sundays at 3 pm Toronto time (`CRON_TZ=America/Toronto 0 15 * * 0`)
   - **Repo:** `marchji2415/c3-transcribe`
   - **Model:** Sonnet 5.5
   - **Instructions:** run `python cloud_run.py --agent-review`, read each file it lists and write the answer file it names, run `python cloud_run.py --finish-review` (fix any answer it reports and run it again), report what was done or failed, and don't change code or commit.
6. **Slack message (built 2026-12-07, not live yet).** The run posts what's ready, any ⚠, and failures to one Slack channel. Testing first in a separate test workspace, because the main workspace has hit the free plan's 10-app limit. To turn it on: create the webhook, add `SLACK_WEBHOOK_URL` and the allowed domain `hooks.slack.com` to the cloud environment, and run `python slack_message.py --test`. Steps: [cloud-agent.md](cloud-agent.md#6-slack-message-optional). Later: move it to the main workspace (free up an app slot there).
7. **Later: publish automatically.** Spotify for Creators is the host; as far as we know it has no public upload API, so publishing stays a one-minute manual upload until that's checked. Keep it manual for the first 3–4 weeks anyway, to confirm the cuts.
8. Small: don't upload a "trimmed" copy when trim cut nothing.

## The finished episode (built 2026-12-06)

The run now makes the podcast episode, not just text:

```
find the message (cloud session)  →  intro + message + outro  →  each levelled to -16 LUFS  →  captions shifted to match
```

- **Where the cut goes:** the session reads the transcript as a timeline (`sermon.md`) and answers with the first and last words of the message. **Start:** where the teaching begins, after worship, welcomes, greetings, announcements and the opening prayer. **End:** after the response or salvation prayer, before communion instructions, announcements and closing worship. The code finds those exact words in the transcript and cuts in the pause before or after them, so it can't cut mid-word.
- **Nobody has to watch it.** If there's no answer, the words can't be found, or the result doesn't look like a sermon (under 20 or over 70 minutes, or starting in the second half), the episode is the whole service with dead air trimmed, and `episode.txt` starts with ⚠ and says why. A badly formatted answer is reported to the session to fix before anything is uploaded.
- **Delivered to `Done/<campus>/<name>/`:** `<name>.episode.mp3` (160k stereo, title tag set), `<name>.episode.srt` (no speaker labels, ready for Spotify's "Upload transcript"), `<name>.episode.txt` (title, series, speaker, description, where it was cut and why).
- **Audio quality:** cut from the original recording, which the review job keeps until `--finish-review` and then deletes.
- **Without `--agent-review`** (API review or no review) the episode is still made, as the whole service.
- **Tested 2026-12-06 on four differently shaped recordings** (guest speaker, story-led message, men's event, recording cut off mid-message): every cut landed between the right words, and the cut-off one safely fell back to the whole recording. Details: [episode-method.md](episode-method.md).
- **Still to decide:** the same intro every week, or by series or speaker? A video version would be a separate, bigger job.

## Open questions

- **Recordings:** What kind of files land in each campus folder (board `.wav`, `.mp4`/`.mov` video, multitrack)?
- **Weekly time:** Is Sundays at 3 pm right, or should it run later, once every campus has uploaded?
- **File naming:** The sample is called `2026-18-26-2ndService`, and there's no month 18. Agree on a pattern, for example `2026-11-29 2nd Service`.
- **Glossary spellings:** names and places that need confirming (`glossary.txt`).
- **Account:** whose Claude account owns the scheduled task. Ideally a shared production account, so it doesn't stop if someone leaves.
