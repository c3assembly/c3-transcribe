"""Transcribe an audio file with Whisper through OpenRouter (segment + word timestamps).

Usage:
    python transcribe_openrouter.py <audio file> [--model whisper-large-v3-turbo|whisper-large-v3|<vendor/model>]
                                    [--keyterm "C3"] [--out DIR]

--model takes any OpenRouter speech-to-text slug that returns word timestamps
(e.g. nvidia/nemotron-3.5-transcribe). Bare Whisper names mean openai/<name>.
Output files are named openrouter.<model name without vendor>.

Needs OPENROUTER_API_KEY in the environment or in .env next to this script.
Same Whisper models as transcribe_groq.py, reached through OpenRouter, which picks the provider
(DeepInfra, Groq, Prime Intellect...). OpenRouter caps uploads at 25 MB and gives each request
60 s, so long audio is split into overlapping 5-minute chunks; timestamps are shifted back to the
original timeline and the overlap is de-duplicated at its midpoint. Up to PARALLEL (4) chunks are sent
at once, which only shortens the wait: the chunks, the results and the cost are the same.
"""

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from common import (DEFAULT_OUT, PRICES_PER_HOUR, audio_duration, captions_from_words, data_dir, load_key,
                    to_mono_flac, write_outputs)
from transcribe_groq import CHUNK_SECONDS, OVERLAP_SECONDS, merge_chunks

API_URL = "https://openrouter.ai/api/v1/audio/transcriptions"
PARALLEL = 4   # chunks in flight at once; rate limits (429) are retried as before


def transcribe_chunk(key: str, path: Path, model: str, prompt: str | None) -> dict:
    data = [("model", model if "/" in model else f"openai/{model}"), ("response_format", "verbose_json"), ("language", "en"),
            ("temperature", "0"), ("timestamp_granularities[]", "segment"), ("timestamp_granularities[]", "word")]
    if prompt:
        data.append(("prompt", prompt))
    for attempt in range(6):
        try:
            with open(path, "rb") as f:
                r = requests.post(API_URL, headers={"Authorization": f"Bearer {key}"}, data=data,
                                  files={"file": (path.name, f, "audio/flac")}, timeout=600)
        except (requests.ConnectionError, requests.Timeout) as e:
            wait = 2 ** attempt * 5
            print(f"  connection problem ({type(e).__name__}), retrying in {wait}s...")
            time.sleep(wait)
            continue
        if r.status_code in (408, 429) or r.status_code >= 500:
            wait = float(r.headers.get("retry-after", 2 ** attempt * 5))
            print(f"  OpenRouter {r.status_code}, retrying in {wait:.0f}s...")
            time.sleep(wait)
            continue
        if r.status_code == 402:
            sys.exit("OpenRouter 402: out of credits. Add credits at https://openrouter.ai/settings/credits")
        if r.status_code != 200:
            sys.exit(f"OpenRouter error {r.status_code}: {r.text}")
        body = r.json()
        if not body.get("words"):
            sys.exit(f"OpenRouter returned no word timestamps (provider may not support them): {r.text[:500]}")
        body["generation_id"] = r.headers.get("x-generation-id")
        return body
    sys.exit("OpenRouter: too many retries")


def transcribe_chunks(key: str, audio: Path, model: str, prompt: str | None, starts: list[float],
                      total: float) -> tuple[list[dict], float]:
    """Send the chunks PARALLEL at a time. Same chunks, same requests, same cost; only the waiting overlaps.

    Returns the responses in timeline order (as merge_chunks expects) and the total cost. If any chunk
    fails, the error stops the run as before, and chunks not yet started are cancelled.
    """
    def one(i: int, start: float) -> tuple[dict, float]:
        length = min(CHUNK_SECONDS + OVERLAP_SECONDS, total - start)
        chunk = to_mono_flac(audio, start=start, length=length)   # a unique temp file per chunk
        print(f"Chunk {i + 1}/{len(starts)}: {start:.0f}s-{start + length:.0f}s "
              f"({chunk.stat().st_size / 1e6:.1f} MB) -> OpenRouter {model}", flush=True)
        try:
            data = transcribe_chunk(key, chunk, model, prompt)
        finally:
            chunk.unlink(missing_ok=True)
        # OpenRouter reports the real charge; fall back to the list price if it doesn't
        usage = data.get("usage") or {}
        cost = usage["cost"] if usage.get("cost") is not None else \
            length / 3600 * PRICES_PER_HOUR.get(("openrouter", model), 0.0)
        return {"offset": start, "response": data}, cost

    with ThreadPoolExecutor(PARALLEL) as ex:
        futures = [ex.submit(one, i, start) for i, start in enumerate(starts)]
        try:
            done = [f.result() for f in futures]   # in submission order = timeline order
        except BaseException:
            for f in futures:
                f.cancel()
            raise
    return [raw for raw, _ in done], sum(c for _, c in done)


def build_result(raws, audio, model, total, elapsed, cost) -> dict:
    words = merge_chunks(raws)
    return {
        "provider": "openrouter",
        "model": model.rsplit("/", 1)[-1],
        "audio": str(audio),
        "duration": total,
        "elapsed_s": elapsed,
        "cost_usd": cost,
        "request_ids": [r["response"].get("generation_id") for r in raws],
        "text": " ".join(w["word"] for w in words),
        "segments": captions_from_words(words),
        "words": words,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("audio", type=Path)
    p.add_argument("--model", default="whisper-large-v3-turbo", help="Whisper name or any OpenRouter STT slug")
    p.add_argument("--keyterm", action="append", default=[], help="terms passed to Whisper as a prompt")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    p.add_argument("--rebuild", action="store_true",
                   help="re-make txt/srt/norm.json from the saved raw.json without calling OpenRouter again")
    args = p.parse_args()

    if not args.audio.exists():
        sys.exit(f"File not found: {args.audio}")

    if args.rebuild:
        base = data_dir(args.out, args.audio.stem) / f"{args.audio.stem}.openrouter.{args.model.rsplit('/', 1)[-1]}"
        raws = json.loads(Path(f"{base}.raw.json").read_text(encoding="utf-8"))
        old = json.loads(Path(f"{base}.norm.json").read_text(encoding="utf-8"))
        result = build_result(raws, args.audio, args.model, old["duration"], old["elapsed_s"], old["cost_usd"])
        write_outputs(result, args.audio, args.out, raws)
        return

    key = load_key("OPENROUTER_API_KEY")
    prompt = ", ".join(args.keyterm) if args.keyterm else None
    total = audio_duration(args.audio)

    # chunk start times; each chunk is CHUNK_SECONDS + OVERLAP long (except the last)
    starts = [0.0]
    while starts[-1] + CHUNK_SECONDS < total:
        starts.append(starts[-1] + CHUNK_SECONDS)

    t0 = time.time()
    raws, cost = transcribe_chunks(key, args.audio, args.model, prompt, starts, total)
    result = build_result(raws, args.audio, args.model, total, time.time() - t0, cost)
    write_outputs(result, args.audio, args.out, raws)


if __name__ == "__main__":
    main()
