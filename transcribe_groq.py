"""Transcribe an audio file with Groq Whisper (segment + word timestamps).

Usage:
    python transcribe_groq.py <audio file> [--model whisper-large-v3|whisper-large-v3-turbo]
                              [--keyterm "C3"] [--out DIR]

Needs GROQ_API_KEY in the environment or in .env next to this script.
Groq caps uploads at 25 MB (free tier), so long audio is split into overlapping
chunks; timestamps are shifted back to the original timeline and the overlap is
de-duplicated at its midpoint.
"""

import argparse
import json
import sys
import time
from pathlib import Path

import requests

from common import (DEFAULT_OUT, PRICES_PER_HOUR, audio_duration, captions_from_words, data_dir, load_key,
                    to_mono_flac, write_outputs)

API_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
CHUNK_SECONDS = 300   # 5 min of 16 kHz mono FLAC is ~10 MB, well under the 25 MB cap
OVERLAP_SECONDS = 10
MIN_BILLED_SECONDS = 10


def transcribe_chunk(key: str, path: Path, model: str, prompt: str | None) -> dict:
    data = [("model", model), ("response_format", "verbose_json"), ("language", "en"), ("temperature", "0"),
            ("timestamp_granularities[]", "segment"), ("timestamp_granularities[]", "word")]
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
        if r.status_code == 429 or r.status_code >= 500:
            wait = float(r.headers.get("retry-after", 2 ** attempt * 5))
            print(f"  Groq {r.status_code}, retrying in {wait:.0f}s...")
            time.sleep(wait)
            continue
        if r.status_code != 200:
            sys.exit(f"Groq error {r.status_code}: {r.text}")
        return r.json()
    sys.exit("Groq: too many retries")


def merge_chunks(raws: list[dict]) -> list[dict]:
    """Shift each chunk's words onto the full timeline; split overlaps at their midpoint.

    Uses Groq's word list, not its segment text: the segment text sometimes drops
    contractions and punctuation ("don choose") while the words are correct ("don't choose,").
    """
    words = []
    offsets = [r["offset"] for r in raws]
    for i, r in enumerate(raws):
        lo = offsets[i] + OVERLAP_SECONDS / 2 if i > 0 else 0.0
        hi = offsets[i + 1] + OVERLAP_SECONDS / 2 if i + 1 < len(offsets) else float("inf")
        for w in r["response"].get("words", []):
            start = w["start"] + offsets[i]
            if lo <= start < hi and w["word"].strip():
                words.append({"word": w["word"].strip(), "start": start, "end": w["end"] + offsets[i]})
    return words


def build_result(raws, audio, model, total, elapsed, billed) -> dict:
    words = merge_chunks(raws)
    return {
        "provider": "groq",
        "model": model,
        "audio": str(audio),
        "duration": total,
        "elapsed_s": elapsed,
        "cost_usd": billed / 3600 * PRICES_PER_HOUR[("groq", model)],
        "request_ids": [r["response"].get("x_groq", {}).get("id") for r in raws],
        "text": " ".join(w["word"] for w in words),
        "segments": captions_from_words(words),
        "words": words,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("audio", type=Path)
    p.add_argument("--model", default="whisper-large-v3", choices=["whisper-large-v3", "whisper-large-v3-turbo"])
    p.add_argument("--keyterm", action="append", default=[], help="terms passed to Whisper as a prompt")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    p.add_argument("--rebuild", action="store_true",
                   help="re-make txt/srt/norm.json from the saved raw.json without calling Groq again")
    args = p.parse_args()

    if not args.audio.exists():
        sys.exit(f"File not found: {args.audio}")

    if args.rebuild:
        base = data_dir(args.out, args.audio.stem) / f"{args.audio.stem}.groq.{args.model}"
        raws = json.loads(Path(f"{base}.raw.json").read_text(encoding="utf-8"))
        old = json.loads(Path(f"{base}.norm.json").read_text(encoding="utf-8"))
        result = build_result(raws, args.audio, args.model, old["duration"], old["elapsed_s"],
                              old["cost_usd"] * 3600 / PRICES_PER_HOUR[("groq", args.model)])
        write_outputs(result, args.audio, args.out, raws)
        return

    key = load_key("GROQ_API_KEY")
    prompt = ", ".join(args.keyterm) if args.keyterm else None
    total = audio_duration(args.audio)

    # chunk start times; each chunk is CHUNK_SECONDS + OVERLAP long (except the last)
    starts = [0.0]
    while starts[-1] + CHUNK_SECONDS < total:
        starts.append(starts[-1] + CHUNK_SECONDS)

    raws, billed = [], 0.0
    t0 = time.time()
    for i, start in enumerate(starts):
        length = min(CHUNK_SECONDS + OVERLAP_SECONDS, total - start)
        chunk = to_mono_flac(args.audio, start=start, length=length)
        print(f"Chunk {i + 1}/{len(starts)}: {start:.0f}s-{start + length:.0f}s "
              f"({chunk.stat().st_size / 1e6:.1f} MB) -> Groq {args.model}")
        try:
            data = transcribe_chunk(key, chunk, args.model, prompt)
        finally:
            chunk.unlink(missing_ok=True)
        raws.append({"offset": start, "response": data})
        billed += max(length, MIN_BILLED_SECONDS)

    result = build_result(raws, args.audio, args.model, total, time.time() - t0, billed)
    write_outputs(result, args.audio, args.out, raws)


if __name__ == "__main__":
    main()
