# Using both models, plus the AI reviewer

**Summary:** run Deepgram and a second engine on every recording and merge the results. The second engine was Groq Whisper Turbo; since 2026-12-05 it's **Nemotron 3.5 through OpenRouter** (see [Second engine](#second-engine) below). The merged transcript is the most accurate one we've measured. Where the two models disagree, those spots become a short list, which the Claude reviewer cuts down further before a person listens.

## Why both

| | Words wrong (TED benchmark) | Cost per 48-min service |
|---|---|---|
| Deepgram alone | 2.4% | $0.21 |
| Turbo alone | 2.6% | $0.03 |
| **Merged (Deepgram + Turbo)** | **2.2%** | $0.24 |

That's about 1 in 12 errors removed, for 3 cents more. The bigger gain is that **each model catches the other's failures**:
- In the 2nd service, Deepgram skipped a 90-second conference video. Whisper transcribed it, so the merge fills the gap.
- Whisper sometimes invents text over music. Deepgram doesn't, so the invented text shows up as a disagreement instead of slipping through.

Deepgram's free $200 credit covers about 775 hours of audio, which is years at our volume.

We tested voting with Whisper v3 as a third model. It didn't help, because v3 and Turbo make the same mistakes.

## Second engine

Measured 5 December 2026 on the same TED talks:

| Merged pair | Words wrong | Unsure spots (5 talks) | Second engine per hour of audio |
|---|---|---|---|
| Deepgram + Whisper Turbo (via OpenRouter) | 2.28% | 222 | ~$0.02 |
| **Deepgram + Nemotron 3.5 (via OpenRouter)** | **2.28%** | **128** | ~$0.06 |

Accuracy is the same and there are far fewer spots to check. Nemotron makes different mistakes from Deepgram, so where they agree they're usually both right. Whisper through OpenRouter is served by DeepInfra and scored worse alone than Groq's Whisper did (3.4% vs 2.6%).

Nemotron has none of Whisper's per-section "probably no speech" scores. Those never caught the invented text in the 2nd service anyway. The merge flags gaps and disagreements without them.

The tables above this section are from the Groq Whisper era (4 December).

## How to run it

```
python process.py "<audio file>"
```

This runs the steps below, about 1–2 minutes for a service. Steps already done are skipped, so a re-run never pays twice.

| Step | Script | What happens | Cost |
|---|---|---|---|
| 1 | `transcribe_deepgram.py` + `transcribe_openrouter.py` (Nemotron 3.5) | Both models transcribe at the same time | ~$0.26 |
| 2 | `merge.py` | Combines them and lists every unsure spot | free |
| 3 | `review.py` | Claude settles what it can; the rest goes on a listening list | ~$0.30 |

Each script can also be run on its own.

## Step 2: the merge rules (`merge.py`)

1. **Deepgram is the base:** it has speaker labels and a confidence score for every word.
2. Where the models heard different words, Deepgram's version is kept unless **Deepgram's own confidence is below 0.8**. In that case Whisper's version is used.
3. Where **Deepgram has nothing but Whisper has 4+ words**, Whisper's words fill the gap. These are always flagged, because they could be invented.
4. Differences that are only formatting ("14" vs "fourteen", "okay" vs "ok") are ignored.
5. Any stretch of **20+ seconds with no words** is flagged: music, a video, or speech both models missed.

The 2nd service produced **69 unsure spots**: 67 disagreements, 1 section only Whisper heard, and 1 long silence.

Whisper's own "no speech" score did *not* catch the invented text in the 2nd service; it marked it as confident speech. So the merge flags these sections instead of deleting them, and the reviewer judges whether they make sense.

## Step 3: the AI reviewer (`review.py`)

Claude (Opus 5.5) gets each unsure spot with 30 words of context on either side, both versions, and the word list in `glossary.txt`. For each spot it returns:
- which version is right, or the correct words if both are wrong
- how sure it is (high, medium or low)
- whether a person needs to listen
- a one-line reason

Then:
- **High-confidence answers are applied automatically**, as a fix or as confirmation that the current version is right.
- **Everything else goes on the listening list:** medium or low confidence, text only Whisper heard, and long silences.
- **New names Claude noticed are listed** so someone can add the right spellings to `glossary.txt`.

### What the person gets

`output/<recording>/<recording>.review.md` has three parts:
1. **Please listen to these:** timestamp, what the transcript says now, the other version, Claude's best guess, and why.
2. **Names and terms to confirm**
3. **Fixed automatically**, kept so someone can spot-check them

Instead of 48 minutes of listening, it's a few minutes of clips. The real numbers will come from the first live run.

### Things to know

- **Claude can't hear the audio.** It judges by meaning, grammar, Bible wording and the word list. When two versions both make sense, it leaves the decision to a person.
- It's told to keep the speaker's actual words, including casual speech, repeats and grammar slips, and never tidy or paraphrase.
- **Timestamps are kept.** Fixes replace words, and new words take the timing of the words they replace.
- To check the cost without calling Claude, run `python review.py "<audio>" --dry-run`. It also saves the exact prompt to `data/` so you can read what Claude is sent.
- Estimated cost is about **$0.30 per 48-min service**. The live run reports the real cost in `data/<recording>.review.json`.

### Before the first live run

1. **Sign in to the Anthropic API:** run `ant auth login`, or add `ANTHROPIC_API_KEY=` to `.env`. This is a Claude Console account, separate from a claude.ai login.
2. **Fill in `glossary.txt`** with confirmed spellings: pastors, staff, guest speakers, places, ministries, events. Better spellings there mean fewer spots left for a person.
3. **Check the first review.** Listen to a handful of the "fixed automatically" items to make sure Claude's high-confidence answers are trustworthy on our audio. If they aren't, tighten the rule so fewer fixes are applied automatically.

## Tuning

| Setting | Where | Effect |
|---|---|---|
| `--min-confidence 0.8` | `merge.py` | Higher means Whisper's words are used more often. 0.8–0.9 tested best |
| `GAP_FILL_MIN_WORDS`, `SILENT_GAP_SECONDS` | top of `merge.py` | When Whisper fills Deepgram's gaps, and how long a silence gets flagged |
| `CONTEXT_WORDS`, `BATCH` | top of `review.py` | How much context Claude sees, and how many spots go in each request |
| `--model` | `review.py` | Sonnet 5.5 costs half as much as Opus 5.5. Compare on a few services before switching |

After changing merge settings, re-run `python benchmark.py` (free) to make sure the score didn't get worse.
