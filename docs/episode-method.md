# How the episode is made

Each recording becomes a podcast episode with **no one editing or checking it**:

```
1. Transcribe    Deepgram + Nemotron, merged (word-level times)
2. Find message  the cloud Claude session reads the transcript and quotes the first and last words
3. Check         the code finds those words and runs safety checks (fallback if anything is off)
4. Build         intro + message + outro, each levelled to -16 LUFS, captions shifted to match
```

## 1. Finding the message (AI)

The session gets the whole transcript as a timeline (one line every ~15 s, with times) and these rules:

| | Keep | Cut |
|---|---|---|
| **Start** | Where the teaching begins: series, title, Bible passage, or a story the message builds on | Worship, welcomes, greetings, announcements, offering, videos, "meet someone", opening prayer |
| **End** | Through the response or altar call and the prayer to follow Jesus | Communion instructions, offering, announcements, closing worship, "see you next week" |

It answers with the **exact first and last words**, a title, the series and speaker if mentioned, and a 2–3 sentence description.

**Why quote words instead of giving times:** the AI's times are rough (the timeline line where the words appear). The code places the cut from the transcript's own word timings: 0.5 s before the first word and 1.5 s after the last, never into a neighbouring word. So a cut can't land mid-word.

**Applause at the end (added 2026-12-18):** the team wants the concluding applause in the episode. Applause has no words, so the code listens for it: after the last word it keeps the sound for as long as it stays within 20 dB of the speech, and stops 0.5 s after the room has been quiet for 1.5 s. It never keeps more than 12 s, and it stops where someone starts talking (two or more words close together; a lone shout of "amen" doesn't count). The end then fades out over up to 2 s. If there's no applause, the end is the same as before. `episode.txt` says how many seconds were kept. Tested on generated audio only so far: check the end of the first real episodes.

## 2. The safety net (no human needed)

| Situation | What happens |
|---|---|
| Answer badly formatted, or quoted words not in the transcript | `--finish-review` reports it to the session, which fixes it. Nothing is uploaded until it's right |
| No answer, or "no message" (e.g. worship night) | Episode = the whole service, dead air trimmed |
| Message under 20 or over 70 minutes | Whole service (protects against a wrong or cut-off answer) |
| Message starts in the second half of the recording | Whole service |
| No intro or outro in Dropbox `/Assets` | Episode without them; the run says so |

In every fallback, `<name>.episode.txt` starts with ⚠ and says why. **The worst case is a longer episode, never a broken or missing one.**

## 3. Sound

- Cut from the **original recording**, not the speech-only copy used for transcribing.
- Intro, message and outro are each measured and levelled to **-16 LUFS** (podcast standard) with peaks kept under -1.5 dBTP (two-pass loudnorm), so the intro isn't louder than the room recording.
- Short fades on the cut edges (0.3 s in, 1 s out). The intro and outro already fade, so the parts are joined without crossfades.
- 160 kbps stereo MP3 with the title tag set.

## 4. What's delivered

In `Done/<campus>/<name>/`:
- `<name>.episode.mp3`: the episode
- `<name>.episode.srt`: captions without speaker labels, ready for Spotify for Creators (Details → Upload transcript)
- `<name>.episode.txt`: title, description, where it was cut and why

## Tested (2026-12-06)

Four recordings, each a different shape. The answers were written the way the cloud session writes them, then checked by the code.

| Recording | Shape | Result |
|---|---|---|
| Ps Katie, Hamilton (51 min) | Guest speaker: 8 min of prayer, greetings and promos, communion at the end | Message 7:49–49:31 → **42:45 episode** |
| 2nd Service (48 min) | Announcements, then a personal story that the teaching builds on | Message 11:27–46:44 (35 min), starting at the story |
| Midtown men's event (38 min) | Recording starts mid-sentence; ends with prayer ministry and worship | Message 2:16–28:18 (26 min) |
| Podcast demo (13.5 min) | Recording cut off 2 minutes into the message | Safety net: refused a 2-minute episode, **used the whole recording** with ⚠ |

Every cut landed between the right words. Built episodes measured -16.4 and -16.7 LUFS, with peaks of -1.1 and -1.7 dBTP.

## Known limits

- **Judgment calls on the boundary.** Where a story or announcement blends into the message (like the 2nd Service), the AI picks a reasonable start, but a person might pick a slightly different one. A wrong guess makes the episode a bit longer or shorter, never broken.
- **Model.** The weekly task uses Sonnet 5.5. These tests were judged at Opus level, so check the first 3–4 weekly episodes (start and end only, about 1 minute each) before relying on it fully.
- **Unusual services** (two speakers splitting the message, or a message over 70 minutes) fall back to the whole service. Raise `SERMON_MAX` in `episode.py` if long messages are normal.
