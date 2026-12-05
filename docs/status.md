# Where we are (paused 2026-12-05)

**Speech-to-text change (2026-12-05):** Groq is dropped (we can't pay for it). The second engine now runs through **OpenRouter**. A new benchmark found Whisper through OpenRouter less accurate than on Groq, and **NVIDIA Nemotron 3.5** more accurate than anything else we've tested. So the pipeline is switching to **Deepgram + Nemotron**: same accuracy as before, about 40% fewer unsure spots, about 5¢ more per hour of audio. Numbers: [results.md](results.md).
- **Before the next cloud run:** add `OPENROUTER_API_KEY` to the cloud environment's variables and `openrouter.ai` to its allowed domains (`api.groq.com` can go).

**Earlier (2026-12-05):** the whole flow works in the cloud. A one-time cloud task found a WAV uploaded to a test folder, shrank it, transcribed it and saved the results to `Done/Midtown/<name>/`, in about 4 minutes and $0.22. That recording was a poor one to judge quality from, so we test again with a better file. Still to do:
- **Retest** with a good recording: upload it to the test folder's `Midtown/`, then press Run now on the one-time task "C3 transcription (test, one-time)".
- **Trim** cut nothing on both services tried, because the sound runs from start to end. Decide what should be cut, and don't upload a "trimmed" copy when nothing was cut.
- **No weekly schedule yet.** It still needs discussing and testing.
- For the real folder: a **view-only** link (the current one is public and can edit), then `--since` and `--folders Midtown,Hamilton,Etobicoke`.


The weekly transcription runs through Dropbox and has been tested on a full service. What's left is the weekly cloud task and the script that gets recordings into Dropbox. Setup details are in [cloud-agent.md](cloud-agent.md). The team board is https://miro.com/app/board/uXjVEGJ7JSY=/.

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
- **Cloud environment "Default"** is set up: setup script, allowed domains and keys.
- **Full-service test, run from the production PC against the real Dropbox:**
  - The 48-minute 2nd Service WAV (827 MB) was shrunk to a 23 MB mono MP3.
  - Transcribing and merging took about 100 seconds and cost about $0.24.
  - Results went to `Done/2026-18-26-2ndService/` and the recording moved to `Processed/`.

## Decided

- **No server.** A Claude Code cloud scheduled task runs on the Team plan.
- **AI review is paused**, because it isn't worth the cost for now.
  - Without `ANTHROPIC_API_KEY` the run skips it on purpose and delivers transcripts and captions. The `.combined.*` files are the best version.
  - Adding the key turns the review back on, with no code change.
- **Dropbox keeps write access**, limited to the app's own folder. That's needed to deliver results and to mark recordings as done.
- **OpenRouter replaces Groq (2026-12-05).** One prepaid account and key reach many speech-to-text models, so trying a new one is a single flag.
- **Second engine is Nemotron 3.5 (2026-12-05).** It replaces Whisper Turbo. See [results.md](results.md).
- **Deepgram stays for now** while the $200 credit lasts. When it runs out, consider Nemotron alone: it was more accurate on the TED test at about a fifth of the cost, but the merge's unsure-spot flags would need a new source first.

## Next (in order)

1. **Check the quality without the review.** Skim `Done/2026-18-26-2ndService/...combined.nova-3+v3-turbo.txt`. The run flagged 79 unsure spots, where the engines disagreed.
2. **Create the weekly cloud task.** The Team Owner must turn on scheduled tasks first. Proposed settings:
   - **Name:** C3 weekly transcription
   - **When:** Sundays at 3 pm Toronto time (`CRON_TZ=America/Toronto 0 15 * * 0`)
   - **Repo:** `marchji2415/c3-transcribe`
   - **Model:** Sonnet 5.5
   - **Instructions:** run `python cloud_run.py`, report what was done or failed, and don't change code or commit.
3. **Test it in the cloud.** Move the MP3 from `Processed/` back to `Inbox/` and press **Run now**. Results go to `Done/2026-18-26-2ndService (2)/`.
4. ~~Shrink script on the church PC~~ **Replaced (2026-12-05) by direct read:** the cloud run reads new recordings straight from the shared "2026" folder through its link (read only: list and download a copy), shrinks them in the cloud and writes results to its own folder. Nothing to install at the church. Needs `sharing.read` on the Dropbox app (done) and a `SOURCE_LINK` environment variable, ideally a **view-only** link (the current link is public and can edit).

## Idea: finished episode with a standard intro (not built)

Today the run delivers **text only** (transcripts and captions). Someone still cuts the episode, adds the intro and publishes it by hand. The same cloud run could also make the finished audio:

```
trim start/end  →  intro + service + outro joined  →  loudness levelled  →  captions shifted to match
```

- **How:** ffmpeg, which is already in the cloud setup. It's free and takes seconds.
- **Captions:** shifted by the intro's length, so they line up with the final file.
- **Intro and outro files:** kept in a new Dropbox `Assets/` folder, not in GitHub. The safety guard would allow reading from it but never changing it.
- **Audio quality:** this needs the church PC to send **podcast-quality** audio. Today's speech-only file (mono, 64k) is fine for transcribing, not for publishing.
- **Publishing stays manual** at first. The finished episode lands in `Done/`, the team listens and approves, then uploads it. Uploading straight to the podcast host could come later.
- **Still to decide:**
  - Is it the same intro every week, or does it change by series or speaker?
  - Is the output audio only? A video version would have to be made on the church PC.

## Open questions

- **Recordings:** Which folder do they land in, and what kind of files are they (board `.wav`, `.mp4`/`.mov` video, multitrack)?
- **Church PC:** Is it Windows, and does it have the Dropbox desktop app?
- **File naming:** The sample is called `2026-18-26-2ndService`, and there's no month 18. Agree on a pattern, for example `2026-11-29 2nd Service`.
- **Glossary spellings:** names and places that need confirming (`glossary.txt`).
- **Account:** whose Claude account owns the scheduled task. Ideally a shared production account, so it doesn't stop if someone leaves.
