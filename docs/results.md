# Results: Deepgram vs Groq Whisper

Tested 4 December 2026. Prices are the public pay-as-you-go list prices on that date.

## Recommendation

**Use Deepgram and Groq Turbo together, merged, with the AI reviewer** (`python process.py "<audio>"`). The merged transcript scored 2.2% of words wrong, better than any single model, for about $0.24 per service; Deepgram's share comes out of the $200 free credit. Details: [combining-models.md](combining-models.md).

If you have to pick one model: Turbo is as accurate as the others, the fastest, and about 6× cheaper than Deepgram. Deepgram adds speaker labels, though it found only one speaker in the service, so check this before relying on it.

## Accuracy

Accuracy was measured on 5 TED talks (70 minutes) whose transcripts were checked word by word by people.

| Model | Words wrong (fair WER) | Strict WER | Cost for these 70 min |
|---|---|---|---|
| Deepgram nova-3 | **2.4%** | 3.8% | $0.285 |
| Groq Whisper v3 | **2.5%** | 4.0% | $0.126 |
| Groq Whisper v3 Turbo | **2.6%** | 4.1% | $0.045 |
| **Merged Deepgram + Turbo** | **2.2%** | 3.7% | $0.330 |

- **WER** (word error rate) is the share of words that are wrong, missing or added. Lower is better.
- **Fair WER** doesn't count formatting differences like "14" vs "fourteen" or "gonna" vs "going to". It's the one to judge by.
- The single models are within 0.2% of each other, about 1 word in 500, which is too small to matter. The merged transcript's lead is bigger, but it was measured on only 5 talks.

Full table: [`benchmark/output/benchmark.md`](../benchmark/output/benchmark.md).

These are TED talks, not our recordings. Church audio has names, scripture and worship music that TED doesn't. To measure accuracy on our own audio, see [accuracy-testing.md](accuracy-testing.md).

## Full service: 2nd service, 47.8 minutes

| Model | Processing time | Cost for this service | Per hour of audio | Per 100 hours |
|---|---|---|---|---|
| Deepgram nova-3 | 51 s | $0.21 | $0.26 | $25.80 |
| Groq Whisper v3 | 35 s | $0.09 | $0.11 | $11.45 |
| Groq Whisper v3 Turbo | 31 s | $0.03 | $0.04 | $4.13 |

### Timestamps

All three give a start and end time for every word, so captions line up with the audio.

| Models compared | Words they agree on | Typical timing difference | Within ¼ second |
|---|---|---|---|
| Deepgram vs Turbo | 97% | 0.1 s | 90% |
| Deepgram vs Whisper v3 | 97% | 0.08 s | 93% |
| Whisper v3 vs Turbo | 99% | 0.02 s | 94% |

Full report, including every spot where the models disagree: `output/2026-18-26-2ndService/2026-18-26-2ndService.comparison.md`.

## Problems we found

| Problem | Which model | Where | Fix planned |
|---|---|---|---|
| Invents text over music or video (e.g. "I'm going to go ahead and do that") | Whisper | 6:00–6:42 | Flag sections Whisper itself marks as "probably no speech" |
| Skipped about 90 seconds of a played video | Deepgram | 5:25–6:56 | Flag any silent gap over 20 s for a person to check |
| Found only 1 speaker in a multi-speaker service | Deepgram | whole service | Check with a cleaner audio source |
| Names spelled differently (Lauren/Lorne, Nippowin/Nipowin, Tebbitt/Tebbett) | Both | throughout | C3 word list plus find-and-replace |
| Writes "C three" instead of "C3" | Deepgram | throughout | Find-and-replace |

Details and next steps: [improving-accuracy.md](improving-accuracy.md).

## Technical notes

- **Groq:** the upload limit is 25 MB on the free tier, so the script cuts audio into 5-minute pieces that overlap by 10 s, then stitches them back together on the original timeline. Groq bills at least 10 s per request.
- **Groq quirk:** Groq's sentence-level text sometimes drops apostrophes ("don choose"), while its word-level list is correct. Our scripts build all text from the word list for that reason.
- **Deepgram:** the `--keyterm` boosting option adds $0.0013/min.
- Total spent on testing so far: about $0.84 across both services.
