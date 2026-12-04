"""Transcribe an audio file with Deepgram's pre-recorded API (word + caption timestamps).

Usage:
    python transcribe_deepgram.py <audio file> [--model nova-3] [--keyterm "C3"] [--out DIR]

Needs DEEPGRAM_API_KEY in the environment or in .env next to this script.
"""

import argparse
import sys
import time
from pathlib import Path

import requests

from common import DEFAULT_OUT, PRICES_PER_HOUR, load_key, to_mono_flac, write_outputs

API_URL = "https://api.deepgram.com/v1/listen"
MAX_CAPTION_SECONDS = 6.0
MAX_CAPTION_CHARS = 84


def caption_segments(utterances: list[dict]) -> list[dict]:
    """Split each utterance into caption-sized chunks using word timings."""
    segs = []

    def flush(chunk, spk):
        text = " ".join(x.get("punctuated_word", x["word"]) for x in chunk)
        segs.append({"start": chunk[0]["start"], "end": chunk[-1]["end"], "speaker": spk, "text": text})

    for utt in utterances:
        chunk = []
        for w in utt["words"]:
            chunk.append(w)
            text = " ".join(x.get("punctuated_word", x["word"]) for x in chunk)
            too_long = (w["end"] - chunk[0]["start"] > MAX_CAPTION_SECONDS) or len(text) > MAX_CAPTION_CHARS
            sentence_end = text.endswith((".", "?", "!")) and len(text) > 40
            if too_long or sentence_end:
                flush(chunk, utt.get("speaker"))
                chunk = []
        if chunk:
            flush(chunk, utt.get("speaker"))
    return segs


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("audio", type=Path)
    p.add_argument("--model", default="nova-3")
    p.add_argument("--keyterm", action="append", default=[], help="term to boost, repeatable (nova-3, extra cost)")
    p.add_argument("--no-diarize", action="store_true")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = p.parse_args()

    if not args.audio.exists():
        sys.exit(f"File not found: {args.audio}")
    key = load_key("DEEPGRAM_API_KEY")

    params = {
        "model": args.model,
        "smart_format": "true",
        "punctuate": "true",
        "paragraphs": "true",
        "utterances": "true",
        "diarize": "false" if args.no_diarize else "true",
        "language": "en",
    }
    if args.keyterm:
        params["keyterm"] = args.keyterm

    upload = to_mono_flac(args.audio)
    print(f"Uploading {upload.stat().st_size / 1e6:.1f} MB FLAC to Deepgram ({args.model})...")
    t0 = time.time()
    try:
        with open(upload, "rb") as f:
            r = requests.post(API_URL, params=params, data=f,
                              headers={"Authorization": f"Token {key}", "Content-Type": "audio/flac"},
                              timeout=1800)
    finally:
        upload.unlink(missing_ok=True)
    elapsed = time.time() - t0
    if r.status_code != 200:
        sys.exit(f"Deepgram error {r.status_code}: {r.text}")
    data = r.json()

    alt = data["results"]["channels"][0]["alternatives"][0]
    duration = data["metadata"]["duration"]
    price_key = ("deepgram", args.model + ("+keyterm" if args.keyterm else ""))
    rate = PRICES_PER_HOUR.get(price_key)

    result = {
        "provider": "deepgram",
        "model": args.model,
        "audio": str(args.audio),
        "duration": duration,
        "elapsed_s": elapsed,
        "cost_usd": duration / 3600 * rate if rate else 0.0,
        "request_ids": [data["metadata"].get("request_id")],
        "text": alt.get("paragraphs", {}).get("transcript") or alt["transcript"],
        "segments": caption_segments(data["results"].get("utterances", [])),
        "words": [{"word": w.get("punctuated_word", w["word"]), "start": w["start"], "end": w["end"],
                   "speaker": w.get("speaker")} for w in alt["words"]],
    }
    write_outputs(result, args.audio, args.out, data)


if __name__ == "__main__":
    main()
