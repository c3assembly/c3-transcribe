# Where we are (updated 2026-12-18)

**Accuracy benchmarks (2026-12-21).** We can now measure how well the cut and the transcript come out, instead of guessing. How to run them: [accuracy-testing.md](accuracy-testing.md).
- **The cut.** `trim_benchmark.py` scores where the episode starts and ends against an answer key (`benchmark/trim/truth.json`). First run: 6 recordings, Sonnet and Opus 3 tries each, using the same instructions and checks as the weekly run. All 36 tries made a valid cut (the whole-service fallback was never needed). On 4 recordings almost every answer landed within 5 s of the others. The differences are judgment calls, not misreadings: where a guest's greeting turns into the message, and whether worship during ministry time or a closing prayer belongs in. Each model once ended 6 to 7 minutes off: Sonnet kept a worship set, and Opus stopped before the closing prayer. The answer key is only *proposed* (the middle answer) until someone listens: clips and a sheet are in `benchmark/trim/listen/`. Until then the scores show agreement, not accuracy.
- **Found along the way:** 3 of the Midtown recordings end right on the message's last words or mid-prayer (25 Jan, 1 Feb, men's event 24 Jan). The recordings themselves may be cut short.
- **The transcript.** The answer-key drafts now compare Deepgram with Nemotron (not Whisper), and the accuracy report adds **Names right**: how many glossary names (people, places, series) came out correctly.

**Applause and 4 per run (2026-12-18).** Items 1 and 2 of **Next** are built. The episode now keeps the applause after the last words (until the room quiets down or someone starts talking, at most 12 s, then a fade-out), and a run does up to 4 recordings, one per campus. 91 tests pass. The applause part was tested on generated audio only: when the first real episodes come in, listen to the last 20 seconds. With 4 recordings a run can take longer than 10 minutes, so the weekly task should run its commands in the background (item 10).

**The podcast team's workflow (2026-12-16).** The team sent their workflow (`C3_Toronto_Podcast_Workflow.pdf`, 4 pages). It fits what's built: automation does files and assembly, and a person approves the cuts and the publishing. Seven points differ; they're now items 1–7 of **Next** below. The reply for the team, with their open questions, is the doc "Podcast workflow: our reply to the team": https://claude.ai/artifact/9DmrakZgGStAWGDwY37rXG. What the workflow says:
- **Four campuses.** Downtown (also called Toronto) livestreams on YouTube, trims the video there, and it's downloaded and turned into MP3. Etobicoke, Hamilton and Midtown record service video locally and send it to Caris.
- **Caris** supplies, for every campus, the sermon title, the preacher and sometimes a start time.
- **Episode** = the same intro + the sermon + the altar call and any concluding applause + the same outro, as an MP3. The intro and outro are the same for every campus and episode.
- **Host is Podomatic** (podomatic.com), not Spotify for Creators. We found no public upload API, so publishing stays manual.
- **Target:** collect footage after Sunday services, edit Sunday evening, publish **before Monday**.
- **Pilot success:** one approved MP3 per intended episode, correct metadata, nothing published twice, released before Monday.

**Before that (2026-12-11).** The real folder is connected and the first real-folder run worked: the test upload `Midtown/260201_0185_34.wav` was found through the view-only link and transcribed into `Done/Midtown/260201_0185_34 (2)/`. That run fetched the code just before the tidy-folder and Slack-link changes, so it used the old layout. **Next test:** upload the same file again as `Midtown/2026-02-01 1st Service.wav` and press **Run now**. Check that the Done folder has 4 files on top plus `extras/`, and that the Slack line links to the folder.

**The whole flow worked end to end in the cloud (2026-12-07).** The test task took one new Midtown recording (`260125_0182_34`, 29.5 min) from the shared test folder and, in about 7 minutes:
- transcribed it;
- had the cloud session review 68 unsure spots (fixed 2, confirmed 30, left 36 for a person);
- found the message (1:31 to 29:28) and made a **29:01 episode** with intro and outro, titled "Hold Fast to God's Voice" (series "Hold Fast", speaker "Chrissy");
- uploaded it all to `Done/Midtown/260125_0182_34/` and posted to Slack.

