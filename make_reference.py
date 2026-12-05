"""Cut short test clips and draft reference transcripts for a hand-checked accuracy test.

Usage:
    python make_reference.py <audio file> 1:30-3:30 11:00-13:00 30:00-32:00

For each clip this writes, in output/<stem>/reference/:
    <stem>__<start>-<end>.mp3        the audio to listen to
    <stem>__<start>-<end>.draft.txt  a starting transcript

The draft is lowercase words with every spot where Deepgram and Whisper disagree marked like
    [DEEPGRAM: lauren | WHISPER: lorne]
Listen to the clip, fix the text so it is exactly what was said (including words both models
got wrong), remove every [ ... ] marker, and save it as <stem>__<start>-<end>.ref.txt.
Then run: python accuracy.py <audio file>
"""

import argparse
import difflib
import json
import subprocess
import sys
from pathlib import Path

from common import DEFAULT_OUT, data_dir, recording_dir
from compare import norm_words


def parse_time(t: str) -> int:
    secs = 0
    for part in t.split(":"):
        secs = secs * 60 + int(part)
    return secs


def window_words(result: dict, start: float, end: float) -> list[str]:
    out = []
    for w in result["words"]:
        if start <= w["start"] < end:
            out.extend(norm_words(w["word"]))
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("audio", type=Path)
    p.add_argument("clips", nargs="+", help="time ranges like 1:30-3:30 (min:sec)")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = p.parse_args()

    stem = args.audio.stem
    try:
        dg = json.loads((data_dir(args.out, stem) / f"{stem}.deepgram.nova-3.norm.json").read_text(encoding="utf-8"))
        wh_file = next((f for f in (data_dir(args.out, stem) / f"{stem}.{p}.whisper-large-v3.norm.json"
                                    for p in ("openrouter", "groq")) if f.exists()),
                       data_dir(args.out, stem) / f"{stem}.openrouter.whisper-large-v3.norm.json")
        wh = json.loads(wh_file.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        sys.exit(f"Missing transcript ({e.filename}). Run the Deepgram and Whisper v3 (OpenRouter) scripts first.")

    ref_dir = recording_dir(args.out, stem) / "reference"
    ref_dir.mkdir(parents=True, exist_ok=True)
    for clip in args.clips:
        a, b = (parse_time(x) for x in clip.split("-"))
        base = ref_dir / f"{stem}__{a:05d}-{b:05d}"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", str(a), "-t", str(b - a), "-i", str(args.audio),
                        "-ac", "1", "-b:a", "128k", f"{base}.mp3"], check=True)

        wa, wb = window_words(dg, a, b), window_words(wh, a, b)
        parts, marks = [], 0
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, wa, wb, autojunk=False).get_opcodes():
            if tag == "equal":
                parts.append(" ".join(wa[i1:i2]))
            else:
                parts.append(f"[DEEPGRAM: {' '.join(wa[i1:i2]) or '(nothing)'} | "
                             f"WHISPER: {' '.join(wb[j1:j2]) or '(nothing)'}]")
                marks += 1
        Path(f"{base}.draft.txt").write_text(" ".join(parts) + "\n", encoding="utf-8")
        print(f"{clip}: {base.name}.mp3 + .draft.txt ({len(wa)} words, {marks} disagreements to resolve)")


if __name__ == "__main__":
    main()
