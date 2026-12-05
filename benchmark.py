"""Accuracy benchmark on public talks that have human-verified transcripts (TED-LIUM long-form).

Usage:
    python benchmark.py                 # default 5 talks (~70 min of audio, ~$0.45 total)
    python benchmark.py --talks 0 1 2   # pick talks by index (0-10)

Downloads each talk + its human transcript from Hugging Face (distil-whisper/tedlium-long-form,
test split) into benchmark/data/, runs Deepgram Nova-3, Whisper v3, v3 Turbo and Nemotron 3.5 (OpenRouter) on it, merges Deepgram with Nemotron and with Turbo (merge.py)
(results in benchmark/output/<talk>/, already-done runs are skipped), and writes
benchmark/output/benchmark.md with word error rates.
"""

import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import jiwer
import requests

from accuracy import fair, strict
import merge
from common import SCRIPT_DIR, data_dir

ROWS_URL = ("https://datasets-server.huggingface.co/rows?dataset=distil-whisper/tedlium-long-form"
            "&config=default&split=test&offset={i}&length=1")
DATA = SCRIPT_DIR / "benchmark" / "data"
OUT = SCRIPT_DIR / "benchmark" / "output"
RUNS = [("deepgram.nova-3", ["transcribe_deepgram.py"]),
        ("openrouter.whisper-large-v3", ["transcribe_openrouter.py", "--model", "whisper-large-v3"]),
        ("openrouter.whisper-large-v3-turbo", ["transcribe_openrouter.py", "--model", "whisper-large-v3-turbo"]),
        ("openrouter.nemotron-3.5-transcribe", ["transcribe_openrouter.py", "--model", "nvidia/nemotron-3.5-transcribe"])]
LEGACY = ["groq.whisper-large-v3", "groq.whisper-large-v3-turbo"]   # older runs, scored if their files exist
MERGES = {"combined.nova-3+nemotron-3.5": "nemotron-3.5-transcribe",   # made by merge.py, no extra API cost
          "combined.nova-3+v3-turbo": "whisper-large-v3-turbo"}
SCORED = [tag for tag, _ in RUNS] + LEGACY + list(MERGES)


def download(i: int) -> tuple[Path, str]:
    meta = requests.get(ROWS_URL.format(i=i), timeout=60).json()["rows"][0]["row"]
    name = f"ted{i:02d}_{meta['speaker_id']}"
    wav, ref = DATA / f"{name}.wav", DATA / f"{name}.ref.txt"
    if not wav.exists():
        print(f"Downloading {name}...")
        with requests.get(meta["audio"][0]["src"], stream=True, timeout=600) as r:
            r.raise_for_status()
            with open(wav, "wb") as f:
                for block in r.iter_content(1 << 20):
                    f.write(block)
    ref.write_text(meta["text"].replace("<unk>", " ").strip() + "\n", encoding="utf-8")
    return wav, name


def run_provider(tag: str, cmd: list[str], wavs: list[Path]):
    for wav in wavs:
        if (data_dir(OUT, wav.stem) / f"{wav.stem}.{tag}.norm.json").exists():
            continue
        r = subprocess.run([sys.executable, str(SCRIPT_DIR / cmd[0]), str(wav), *cmd[1:], "--out", str(OUT)],
                           capture_output=True, text=True)
        status = "ok" if r.returncode == 0 else f"FAILED: {(r.stderr or r.stdout).strip()[-300:]}"
        print(f"  {tag} {wav.stem}: {status}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--talks", type=int, nargs="+", default=[0, 2, 4, 5, 10])
    args = p.parse_args()
    DATA.mkdir(parents=True, exist_ok=True)
    OUT.mkdir(parents=True, exist_ok=True)

    talks = [download(i) for i in args.talks]
    wavs = [w for w, _ in talks]
    print(f"Transcribing ({len(RUNS)} models run in parallel)...")
    with ThreadPoolExecutor(len(RUNS)) as ex:
        list(ex.map(lambda r: run_provider(r[0], r[1], wavs), RUNS))
    print("Merging Deepgram + Nemotron, and Deepgram + Turbo...")
    for wav in wavs:
        for second in MERGES.values():
            merge.run(wav, OUT, second=second)

    rows, totals = [], {tag: {"ref": [], "hyp": [], "cost": 0.0} for tag in SCORED}
    minutes = 0.0
    for wav, name in talks:
        ref = (DATA / f"{name}.ref.txt").read_text(encoding="utf-8")
        cells, dur = [], 0.0
        for tag in SCORED:
            f = data_dir(OUT, wav.stem) / f"{wav.stem}.{tag}.norm.json"
            if not f.exists():
                cells.append("—")
                continue
            res = json.loads(f.read_text(encoding="utf-8"))
            t = totals[tag]
            t["ref"].append(ref); t["hyp"].append(res["text"]); t["cost"] += res["cost_usd"]
            dur = res["duration"]
            cells.append(f"{jiwer.wer(fair(ref), fair(res['text'])):.1%}")
        minutes += dur / 60
        rows.append(f"| {name} | {len(ref.split())} | " + " | ".join(cells) + " |")

    md = ["# Accuracy benchmark: TED talks with human-verified transcripts\n",
          f"{len(talks)} talks, {minutes:.0f} min of audio, source: TED-LIUM 3 long-form test set "
          "(distil-whisper/tedlium-long-form on Hugging Face).\n",
          "WER = share of words wrong (lower is better). Fair WER ignores formatting such as numbers, "
          "contractions and spelling variants. Strict WER only lowercases and removes punctuation.\n",
          "## Overall\n", "| Model | Fair WER | Strict WER | Wrong | Missed | Extra | Cost for these talks |",
          "|---|---|---|---|---|---|---|"]
    for tag in SCORED:
        t = totals[tag]
        if not t["ref"]:
            continue
        o = jiwer.process_words([fair(x) for x in t["ref"]], [fair(x) for x in t["hyp"]])
        s = jiwer.wer([strict(x) for x in t["ref"]], [strict(x) for x in t["hyp"]])
        md.append(f"| {tag} | **{o.wer:.1%}** | {s:.1%} | {o.substitutions} | {o.deletions} | {o.insertions} | ${t['cost']:.3f} |")
    md += ["\n## Per talk (fair WER)\n", "| Talk | Ref words | " + " | ".join(SCORED) + " |",
           "|---|---|" + "---|" * len(SCORED)] + rows

    report = OUT / "benchmark.md"
    report.write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))
    print(f"\nReport: {report}")


if __name__ == "__main__":
    main()
