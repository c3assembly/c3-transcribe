"""Score each model against hand-checked reference clips (word error rate).

Usage:
    python accuracy.py <audio file>

Reads output/<stem>/reference/<stem>__<start>-<end>.ref.txt (made from make_reference.py drafts),
takes each model's words inside the same time window, and writes output/<stem>/<stem>.accuracy.md.

Two scores are reported:
  strict  - lowercase, punctuation removed; "fourteen" vs "14" or "gonna" vs "going to" count as errors
  fair    - Whisper's standard English normalizer (numbers, contractions, spellings) plus a few
            extras, so only real word mistakes count. Use this one to judge accuracy.
"""

import argparse
import json
import re
import sys
from pathlib import Path

import jiwer
from whisper_normalizer.english import EnglishTextNormalizer

from common import DEFAULT_OUT, norm_files, recording_dir
from compare import norm_words

_whisper_norm = EnglishTextNormalizer()
EXTRA = {"alright": "all right", "whoa": "woah", "okay": "ok", "wolf pack": "wolfpack"}


def strict(text: str) -> str:
    return " ".join(norm_words(text))


def fair(text: str) -> str:
    t = re.sub(r"\bc\s*(three|3)\b", "c3", text, flags=re.I)
    t = _whisper_norm(t)
    t = re.sub(r"\bc 3\b", "c3", t)
    for a, b in EXTRA.items():
        t = re.sub(rf"\b{a}\b", b, t)
    return " ".join(t.split())


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("audio", type=Path)
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = p.parse_args()

    stem = args.audio.stem
    ref_dir = recording_dir(args.out, stem) / "reference"
    refs = sorted(ref_dir.glob(f"{stem}__*.ref.txt"))
    if not refs:
        sys.exit(f"No {stem}__*.ref.txt files in {ref_dir}. See make_reference.py.")
    models = [json.loads(f.read_text(encoding="utf-8")) for f in norm_files(args.out, stem)]

    clips = []
    for ref_file in refs:
        m = re.search(r"__(\d+)-(\d+)\.ref\.txt$", ref_file.name)
        start, end = int(m.group(1)), int(m.group(2))
        ref = ref_file.read_text(encoding="utf-8")
        if "[DEEPGRAM:" in ref or "WHISPER:" in ref:
            sys.exit(f"{ref_file.name} still has [DEEPGRAM: ... | WHISPER: ...] markers. Resolve them first.")
        hyps = {f"{r['provider']}/{r['model']}": " ".join(w["word"] for w in r["words"] if start <= w["start"] < end)
                for r in models}
        clips.append((start, end, ref, hyps))

    fmt = lambda s: f"{s // 60}:{s % 60:02d}"
    md = [f"# Accuracy test: `{stem}`\n",
          f"{len(clips)} hand-checked clips, {sum(e - s for s, e, _, _ in clips) / 60:.1f} min of audio, "
          f"{sum(len(fair(r).split()) for _, _, r, _ in clips)} reference words.\n",
          "WER = word error rate (lower is better). **Fair WER** ignores formatting differences "
          "(numbers, contractions, \"C three\" vs \"C3\"). Strict WER counts them as errors.\n",
          "## Overall\n", "| Model | Fair WER | Strict WER | Wrong words | Missed words | Extra words |",
          "|---|---|---|---|---|---|"]
    names = list(clips[0][3].keys())
    outputs = {}
    for n in names:
        o = jiwer.process_words([fair(c[2]) for c in clips], [fair(c[3][n]) for c in clips])
        s = jiwer.wer([strict(c[2]) for c in clips], [strict(c[3][n]) for c in clips])
        outputs[n] = o
        md.append(f"| {n} | **{o.wer:.1%}** | {s:.1%} | {o.substitutions} | {o.deletions} | {o.insertions} |")

    md += ["\n## Per clip (fair WER)\n", "| Clip | " + " | ".join(names) + " |", "|---" * (len(names) + 1) + "|"]
    for s, e, ref, hyps in clips:
        md.append(f"| {fmt(s)}-{fmt(e)} | " + " | ".join(f"{jiwer.wer(fair(ref), fair(hyps[n])):.1%}" for n in names) + " |")

    md.append("\n## Each model's mistakes (reference → model output)\n")
    for n in names:
        subs, ins, dels = jiwer.collect_error_counts(outputs[n])
        items = [f"`{a}` → `{b}`" for (a, b), c in sorted(subs.items(), key=lambda x: -x[1])]
        items += [f"`{a}` → (missed)" for a in dels] + [f"(added) `{b}`" for b in ins]
        md.append(f"**{n}**: " + (", ".join(items[:40]) or "none") + "\n")

    report = recording_dir(args.out, stem) / f"{stem}.accuracy.md"
    report.write_text("\n".join(md), encoding="utf-8")
    print("\n".join(md[:12 + len(names)]))
    print(f"\nFull report: {report}")


if __name__ == "__main__":
    main()
