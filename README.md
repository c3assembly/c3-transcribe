# C3 transcription tools

These scripts send service and podcast audio to a speech-to-text service and get back transcripts with timestamps: a plain `.txt` file and `.srt` captions.

Two services are set up. OpenRouter is one account that reaches many speech-to-text models; these are the ones we've tested:

| Service | Model | Cost per hour of audio | Notes |
|---|---|---|---|
| OpenRouter | `nvidia/nemotron-3.5-transcribe` | about $0.06 | **Most accurate we've tested** (2.2% of words wrong on the TED benchmark). Used by `process.py` |
| OpenRouter | `whisper-large-v3-turbo` | about $0.01 | Cheapest, but less accurate through OpenRouter (3.4%) than it was on Groq |
| OpenRouter | `whisper-large-v3` | about $0.03 | Slightly more careful version of the same model |
| Deepgram | `nova-3` | $0.26 | Labels who is speaking (covered by our $200 free credit) |

**Recommended: use Deepgram and Nemotron together** (what `process.py` does since 2026-12-05). Each model catches the other's failures, and the spots where they disagree become a short listening list, about 40% shorter than with Whisper Turbo. Benchmark numbers: [docs/results.md](docs/results.md). See [docs/combining-models.md](docs/combining-models.md).

---

## Quick start

### 1. One-time setup

