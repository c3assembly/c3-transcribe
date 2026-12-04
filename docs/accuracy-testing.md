# Measuring accuracy

There are two ways to test accuracy. Neither costs anything once the transcripts exist.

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

This step needs the Deepgram and Groq Whisper v3 transcripts to exist already.

For each clip, it creates two files in `output/<recording>/reference/`:
- `<recording>__00320-00440.mp3`: the audio to listen to
- `<recording>__00320-00440.draft.txt`: a starting transcript

Three clips are already cut for the 2nd service: 5:20–7:20, 11:00–13:00 and 30:00–32:00.

### Step 2: correct the draft

The draft is lowercase with no punctuation, which is fine because punctuation isn't scored. Wherever the two models heard different things, the draft shows both:

```
and pastor [DEEPGRAM: lauren | WHISPER: lorne] said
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

The script refuses to run while any `.ref.txt` still contains a `[DEEPGRAM: ... | WHISPER: ...]` marker.

## Reading the scores

- **Fair WER** is the one to judge by. It ignores formatting differences like "C three" vs "C3", "14" vs "fourteen", and "okay" vs "ok".
- **Strict WER** counts those differences as errors. It's useful for seeing how much cleanup a transcript needs before publishing.
- Under 5% fair WER reads as near-perfect. 5–10% is usable with light editing. Over 15% means something is wrong, such as poor audio, music or the wrong language setting.
- With only 6 minutes of clips, a gap of 1–2% between models is within noise. Look at the list of mistakes, not just the number.
