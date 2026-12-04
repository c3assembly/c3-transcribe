# Improving accuracy

Current state: about 97.5% of words are right. Most remaining mistakes are **names and church terms**, plus some **made-up text over music**. Both can be fixed without training a model.

## Can we train our own model?

Not in any way that's worth it right now.

| Option | Possible? | Why not now |
|---|---|---|
| Deepgram custom model | Only through Deepgram's sales team, on an enterprise contract | Far more than our volume needs |
| Groq | No custom training; Groq runs only the standard models | — |
| Train Whisper ourselves | Yes | Needs 10–20 hours of hand-corrected transcripts and a GPU server we'd have to run. We'd lose Groq's $0.04/hr price and speed for a small gain |

Training mostly helps with unusual accents or audio. Our errors are names, and a word list fixes those more cheaply.

## Plan, in order of payoff

### 1. C3 word list (free on Groq, +$0.08/hr on Deepgram)

A list of names and terms the models should expect:
- pastors, staff and regular guest speakers
- towns and places (e.g. Nipowin)
- ministry, event and series names
- Bible translations we read from

This is already partly possible with the `--keyterm` option:
- **Deepgram:** each term is boosted.
- **Groq:** the terms are sent to Whisper as context.

**Next step:** keep the list in a file, `glossary.txt`, so it's used on every run automatically.

**Status:** waiting on the list from the team.

### 2. Automatic find-and-replace (free)

A list of fixes applied to every transcript after it comes back, for spellings we've confirmed:

```
C three -> C3
Lauren  -> Lorne        (only if Lauren never appears legitimately)
```

It's simple and predictable, and timestamps are not affected. **Status:** not built yet.

### 3. Better audio source

If we can record from the mixing desk instead of a room mic, that will usually improve accuracy more than any software change. Speaker labels should improve too.

### 4. Check every change

Re-run `benchmark.py`, plus `accuracy.py` once our own clips are checked, after any change. See [accuracy-testing.md](accuracy-testing.md). This makes sure a fix in one place doesn't break something else.

## Known problems

| Problem | Planned fix |
|---|---|
| **Whisper invents text over music/video** (6:00–6:42 in the 2nd service) | Groq marks each section with how likely it is to be speech and how confident the model was. Flag or drop sections that are probably music |
| **Deepgram skipped ~90 s of a video** (5:25–6:56) | Flag any gap over 20 s with no words, so a person checks it |
| **Deepgram heard only 1 speaker** | Re-test with desk audio |
| **Names spelled several ways** | Word list plus find-and-replace |

## Automated reviewer (planned)

The goal is for a person to listen only to the 10–20 spots that need it, not the whole 48 minutes. It works in layers, with cheap checks first:

1. **Rule checks (free):** flag low-confidence sections, long gaps, repeated phrases and over-long captions.
2. **Second opinion (about $0.04/hr):** run Turbo alongside the main model and flag anywhere they disagree. `compare.py` already finds these spots.
3. **Claude review (estimated $0.10–0.25 per service):**
   - Send only the flagged spots to Claude, with a few sentences around each and the word list.
   - For each spot, Claude suggests a fix, gives a reason and says how sure it is.
   - Fixes that match the word list are applied automatically. The rest go on a short review list with timestamps.
4. **A person** listens only to that list.

Timestamps are kept because the reviewer changes words, never timing.

**Limit:** Claude reads the transcript but can't hear the audio. It can catch "Lauren" when the word list says "Lorne", or a sentence that makes no sense. When two versions both sound plausible, a person has to decide.

**What's needed before building step 3:**
- the C3 word list
- an Anthropic API sign-in: run `ant auth login`, or put `ANTHROPIC_API_KEY=` in `.env`. This is a Claude Console account, separate from a claude.ai login.
