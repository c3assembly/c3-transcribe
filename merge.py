"""Combine Deepgram and a second engine's transcript of the same recording into one, and list the unsure spots.

The second engine is Nemotron 3.5 (via OpenRouter) since 2026-12-05; before that it was Whisper Turbo.
In the code and in flags.json it is still called "whisper" (field names kept so older files still load).

Usage:
    python merge.py <audio file> [--second nemotron-3.5-transcribe|whisper-large-v3-turbo|whisper-large-v3]
                    [--min-confidence 0.8]

Needs both transcripts first (transcribe_deepgram.py and transcribe_openrouter.py; older Groq
transcripts from transcribe_groq.py are used if there's no OpenRouter one). Costs nothing.

How the two are combined:
  - Deepgram is the main transcript (it has speaker labels and a confidence score for every word).
  - Where the two models heard different words, Deepgram's version is kept unless Deepgram's own
    confidence is below --min-confidence; then Whisper's version is used.
    On the TED benchmark this took Deepgram from 2.65% to 2.51% words wrong.
  - Where Deepgram has no words for a while but Whisper does (Deepgram skipped part of the audio),
    Whisper's words fill the gap. They are always flagged, because Whisper sometimes invents text over music.
  - Disagreements that are only formatting ("14" vs "fourteen", "okay" vs "ok") are ignored.

Writes, in output/<stem>/:
    <stem>.combined.nova-3+<short name>.txt / .srt   the merged transcript (e.g. nova-3+nemotron-3.5)
    data/<stem>.combined.nova-3+<short name>.norm.json
    data/<stem>.flags.json                        every unsure spot, read by review.py
"""

import argparse
import difflib
import json
import sys
from pathlib import Path

from accuracy import fair
from common import DEFAULT_OUT, captions_from_words, data_dir, keep_in_order, write_outputs
from compare import norm_words

GAP_FILL_MIN_WORDS = 4      # Whisper-only words are used if there are at least this many...
GAP_FILL_MIN_SECONDS = 3.0  # ...or they span at least this long (otherwise they're usually stray extras)
SILENT_GAP_SECONDS = 20.0   # no words at all for this long gets flagged (music, video, or missed speech)


