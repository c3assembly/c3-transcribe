"""Do everything for one recording: transcribe with Deepgram and Nemotron 3.5 (via OpenRouter), merge, then AI review.

Usage:
    python process.py <audio file> [--no-review] [--redo]

Steps:
  1. Deepgram nova-3 and Nemotron 3.5 (via OpenRouter) transcribe the file at the same time (~1 min for a service).
  2. merge.py combines them and lists the unsure spots (free).
  3. review.py has Claude settle what it can and writes the listening list (about $0.30 per service).
     Skipped with a message if there's no Claude sign-in yet; the merged transcript is still usable.

Steps already done are skipped, so running it again (or a retry after an error) never pays twice.
Use --redo to transcribe again anyway.

Results: output/<stem>/  ->  start with <stem>.review.md, captions in <stem>.reviewed.*.srt
(or <stem>.combined.nova-3+nemotron-3.5.srt if the review was skipped).
Exit code 0 = transcripts ready (even if the review was skipped), 1 = transcription failed.
"""

import argparse
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import merge
import review
from common import DEFAULT_OUT, SCRIPT_DIR, data_dir, timed

TRANSCRIBE = [("deepgram.nova-3", ["transcribe_deepgram.py"]),
              (f"openrouter.{merge.SECOND}", ["transcribe_openrouter.py", "--model", f"nvidia/{merge.SECOND}"])]


def transcribe(audio: Path, out: Path, tag: str, cmd: list[str], redo: bool) -> tuple[str, bool, str]:
    if not redo and (data_dir(out, audio.stem) / f"{audio.stem}.{tag}.norm.json").exists():
        return tag, True, "already done"
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, str(SCRIPT_DIR / cmd[0]), str(audio), *cmd[1:], "--out", str(out)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    tail = (r.stdout + r.stderr).strip().splitlines()
    return tag, r.returncode == 0, (tail[-1] if tail else "") + f" [{time.monotonic() - t0:.1f} s]"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("audio", type=Path)
    p.add_argument("--no-review", action="store_true", help="stop after merging (no Claude call)")
    p.add_argument("--redo", action="store_true", help="transcribe again even if transcripts exist")
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = p.parse_args()
    if not args.audio.exists():
        sys.exit(f"File not found: {args.audio}")

    print(f"1/3 Transcribing {args.audio.name} with Deepgram and Nemotron 3.5 (OpenRouter)...")
    with ThreadPoolExecutor(len(TRANSCRIBE)) as ex:
        results = list(ex.map(lambda t: transcribe(args.audio, args.out, t[0], t[1], args.redo), TRANSCRIBE))
    for tag, ok, msg in results:
        print(f"    {tag}: {'ok' if ok else 'FAILED'} ({msg})")
    if not all(ok for _, ok, _ in results):
        sys.exit("Transcription failed. Fix the error above and run again; finished parts are kept.")

    print("2/3 Merging...")
    with timed("merge"):
        merge.run(args.audio, args.out)

    if args.no_review:
        print("3/3 Review skipped (--no-review).")
        return
    print("3/3 AI review...")
    try:
        review.run(args.audio, args.out)
    except (SystemExit, Exception) as e:  # the transcripts are done either way; don't fail the recording
        print(f"    Review skipped. {e} The merged transcript is ready; run review.py later.")


if __name__ == "__main__":
    main()
