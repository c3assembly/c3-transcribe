# Results: speech-to-text models compared

First tested 4 December 2026 (Deepgram, Groq Whisper). Re-tested 5 December 2026 after moving from Groq to OpenRouter, adding NVIDIA Nemotron 3.5. Prices are the public pay-as-you-go list prices on those dates.

## Recommendation (5 December 2026)

**Use Deepgram and Nemotron 3.5 together, merged** (`python process.py "<audio>"`). It is as accurate as Deepgram + Whisper Turbo (2.3% of words wrong) but flags about 40% fewer unsure spots, so there's less to listen to. It costs about 5¢ more per hour of audio than Turbo.

**Why not Whisper any more:** we can't pay for Groq, so Whisper now goes through OpenRouter. OpenRouter sends it to its cheapest host (DeepInfra), and that copy of Whisper scored clearly worse than Groq's: 3.4% vs 2.6% for Turbo. Nemotron, also through OpenRouter, scored better than every model we've tried.

**Later, when Deepgram's $200 credit runs out:** Nemotron alone (2.2%) beats today's merged pipeline at about a fifth of the cost. Switching needs work first: Nemotron gives no per-word confidence, which the merge uses to pick spots to flag. Its speaker labels haven't been tested.

## Accuracy

Accuracy was measured on 5 TED talks (66 minutes) whose transcripts were checked word by word by people.

### 5 December 2026: OpenRouter models

| Model | Words wrong (fair WER) | Strict WER | Cost for these 66 min | Per hour of audio |
|---|---|---|---|---|
| **Nemotron 3.5** (`nvidia/nemotron-3.5-transcribe`) | **2.2%** | 3.2% | $0.068 | ~$0.06 |
| Whisper v3 (via OpenRouter → DeepInfra) | 3.2% | 4.6% | $0.048 | ~$0.04 |
| Whisper v3 Turbo (via OpenRouter → DeepInfra) | 3.4% | 4.7% | $0.021 | ~$0.02 |

The same Whisper models scored 2.5% / 2.6% on Groq (table below). It's the same model with a different host, and the DeepInfra copy drops more words and adds more stray ones.

| Merged pair | Words wrong | Unsure spots flagged (5 talks) |
|---|---|---|
| Deepgram + Whisper Turbo (OpenRouter) | 2.28% | 222 |
| **Deepgram + Nemotron 3.5** | **2.28%** | **128** |

Nemotron returns a time for every word but no per-word confidence score. In the merge that's fine, because Deepgram supplies the confidence.

### 4 December 2026: Deepgram and Groq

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

- **OpenRouter:** one key reaches many speech-to-text models (`transcribe_openrouter.py --model <vendor/name>`). Uploads are capped at 25 MB and 60 s of processing per request, so the script cuts audio into 5-minute pieces that overlap by 10 s, then stitches them back together on the original timeline. OpenRouter reports the real charge for each request, and the script records it. You can't choose the provider for transcription: OpenRouter picks it (DeepInfra for Whisper, PrimeIntellect for Nemotron on 5 Dec).
- **Groq (no longer used):** same 5-minute chunking. Groq bills at least 10 s per request.
- **Groq quirk:** Groq's sentence-level text sometimes drops apostrophes ("don choose"), while its word-level list is correct. Our scripts build all text from the word list for that reason.
- **Deepgram:** the `--keyterm` boosting option adds $0.0013/min.
- Total spent on testing so far: about $0.84 across both services, plus about $0.14 of OpenRouter credit for the 5 December benchmark.