def load(stem: str, out: Path, tag: str) -> tuple[dict, object]:
    d = data_dir(out, stem)
    try:
        norm = json.loads((d / f"{stem}.{tag}.norm.json").read_text(encoding="utf-8"))
        raw = json.loads((d / f"{stem}.{tag}.raw.json").read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        sys.exit(f"Missing {Path(e.filename).name}. Transcribe with both Deepgram and Whisper (OpenRouter) first.")
    return norm, raw


def key(word: str) -> str:
    return "".join(norm_words(word))


def text(words: list[dict]) -> str:
    return " ".join(w["word"] for w in words)


def merge(dg: dict, dg_raw: dict, wh: dict, wh_raw: list, min_conf: float) -> tuple[list[dict], list[dict]]:
    """Returns (merged words, flags). Each flag points at the merged words [w0, w1) it covers."""
    dg_words = [dict(w, confidence=c["confidence"]) for w, c in
                zip(dg["words"], dg_raw["results"]["channels"][0]["alternatives"][0]["words"])]
    wh_words = wh["words"]
    segs = [(c["offset"] + s["start"], c["offset"] + s["end"], s) for c in wh_raw
            for s in c["response"].get("segments") or []]

    def whisper_seg_info(t: float) -> dict:
        for a, b, s in segs:
            if a <= t < b:
                # not every provider behind OpenRouter returns these, so keep only the ones present
                return {k: round(s[k], n) for k, n in (("no_speech_prob", 3), ("avg_logprob", 3),
                                                       ("compression_ratio", 2)) if s.get(k) is not None}
        return {}

    def nearest_speaker(t: float):
        return min(dg_words, key=lambda w: abs(w["start"] - t)).get("speaker") if dg_words else None

    merged, flags = [], []
    sm = difflib.SequenceMatcher(None, [key(w["word"]) for w in dg_words], [key(w["word"]) for w in wh_words],
                                 autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        a, b = dg_words[i1:i2], wh_words[j1:j2]
        if tag == "equal" or fair(text(a)) == fair(text(b)):   # same words, or a formatting difference only
            merged += a
            continue

        if not a:   # only Whisper heard something here
            use_whisper = len(b) >= GAP_FILL_MIN_WORDS or b[-1]["end"] - b[0]["start"] >= GAP_FILL_MIN_SECONDS
            kind = "only_whisper" if use_whisper else "disagree"
        else:
            use_whisper = sum(w["confidence"] for w in a) / len(a) < min_conf
            kind = "disagree"

        w0 = len(merged)
        if use_whisper:
            merged += [{"word": w["word"], "start": w["start"], "end": w["end"],
                        "speaker": nearest_speaker(w["start"]), "from": "whisper"} for w in b]
        else:
            merged += a
        times = [w["start"] for w in a + b] + [w["end"] for w in a + b]
        flags.append({
            "kind": kind, "start": round(min(times), 2), "end": round(max(times), 2), "w0": w0, "w1": len(merged),
            "deepgram": text(a), "whisper": text(b), "chosen": "whisper" if use_whisper else "deepgram",
            "deepgram_confidence": round(sum(w["confidence"] for w in a) / len(a), 3) if a else None,
            "whisper_segment": whisper_seg_info(b[0]["start"]) if b else {},
        })

    keep_in_order(merged)
    for k, (x, y) in enumerate(zip(merged, merged[1:])):
        if y["start"] - x["end"] >= SILENT_GAP_SECONDS:
            flags.append({"kind": "silent_gap", "start": round(x["end"], 2), "end": round(y["start"], 2),
                          "w0": k + 1, "w1": k + 1, "deepgram": "", "whisper": "", "chosen": "none"})
    flags.sort(key=lambda f: f["start"])
    for n, f in enumerate(flags, 1):
        f["id"] = n
    return merged, flags


WHISPER_PROVIDERS = ("openrouter", "groq")   # first one with a transcript wins; groq = older recordings


def whisper_tag(stem: str, out: Path, second: str) -> str:
    for prov in WHISPER_PROVIDERS:
        if (data_dir(out, stem) / f"{stem}.{prov}.{second}.norm.json").exists():
            return f"{prov}.{second}"
    return f"{WHISPER_PROVIDERS[0]}.{second}"   # load() then reports it missing


SECOND = "nemotron-3.5-transcribe"   # default second engine (file tag after "openrouter.")


def run(audio: Path, out: Path, second: str = SECOND, min_conf: float = 0.8) -> tuple[Path, list]:
    stem = audio.stem
    dg, dg_raw = load(stem, out, "deepgram.nova-3")
    wh_tag = whisper_tag(stem, out, second)
    wh, wh_raw = load(stem, out, wh_tag)
    words, flags = merge(dg, dg_raw, wh, wh_raw, min_conf)

    model = "nova-3+" + second.replace("whisper-large-", "").replace("-transcribe", "")
    result = {
        "provider": "combined", "model": model, "audio": str(audio), "duration": dg["duration"],
        "elapsed_s": max(dg["elapsed_s"], wh["elapsed_s"]), "cost_usd": dg["cost_usd"] + wh["cost_usd"],
        "request_ids": dg.get("request_ids", []) + wh.get("request_ids", []),
        "text": text(words), "segments": captions_from_words(words), "words": words,
    }
    write_outputs(result, audio, out, {"sources": ["deepgram.nova-3", wh_tag], "min_confidence": min_conf})
    flags_file = data_dir(out, stem) / f"{stem}.flags.json"
    flags_file.write_text(json.dumps({"transcript": f"{stem}.combined.{model}", "flags": flags}, indent=1),
                          encoding="utf-8")
    counts = {k: sum(f["kind"] == k for f in flags) for k in ("disagree", "only_whisper", "silent_gap")}
    print(f"{len(flags)} unsure spots: {counts['disagree']} disagreements, {counts['only_whisper']} heard only by "
          f"the second engine, {counts['silent_gap']} long silences. Saved data/{flags_file.name}")
    return flags_file, flags


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("audio", type=Path)
    p.add_argument("--second", default=SECOND,
                   help="second engine's file tag, e.g. nemotron-3.5-transcribe or whisper-large-v3-turbo")
    p.add_argument("--min-confidence", type=float, default=0.8)
    p.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = p.parse_args()
    run(args.audio, args.out, args.second, args.min_confidence)


if __name__ == "__main__":
    main()
