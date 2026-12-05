"""Compare transcripts of the same audio from different providers/models.

Usage:
    python compare.py <audio file or stem> [--reference ref.txt|ref.srt] [--out DIR]

Reads output/<stem>/data/<stem>.*.norm.json (made by transcribe_deepgram.py / transcribe_openrouter.py)
and writes output/<stem>/<stem>.comparison.md with:
  - speed and cost per model (this file, and per hour / per 100 hours of audio)
  - WER against a human-checked reference, if --reference is given
  - pairwise word disagreement between models
  - word-timestamp agreement between models (start-time differences on matched words)
  - a list of spots where the models disagree, with timestamps, for listening checks
"""

import argparse
import difflib
import itertools
import json
import re
import statistics
from pathlib import Path

import jiwer

from common import DEFAULT_OUT, PRICES_PER_HOUR, norm_files, recording_dir, ts


def norm_words(text: str) -> list[str]:
    text = text.lower().replace("-", " ").replace("—", " ")
    text = re.sub(r"[^\w\s']", " ", text)
    return [w.strip("'") for w in text.split() if w.strip("'")]


def read_reference(path: Path) -> str:
    lines = path.read_text(encoding="utf-8").splitlines()
    if path.suffix.lower() in (".srt", ".vtt"):
        lines = [l for l in lines if l.strip() and "-->" not in l and not l.strip().isdigit()
                 and l.strip() != "WEBVTT"]
    return " ".join(lines)


def timed_words(result: dict) -> list[tuple[str, float]]:
    """Normalized words with start times (a source word can split into several, e.g. hyphens)."""
    out = []
    for w in result["words"]:
        for piece in norm_words(w["word"]):
            out.append((piece, w["start"]))
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("audio", help="audio file path or its stem")
    p.add_argument("--reference", type=Path)
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    p.add_argument("--max-diffs", type=int, default=40)
    args = p.parse_args()

    stem = Path(args.audio).stem
    files = norm_files(args.out, stem)
    if not files:
        raise SystemExit(f"No transcripts for {stem} in {recording_dir(args.out, stem)}. Run the transcribe scripts first.")
    results = [json.loads(f.read_text(encoding="utf-8")) for f in files]
    name = lambda r: f"{r['provider']}/{r['model']}"
    md = [f"# Transcription comparison: `{stem}`\n",
          f"Audio length: {results[0]['duration'] / 60:.1f} min\n"]

    # --- cost & speed ---
    md.append("## Cost and speed\n")
    md.append("| Model | Processing time | Speed (x realtime) | Cost this file | $/hour audio | $/100 hours | Words | Caption lines | Speaker labels |")
    md.append("|---|---|---|---|---|---|---|---|---|")
    for r in results:
        rate = r["cost_usd"] / (r["duration"] / 3600) if r["duration"] else 0
        speakers = len({w.get("speaker") for w in r["words"] if w.get("speaker") is not None})
        md.append(f"| {name(r)} | {r['elapsed_s']:.1f}s | {r['duration'] / max(r['elapsed_s'], 0.01):.0f}x | "
                  f"${r['cost_usd']:.4f} | ${rate:.3f} | ${rate * 100:.2f} | {len(r['words'])} | "
                  f"{len(r['segments'])} | {speakers or 'no'} |")
    md.append("\nList prices used: " + ", ".join(f"{p}/{m} ${v:.3f}/hr" for (p, m), v in PRICES_PER_HOUR.items())
              + ". Processing time includes upload; Groq time also includes local ffmpeg chunking.\n")

    # --- accuracy vs reference ---
    if args.reference:
        ref = " ".join(norm_words(read_reference(args.reference)))
        md.append(f"## Accuracy vs reference (`{args.reference.name}`)\n")
        md.append("| Model | WER | Substitutions | Deletions | Insertions |")
        md.append("|---|---|---|---|---|")
        for r in results:
            o = jiwer.process_words(ref, " ".join(norm_words(r["text"])))
            md.append(f"| {name(r)} | {o.wer:.1%} | {o.substitutions} | {o.deletions} | {o.insertions} |")
        md.append("\nLower is better. WER only means something if the reference was checked by a person.\n")

    # --- pairwise agreement + timestamps ---
    md.append("## Agreement between models\n")
    md.append("Word disagreement = WER of one model measured against the other. It says how different they are, not which is right.\n")
    md.append("Timestamp agreement looks only at words both models produced, and compares when each model says the word starts.\n")
    md.append("| Pair | Word disagreement | Matched words | Median start diff | 90th pct diff | Within 0.25s |")
    md.append("|---|---|---|---|---|---|")
    diff_sections = []
    for a, b in itertools.combinations(results, 2):
        wa, wb = timed_words(a), timed_words(b)
        dis = jiwer.wer(" ".join(w for w, _ in wa), " ".join(w for w, _ in wb))
        sm = difflib.SequenceMatcher(None, [w for w, _ in wa], [w for w, _ in wb], autojunk=False)
        deltas = []
        for blk in sm.get_matching_blocks():
            for k in range(blk.size):
                deltas.append(abs(wa[blk.a + k][1] - wb[blk.b + k][1]))
        if deltas:
            deltas.sort()
            p90 = deltas[int(len(deltas) * 0.9) - 1] if len(deltas) >= 10 else deltas[-1]
            within = sum(d <= 0.25 for d in deltas) / len(deltas)
            md.append(f"| {name(a)} vs {name(b)} | {dis:.1%} | {len(deltas)} | "
                      f"{statistics.median(deltas) * 1000:.0f} ms | {p90 * 1000:.0f} ms | {within:.0%} |")

        # disagreement spots for listening
        lines = [f"### {name(a)} vs {name(b)}\n", "| Time | " + name(a) + " | " + name(b) + " |", "|---|---|---|"]
        count = 0
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "equal":
                continue
            t = wa[i1][1] if i1 < len(wa) else (wb[j1][1] if j1 < len(wb) else 0)
            lines.append(f"| {ts(t)[:-4]} | {' '.join(w for w, _ in wa[i1:i2]) or '—'} | "
                         f"{' '.join(w for w, _ in wb[j1:j2]) or '—'} |")
            count += 1
            if count >= args.max_diffs:
                lines.append(f"| … | (more differences not shown, use --max-diffs) | |")
                break
        diff_sections.append("\n".join(lines) + "\n")

    md.append("\n## Where they disagree (listen to these timestamps to judge)\n")
    md.extend(diff_sections)

    report = recording_dir(args.out, stem) / f"{stem}.comparison.md"
    report.write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md[:30]))
    print(f"\nFull report: {report}")


if __name__ == "__main__":
    main()
