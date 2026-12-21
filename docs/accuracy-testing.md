# Measuring accuracy

There are two ways to test transcription accuracy, and one for the cut (where the episode starts and ends). None costs anything once the transcripts exist.

## 1. On public talks (already done)

```
python benchmark.py
```

This downloads 5 TED talks that come with exact human transcripts and runs all three models on them. It then scores each model and writes `benchmark/output/benchmark.md`. Talks that were already transcribed are skipped, so re-running it is free.

Use it as a **before-and-after check**. If you change a setting, such as adding a word list, re-run the affected model on the talks and make sure the score didn't get worse.

To pick other talks (numbered 0–10): `python benchmark.py --talks 1 3 6`.

## 2. On our own recordings (needs a person to listen)

This is the only way to know how well the models handle C3 names, scripture readings and our room sound. It takes about 15 minutes of listening.

### Step 1: cut test clips

Choose two or three 2-minute stretches that include talking, names and anything tricky. Then run:

```
python make_reference.py "..\2026-18-26-2ndService.wav" 5:20-7:20 11:00-13:00 30:00-32:00
```

This step needs the recording to have been through `process.py` already. The draft compares Deepgram with Nemotron (the two models in use); older recordings without Nemotron use Whisper v3 instead.

For each clip, it creates two files in `output/<recording>/reference/`:
- `<recording>__00320-00440.mp3`: the audio to listen to
- `<recording>__00320-00440.draft.txt`: a starting transcript

Three clips are already cut for the 2nd service: 5:20–7:20, 11:00–13:00 and 30:00–32:00.

### Step 2: correct the draft

The draft is lowercase with no punctuation, which is fine because punctuation isn't scored. Wherever the two models heard different things, the draft shows both:

```
and pastor [DEEPGRAM: lauren | NEMOTRON: lorne] said
```

Play the mp3 and fix the text so it matches **exactly what was said**:
- Replace each `[ ... ]` with the right words, even if both models were wrong.
- Fix any other mistakes you hear. Both models can agree and still be wrong.
- Leave out "um" and "uh". Keep everything else, including repeated words.

Save the corrected file next to the draft with `.ref.txt` instead of `.draft.txt`:

```
2026-18-26-2ndService__00320-00440.ref.txt
```

### Step 3: score

```
python accuracy.py "..\2026-18-26-2ndService.wav"
```

This writes `output/<recording>/<recording>.accuracy.md`, which contains:
- each model's word error rate on your clips
- a score for each clip
- the list of words each model got wrong

- how many of the names and terms in `glossary.txt` each model wrote correctly (**Names right**), and which it got wrong

It scores every transcript of the recording, including the merged one and the Claude-reviewed one, which is what gets published. The script refuses to run while any `.ref.txt` still contains a `[DEEPGRAM: ... | ...]` marker.

## Reading the scores

- **Fair WER** is the one to judge by. It ignores formatting differences like "C three" vs "C3", "14" vs "fourteen", and "okay" vs "ok".
- **Strict WER** counts those differences as errors. It's useful for seeing how much cleanup a transcript needs before publishing.
- Under 5% fair WER reads as near-perfect. 5–10% is usable with light editing. Over 15% means something is wrong, such as poor audio, music or the wrong language setting.
- With only 6 minutes of clips, a gap of 1–2% between models is within noise. Look at the list of mistakes, not just the number.

## 3. The cut: where the message starts and ends

`trim_benchmark.py` checks the message finder (the step that decides where the episode starts and ends) against an answer key. It uses the weekly run's own task text and cut code, so the score is what the team would get.

### The answer key

`benchmark/trim/truth.json` lists the test recordings with the right start and end of the message (and optionally where the applause should stop). Each entry has a **status**:
- `proposed`: filled in from the models' middle answer; nobody has listened yet. A score against it only shows how much the models agree.
- `confirmed`: a person listened and set or corrected the times.
- `published episode`: taken from an episode the team cut by hand (see below).

To check proposed times by ear (about 2 minutes per recording):

```
python trim_benchmark.py listen
```

This writes a 1-minute clip around each start and end to `benchmark/trim/listen/`, with `listen.md` saying where in each clip the cut should be and which words are there. Correct the times in `truth.json` if needed, and set `"status": "confirmed"`.

**From a hand-cut episode.** If the team has an episode they cut themselves and its raw recording, run both through `process.py`, then:

```
python trim_benchmark.py locate "<episode>" "<recording>" --save
```

It finds where the episode's speech sits in the recording (the intro and outro don't match anything, so they're ignored) and saves that as the answer.

### Running it

```
python trim_benchmark.py tasks --models sonnet opus --runs 3
```

This writes one task per recording, model and try to `benchmark/trim/tasks/<model>.run<N>/`, and prints what to give each Claude session (one session per folder, using that model). Each session writes its answers to `benchmark/trim/answers/`. Then:

```
python trim_benchmark.py score
```

This writes `benchmark/trim/report.md`:
- per model: how many cuts were right (within 10 s, about a sentence), how far off the rest were, how often the safety net used the whole service, and how often the answer needed fixing
- every try, with how many seconds it was off at the start and end (+ = late, − = early), and the applause end if the key has one
- how far apart the same model's tries landed

Re-run `score` after any change to the task text in `episode.py` or the model the weekly task uses. Only `truth.json` and `report.md` go into git; the tasks and answers contain sermon text.