Cost: about $0.16 for transcription (about $0.13 of it from the Deepgram credit, so about $0.03 cash). The review and the episode cost nothing extra. **To check:** the message ends on the recording's last line, so the recording may have been cut off. Listen to the end, and confirm the spelling "Chrissy".

**Faster runs (2026-12-07).** Nemotron now transcribes 4 pieces at once instead of one after another: a 51-minute recording took 31 s instead of about 80 s, with the same pieces, results and cost. Every step now also prints how long it took. The slowest remaining step is the episode's loudness levelling.

**Loudness speedup tested, not switched (2026-12-10).** On 30 minutes of a Midtown recording, the current levelling took 60 s to measure and 91 s to apply. Our recordings sit about 11 dB below the target, with peaks too high to just turn them up, so ffmpeg gently evens out loud and quiet parts. Most of the time goes there, not on measuring. Two faster options:
- **Faster meter, same levelling:** 8 s to measure instead of 60 s. It reads the same loudness, but it can't supply a small correction ffmpeg works out per recording (−0.6 to +1.3 dB on our files), so episodes come out up to about 1 dB off target. Saves about 1 minute per episode.
- **Faster meter, turn up + limiter:** 27 s in all instead of 151 s. But loud and quiet parts are no longer evened out (loudness range 12.5 instead of 8.3), and peaks come out higher. It sounds different.

Kept the current method: the run is unattended, so a minute or two doesn't matter, and even levels suit listening in a car or on earbuds. Revisit only if run time becomes a problem.

