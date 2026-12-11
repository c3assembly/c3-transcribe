"""Trim the dead air at the start and end of a recording, using the merged transcript's word times.

Usage:
    python trim.py <audio> [--source <original>] [--out output]

<audio> is the file process.py transcribed (its name decides which transcript is used).
--source is the better-quality original to cut the episode audio from (default: <audio>).

What it cuts: everything before the first stretch of steady speech and after the last one,
keeping a short pad. A few stray words in the noise before the service starts don't count as
the start. Songs with lyrics count as speech, so worship sets are NOT removed (that's a later step).

Writes into output/<stem>/:
    <stem>.trim.txt         where it cut and how much, in plain words
    <stem>.trimmed.mp3      the trimmed audio (stereo 96k MP3, fine for listening and editing)
    <stem>.trimmed.srt      captions shifted to line up with the trimmed audio
    <stem>.trimmed.reviewed.srt   the same from the AI-reviewed transcript, once there is one
When there is nothing to cut, only trim.txt is written (saying so): the full recording is the trimmed version.
Free: no API calls, just ffmpeg.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

from common import DEFAULT_OUT, build_srt, captions_from_words, data_dir, recording_dir, ts

PAD_BEFORE, PAD_AFTER = 1.0, 2.0  # seconds of air kept around the speech
RUN_WORDS, MAX_GAP = 15, 5.0  # "steady speech" = at least 15 words, no silence over 5 s between them
MIN_CONF = 0.6
MIN_CUT = 3.0  # don't bother cutting less than this


def speech_bounds(words: list[dict]) -> tuple[float, float] | None:
    """Start of the first and end of the last stretch of steady, confident speech."""
    good = [w for w in words if w.get("confidence", 1.0) >= MIN_CONF]
    runs, run = [], []
    for w in good:
        if run and w["start"] - run[-1]["end"] > MAX_GAP:
            runs.append(run)
            run = []
        run.append(w)
    runs.append(run)
    steady = [r for r in runs if len(r) >= RUN_WORDS]
    if not steady:
        return None
    return steady[0][0]["start"], steady[-1][-1]["end"]


def plan(words: list[dict], duration: float) -> tuple[float, float]:
    """(start, end) of the part to keep."""
    bounds = speech_bounds(words)
    if bounds is None:
        return 0.0, duration
    start = max(0.0, bounds[0] - PAD_BEFORE)
    end = min(duration, bounds[1] + PAD_AFTER)
    if start < MIN_CUT:
        start = 0.0
    if duration - end < MIN_CUT:
        end = duration
    return start, end


def shifted_words(words: list[dict], start: float, end: float) -> list[dict]:
    return [{**w, "start": round(w["start"] - start, 3), "end": round(min(w["end"], end) - start, 3)}
            for w in words if w["start"] >= start and w["start"] < end]


def run(audio: Path, out: Path, source: Path | None = None) -> Path:
    stem = audio.stem
    merged = sorted(data_dir(out, stem).glob(f"{stem}.combined.*.norm.json"))
    if not merged:
        sys.exit(f"No merged transcript for {stem}. Run process.py first.")
    data = json.loads(merged[0].read_text(encoding="utf-8"))
    words, duration = data["words"], float(data["duration"])
    start, end = plan(words, duration)

    folder = recording_dir(out, stem)
    cut_start, cut_end = start, duration - end
    summary = [f"Trim for {stem}",
               f"Keep {ts(start)[:-4]} to {ts(end)[:-4]} ({(end - start) / 60:.1f} of {duration / 60:.1f} min).",
               f"Cut {cut_start:.0f} s from the start and {cut_end:.0f} s from the end."]
    if not cut_start and not cut_end:
        summary.append("Speech runs from the very start to the very end, so nothing was cut and no trimmed "
                       "copy was made: the full recording and its captions are already the trimmed version.")
        (folder / f"{stem}.trim.txt").write_text("\n".join(summary) + "\n", encoding="utf-8")
        print("\n".join(summary))
        return folder
    summary.append("Only dead air is cut: songs with lyrics count as speech and are kept.")
    (folder / f"{stem}.trim.txt").write_text("\n".join(summary) + "\n", encoding="utf-8")

    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.3f}", "-to", f"{end:.3f}",
                    "-i", str(source or audio), "-map", "0:a:0", "-ac", "2", "-ar", "44100", "-b:a", "96k",
                    str(folder / f"{stem}.trimmed.mp3")], check=True, capture_output=True)
    captions = captions_from_words(shifted_words(words, start, end))
    (folder / f"{stem}.trimmed.srt").write_text(build_srt(captions), encoding="utf-8")
    reviewed_captions(out, stem)
    print("\n".join(summary))
    return folder


def reviewed_captions(out: Path, stem: str) -> Path | None:
    """Reviewed captions lined up with the trimmed audio. Needs both trim.py and the review to have run.

    The cut is worked out from the merged transcript (as in run), so it matches the trimmed audio exactly.
    """
    folder, data = recording_dir(out, stem), data_dir(out, stem)
    merged = sorted(data.glob(f"{stem}.combined.*.norm.json"))
    reviewed = sorted(data.glob(f"{stem}.reviewed.*.norm.json"))
    if not (merged and reviewed and (folder / f"{stem}.trim.txt").exists()):
        return None
    m = json.loads(merged[0].read_text(encoding="utf-8"))
    duration = float(m["duration"])
    start, end = plan(m["words"], duration)
    if start == 0 and end == duration:   # nothing was cut, so there is no trimmed audio to match
        return None
    words = json.loads(reviewed[0].read_text(encoding="utf-8"))["words"]
    path = folder / f"{stem}.trimmed.reviewed.srt"
    path.write_text(build_srt(captions_from_words(shifted_words(words, start, end))), encoding="utf-8")
    return path


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("audio", type=Path)
    p.add_argument("--source", type=Path, help="better-quality original to cut from (default: the audio)")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = p.parse_args()
    run(args.audio, args.out, args.source)


if __name__ == "__main__":
    main()