You need Python 3.11 or newer and [ffmpeg](https://ffmpeg.org/) installed. Then:

```
pip install -r requirements.txt
```

Copy `.env.example` to `.env` and paste in your API keys:

```
DEEPGRAM_API_KEY=...
OPENROUTER_API_KEY=...
```

Keep `.env` private. It's your account's password for these services, so don't email it or commit it anywhere.

For the AI reviewer, also sign in to the Anthropic API once: `ant auth login`, or add `ANTHROPIC_API_KEY=` to `.env`. Without it, everything except the review step still works.

### 2. Process a recording

Open a terminal in this folder and run:

```
python process.py "..\2026-18-26-2ndService.wav"
```

This transcribes with Deepgram and Nemotron at the same time, merges the two, and has Claude review the spots where they disagree. A 48-minute service takes about 2 minutes and costs about $0.26 for transcription (Deepgram's $0.21 comes out of its free credit), plus about $0.30 if the AI review is on.

To run one model on its own:

```
python transcribe_openrouter.py "<audio file>" --model nvidia/nemotron-3.5-transcribe   # Nemotron (about $0.05 per service)
python transcribe_openrouter.py "<audio file>" --model whisper-large-v3-turbo           # Whisper Turbo (about 1 cent)
python transcribe_deepgram.py "<audio file>"                      # Deepgram (about $0.21 per service)
python transcribe_deepgram.py "<audio file>" --keyterm "Nipowin" --keyterm "C3"   # help it with names
```

### 3. Find the results

Each recording gets its own folder in `output/`:

```
output/
  2026-18-26-2ndService/
    2026-18-26-2ndService.review.md                         <- START HERE: the short list of spots to listen to
    2026-18-26-2ndService.reviewed.nova-3+nemotron-3.5.srt      <- final captions (import into Premiere / Resolve / YouTube)
    2026-18-26-2ndService.reviewed.nova-3+nemotron-3.5.txt      <- final plain transcript
    2026-18-26-2ndService.combined.nova-3+nemotron-3.5.srt/.txt <- merged, before the AI review (the final version while review is paused)
    2026-18-26-2ndService.deepgram.nova-3.srt/.txt              <- each model on its own
    2026-18-26-2ndService.comparison.md                     <- report, if you ran compare.py
    data/        <- machine files (raw API replies). Don't edit; the other scripts read them
    reference/   <- clips for the hand-checked accuracy test
    logs/
```

Recordings processed before 2026-12-05 have `nova-3+v3-turbo` in these names instead.

### 4. Optional: compare the models

If you transcribed the same recording with more than one model:

```
python compare.py "..\2026-18-26-2ndService.wav"
```

This writes `<recording>.comparison.md` with cost, speed and timestamp agreement, plus a table of every spot where the models heard something different, with times so you can go and listen.

---

## The scripts

| Script | What it does | Costs money? |
|---|---|---|
| `process.py` | **Runs everything:** both transcriptions, merge, AI review. Skips steps already done | Yes, about $0.26 per service (+$0.30 with review) |
| `trim.py` | Cuts the dead air at the start and end (from the transcript's word times) into `<name>.trimmed.mp3`, with captions shifted to match. Songs with lyrics are kept | No |
| `episode.py` | Makes the podcast episode: intro + **only the message** (sermon) + outro, levelled to podcast loudness, with captions for Spotify (no speaker labels) and a title and description. A Claude session finds where the message starts and ends (`--export` writes its task); without an answer, or if the answer doesn't look right, it uses the whole service and says why | No |
| `cloud_run.py` | What the cloud task runs: finds new recordings in the shared Dropbox folder (read only), shrinks, transcribes, trims, makes the episode and saves results to the app folder. `--agent-review` then `--finish-review` adds the AI review and the message finder, both done by the cloud session itself | Same as `process.py` |
| `merge.py` | Combines the Deepgram and Nemotron transcripts and lists the unsure spots (`--second whisper-large-v3-turbo` for the old pairing) | No |
| `review.py` | Claude checks the unsure spots, fixes the ones it's sure of, and writes the listening list. `--dry-run` shows the cost first. `--export`/`--import` lets a Claude session do it instead, at no extra cost | API: about $0.30 per service. Session: included in the Claude plan |
| `transcribe_openrouter.py` | Transcribes with Whisper through OpenRouter (or any OpenRouter model with word timestamps, via `--model vendor/name`). Long audio is cut into 5-minute pieces automatically, so there's no file-size limit to worry about | Yes, a few cents |
| `transcribe_groq.py` | The older version that calls Groq directly. Kept for old recordings; needs `GROQ_API_KEY` | Yes, a few cents |
| `transcribe_deepgram.py` | Transcribes with Deepgram, including speaker labels | Yes, a few cents |
| `compare.py` | Compares the models' transcripts of one recording | No |
| `make_reference.py` | Cuts short clips and drafts a transcript for a person to check | No |
| `accuracy.py` | Scores each model against the clips a person checked | No |
| `benchmark.py` | Accuracy test on public TED talks that already have exact human transcripts | Only the first time (about $0.45) |
| `common.py` | Shared code used by the scripts above; you don't run it yourself | — |

Every script prints its own help with `python <script> --help`.

Tip: `python transcribe_openrouter.py "<audio>" --rebuild` re-creates the `.txt` and `.srt` from the saved API reply without paying again. Use it after changing caption settings.

---

## More documentation

- [docs/combining-models.md](docs/combining-models.md): why we use both models, how the merge and AI reviewer work, and how to tune them
- [docs/status.md](docs/status.md): **where we are**, what's next and open questions
- [docs/episode-method.md](docs/episode-method.md): **how the podcast episode is made**: finding the message, the safety net, sound settings, and test results
- [docs/cloud-agent.md](docs/cloud-agent.md): **the chosen setup**. A Claude cloud agent picks up recordings from Dropbox each week (`cloud_run.py`), with no server
- [docs/deploy.md](docs/deploy.md): alternative, **set up a server**, so staff upload on a web page and everything runs automatically
- [docs/backend-plan.md](docs/backend-plan.md): how the server works, what's next (review page, AI trimming of the start and end)
- [docs/results.md](docs/results.md): what we tested, what it cost, and how the models compare
- [docs/accuracy-testing.md](docs/accuracy-testing.md): how to measure accuracy on our own recordings
- [docs/improving-accuracy.md](docs/improving-accuracy.md): known problems, why we're not training a custom model, and the plan for a word list and an automated reviewer

## Folder map

```
Transcribing/
  README.md                 <- you are here
  docs/                     <- the guides linked above
  backend/                  <- web upload page + background worker (see docs/deploy.md)
  deploy/                   <- server setup script and service files
  *.py                      <- the scripts
  requirements.txt          <- Python packages to install
  .env                      <- your API keys (private, not shared)
  .env.example              <- template for .env
  glossary.txt              <- C3 names and terms with correct spellings (used by the AI reviewer)
  output/                   <- one folder per recording
  benchmark/
    data/                   <- downloaded TED talks + their human transcripts
    output/benchmark.md     <- benchmark results
    output/<talk>/          <- each model's transcript of each talk
```