**Speech-to-text change (2026-12-05):** Groq is dropped (we can't pay for it). The second engine now runs through **OpenRouter**. A new benchmark found Whisper through OpenRouter less accurate than on Groq, and **NVIDIA Nemotron 3.5** more accurate than anything else we've tested. So the pipeline now uses **Deepgram + Nemotron**: same accuracy as before, about 40% fewer unsure spots, about 5¢ more per hour of audio. Numbers: [results.md](results.md).

**The whole flow works in the cloud (2026-12-05).** A one-time cloud task found a WAV uploaded to a test folder, shrank it, transcribed it and saved the results to `Done/Midtown/<name>/`, in about 4 minutes and $0.22. Nothing needs installing at the church: the cloud run reads recordings straight from the shared folder (read only). What's left is in **Next** below.

**AI review without the API key (built 2026-12-06, used by the test task since 2026-12-07).** The cloud Claude session does the review itself, so it costs nothing beyond the Claude plan. On the 48-minute 2nd Service it checked 69 unsure spots: fixed 14, confirmed 33, left 22 for a person (about 4 minutes of listening).

**Finished episode (built 2026-12-06, tested in the cloud 2026-12-07).** The run can now make the podcast episode itself: intro + only the message + outro, levelled, with Spotify captions, a title and a description. The cloud session finds where the message starts and ends; if it's unsure, the episode safely falls back to the whole service. How it works and test results: [episode-method.md](episode-method.md).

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
- **Intro and outro** are in the Dropbox app folder `/Assets` (2026-12-07).
- **Test task uses the session review (2026-12-07):** "C3 transcription (test, one-time)" checks first (`--check`, and stops unless exactly the expected recording is new), then runs `--agent-review`, answers every file, and runs `--finish-review`.
- **Slack message (2026-12-07):** `slack_message.py` posts one line per episode (✅ ready, ⚠️ listen first, ❌ failed, 🔧 being fixed) through an incoming webhook. It's live in a separate test workspace.
- **Applause kept (2026-12-18):** after the message's last words, `episode.py` keeps the sound while it stays loud (within 20 dB of the speech), up to 12 s, stopping where someone starts talking. `episode.txt` says how much was kept. How it works: [episode-method.md](episode-method.md).
- **Up to 4 recordings per run (2026-12-18):** `--max` now defaults to 4 (was 2), so a third or fourth campus no longer waits a week.
- **Speed (2026-12-07):** Nemotron sends up to 4 pieces at once (`transcribe_openrouter.py`), and every step logs its time (`[time] …`). 72 tests pass.
- **No duplicate trimmed copy (2026-12-10):** when trim finds no dead air to cut, it writes only `trim.txt` (saying so) and skips the `.trimmed.mp3`/`.srt` copies, which were the same as the full recording. 74 tests pass.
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

- **Tidy Done folders (2026-12-10):** each recording's folder used to hold 16 files. Now the top has only the 4 the team uses (`episode.mp3`, `episode.txt`, `episode.srt`, `transcript.txt`); everything else is in `extras/`. Older folders keep their old layout. 78 tests pass.

- **Slack links to the results (2026-12-11):** each ✅/⚠️ line now links to its Done folder (view-only, Dropbox team members only; only `/Done` folders can get a link). The app now has `sharing.write`; the new token is in the local `.env` and the cloud environment (tested: Dropbox reports the link as team only, viewer). 83 tests pass.

## Next (in order)

**From the team's workflow (2026-12-16).** Items 1–2 need no answers; the rest wait on the questions in the team doc.

1. ✅ **Keep the concluding applause** (done 2026-12-18, see **Done**). Still to do: listen to the end of the first real episodes.
2. ✅ **Four campuses per run** (done 2026-12-18: `--max` defaults to 4). Raise it further if a campus publishes several services on one Sunday (open question below).
3. **Downtown folder.** Proposed: whoever trims the livestream downloads it from YouTube Studio and saves it to a `Downtown` folder in the shared Dropbox. Automated YouTube downloads from the cloud are unreliable (YouTube often blocks cloud servers).
4. **Episode record from Caris.** One record per recording: campus, date, title, preacher, optional start time. Use Caris's title and preacher before Claude's guess, and the supplied start time when there is one; missing details → ⚠️. The same record holds corrected cut times (replaces the "fix a wrong cut" file in item 12).
5. **Run times.** Two or three runs on Sunday evening instead of one at 3 pm, so late uploads are still out before Monday.
6. **Missing-campus summary.** The Sunday-evening Slack summary also names each campus with nothing uploaded yet.
7. **Publishing on Podomatic, by hand.** Update the Miro guide (its "Publishing on Spotify" frame) and the episode notes. If Podomatic doesn't take caption files, the `.srt` is no longer needed.

**Earlier items:**

8. **Listen to the test episode** (`Done/Midtown/260125_0182_34/`). Check where it starts (0:30, after the intro) and ends (about 28:27). Say if the cut is wrong, and confirm the speaker's name.
9. **Point it at the real folder.** The real folder is "PODCAST AUTOMATION 2026" (campus folders Midtown, Hamilton, Etobicoke; empty so far). Its **view-only** link was checked on 2026-12-10 (Dropbox says viewer access; `--check` lists all three campuses) and saved in the local `.env`.
   - The cloud environment "Podcast_Automation" has the new `SOURCE_LINK` and `DROPBOX_REFRESH_TOKEN` (2026-12-11). The repo moved to `c3assembly/c3-transcribe`, and the cloud fetches from it fine.
   - No `--since` needed: the folder is new, so everything in it is meant to be done.
   - Still to do: the re-upload test above, and the readiness review.
10. **Create the weekly cloud task.** The Team Owner must turn on scheduled tasks first. Proposed settings:
   - **Name:** C3 weekly transcription
   - **When:** Sundays at 3 pm Toronto time (`CRON_TZ=America/Toronto 0 15 * * 0`)
   - **Repo:** `c3assembly/c3-transcribe`
   - **Model:** Sonnet 5.5
   - **Instructions:** run each command in the background and wait for it (with 4 recordings a command can pass the 10-minute limit for one command; `--finish-review` takes about 3 minutes per recording; if one is stopped anyway, run it again, finished recordings aren't redone), run `python cloud_run.py --agent-review`, read each file it lists and write the answer file it names, run `python cloud_run.py --finish-review` (fix any answer it reports and run it again), report what was done or failed, and don't change code or commit.
11. **Move Slack to the main workspace** (on hold, the user will decide later, together with who owns the weekly task and the run time). It works in the test workspace. The main workspace has hit the free plan's 10-app limit, so free up an app slot, make a new webhook there, and replace `SLACK_WEBHOOK_URL`. Steps: [cloud-agent.md](cloud-agent.md#6-slack-message-optional).
12. **A way to fix a wrong cut (proposed, not built).** The team writes the right times (`start 32:10, end 1:05:40`) in a small file in Dropbox. The next run rebuilds only the episode, with no new transcription, and posts ✅. Decided approach: Claude cuts, a person checks (every episode for the first 3 to 4 weeks, then only the ⚠️ ones).
13. **Later: publish automatically.** The host is Podomatic (2026-12-16; earlier notes said Spotify for Creators). No public upload API was found, so publishing stays a manual upload. Keep it manual for the first 3–4 weeks anyway, to confirm the cuts.

**Accuracy (2026-12-21):**

14. **Confirm the cut answer key by ear** (about 15 minutes). Play the clips in `benchmark/trim/listen/` with `listen.md` beside them, correct any time in `truth.json`, and set each to "confirmed". Decide the three judgment calls noted there: where the message starts when the greeting runs into it, and whether worship during ministry and a closing prayer belong in the episode. Then run `python trim_benchmark.py score` again. The answers may also mean the task's instructions need a clearer rule.
15. **More answer-key recordings.** Ask the team for past hand-cut episodes together with their raw recordings. `python trim_benchmark.py locate <episode> <recording> --save` finds where each one sits, which gives a confirmed answer with no listening.
16. **Transcript answer key on our own audio.** Pick about 10 one-minute clips (different speakers and campuses) and run `make_reference.py` on each. The team corrects the drafts, then `accuracy.py` scores word errors and names. Before that, fill `glossary.txt` with names the team confirms.

## The finished episode (built 2026-12-06)

The run now makes the podcast episode, not just text:

```
find the message (cloud session)  →  intro + message + outro  →  each levelled to -16 LUFS  →  captions shifted to match
```

- **Where the cut goes:** the session reads the transcript as a timeline (`sermon.md`) and answers with the first and last words of the message. **Start:** where the teaching begins, after worship, welcomes, greetings, announcements and the opening prayer. **End:** after the response or salvation prayer, before communion instructions, announcements and closing worship. The code finds those exact words in the transcript and cuts in the pause before or after them, so it can't cut mid-word. Any applause right after the last words is kept (up to 12 s), then faded out.
- **Nobody has to watch it.** If there's no answer, the words can't be found, or the result doesn't look like a sermon (under 20 or over 70 minutes, or starting in the second half), the episode is the whole service with dead air trimmed, and `episode.txt` starts with ⚠ and says why. A badly formatted answer is reported to the session to fix before anything is uploaded.
- **Delivered to `Done/<campus>/<name>/`:** `<name>.episode.mp3` (160k stereo, title tag set), `<name>.episode.srt` (no speaker labels, ready for Spotify's "Upload transcript"), `<name>.episode.txt` (title, series, speaker, description, where it was cut and why).
- **Audio quality:** cut from the original recording, which the review job keeps until `--finish-review` and then deletes.
- **Without `--agent-review`** (API review or no review) the episode is still made, as the whole service.
- **Tested 2026-12-06 on four differently shaped recordings** (guest speaker, story-led message, men's event, recording cut off mid-message): every cut landed between the right words, and the cut-off one safely fell back to the whole recording. Details: [episode-method.md](episode-method.md).
- **Intro (decided 2026-12-16, team workflow):** the same intro and outro for every campus and episode. A video version would be a separate, bigger job.

## Open questions

Asked of the team in the doc (2026-12-16): https://claude.ai/artifact/9DmrakZgGStAWGDwY37rXG

- **Podomatic:** is it staying as the host, and does it take caption files?
- **Downtown:** who downloads the video from YouTube Studio, and by when on Sunday?
- **Caris's details:** a shared sheet, a form, or a text file next to the recording?
- **Run times:** roughly when on Sunday is the last recording in Dropbox?
- **People:** who listens and publishes, and who handles missing or late files?
- **Several services:** can a campus publish more than one service on the same Sunday?

Other:

- **Recordings (partly answered 2026-12-16):** the local campuses record service *video*, so expect `.mp4`/`.mov` (both handled). Still to see a real file from each campus.
- **File naming (decided 2026-12-10):** `YYYY-MM-DD Service`, for example `2026-12-14 1st Service.wav`. Rules: [cloud-agent.md](cloud-agent.md#naming-the-recordings); also frame 6 of the team guide on Miro.
- **Glossary spellings:** names and places that need confirming (`glossary.txt`).
- **Account:** whose Claude account owns the scheduled task. Ideally a shared production account, so it doesn't stop if someone leaves.
