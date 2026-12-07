"""Shared helpers for the Deepgram / Groq transcription comparison."""

import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

# Windows consoles default to cp1252, which can't print characters like "→" used in the reports.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_OUT = SCRIPT_DIR / "output"

# USD, pay-as-you-go list prices as of 2026-12 (deepgram.com/pricing, console.groq.com/docs/speech-to-text)
PRICES_PER_HOUR = {
    ("deepgram", "nova-3"): 0.0043 * 60,
    ("deepgram", "nova-3+keyterm"): (0.0043 + 0.0013) * 60,
    ("groq", "whisper-large-v3"): 0.111,
    ("groq", "whisper-large-v3-turbo"): 0.04,
    # OpenRouter: fallback estimate only (it reports the real charge per request); Groq's rate, the dearest provider
    ("openrouter", "whisper-large-v3"): 0.111,
    ("openrouter", "whisper-large-v3-turbo"): 0.04,
    ("openrouter", "nvidia/nemotron-3.5-transcribe"): 0.06,
}


def load_key(name: str) -> str:
    key = os.environ.get(name)
    env_file = SCRIPT_DIR / ".env"
    if not key and env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.strip().startswith(name + "="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key:
        sys.exit(f"No API key. Set {name} in your environment or in {env_file}")
    return key


def audio_duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=nw=1:nk=1", str(path)], capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def to_mono_flac(path: Path, start: float | None = None, length: float | None = None) -> Path:
    """Convert (a slice of) the audio to 16 kHz mono FLAC in the temp dir. Caller deletes it."""
    fd, name = tempfile.mkstemp(prefix=f"{path.stem}.", suffix=".stt_upload.flac")  # unique: safe to run in parallel
    os.close(fd)
    out = Path(name)
    cmd = ["ffmpeg", "-y", "-v", "error"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", str(path)]
    if length is not None:
        cmd += ["-t", f"{length:.3f}"]
    cmd += ["-map", "0:a:0", "-ac", "1", "-ar", "16000", "-c:a", "flac", str(out)]
    subprocess.run(cmd, check=True)
    return out


@contextmanager
def timed(label: str):
    """Print how long a step took, e.g. "[time] shrink: 12.3 s" (also when it fails)."""
    t0 = time.monotonic()
    try:
        yield
    finally:
        print(f"[time] {label}: {time.monotonic() - t0:.1f} s", flush=True)


def ts(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def captions_from_words(words: list[dict], max_seconds: float = 6.0, max_chars: int = 84,
                        pause: float = 1.5) -> list[dict]:
    """Group timed words ({word,start,end,speaker?}) into caption lines.

    A line ends at a speaker change, a pause, a sentence end (once it has some length),
    or when it gets too long in time or characters.
    """
    segs, chunk = [], []

    def flush():
        if chunk:
            segs.append({"start": chunk[0]["start"], "end": chunk[-1]["end"], "speaker": chunk[0].get("speaker"),
                         "text": " ".join(w["word"] for w in chunk)})
            chunk.clear()

    for w in words:
        if chunk and (w.get("speaker") != chunk[-1].get("speaker") or w["start"] - chunk[-1]["end"] > pause
                      or w["end"] - chunk[0]["start"] > max_seconds
                      or len(" ".join(x["word"] for x in chunk)) + len(w["word"]) + 1 > max_chars):
            flush()
        chunk.append(w)
        text = " ".join(x["word"] for x in chunk)
        if text.endswith((".", "?", "!")) and len(text) > 40:
            flush()
    flush()
    return segs


def keep_in_order(words: list[dict]) -> list[dict]:
    """Make word start times never go backwards (merged or edited transcripts can overlap slightly)."""
    for prev, w in zip(words, words[1:]):
        if w["start"] < prev["start"]:
            w["start"] = prev["start"]
        if w["end"] < w["start"]:
            w["end"] = w["start"]
    return words


def build_srt(segments: list[dict]) -> str:
    out = []
    for i, seg in enumerate(segments, 1):
        label = f"[Speaker {seg['speaker']}] " if seg.get("speaker") is not None else ""
        out.append(f"{i}\n{ts(seg['start'])} --> {ts(seg['end'])}\n{label}{seg['text'].strip()}\n")
    return "\n".join(out)


# Folder layout, one folder per recording:
#   <out>/<stem>/<stem>.<provider>.<model>.txt / .srt     the transcripts people use
#   <out>/<stem>/<stem>.comparison.md, <stem>.accuracy.md  reports
#   <out>/<stem>/data/<stem>.<provider>.<model>.raw.json   exact API response
#   <out>/<stem>/data/<stem>.<provider>.<model>.norm.json  common format the other scripts read
#   <out>/<stem>/reference/                                hand-checked test clips

def recording_dir(out_dir: Path, stem: str) -> Path:
    return out_dir / stem


def data_dir(out_dir: Path, stem: str) -> Path:
    return recording_dir(out_dir, stem) / "data"


def norm_files(out_dir: Path, stem: str) -> list[Path]:
    """All models' normalized results for one recording."""
    return sorted(data_dir(out_dir, stem).glob(f"{stem}.*.norm.json"))


def write_outputs(result: dict, audio: Path, out_dir: Path, raw: object) -> Path:
    """Write .txt and .srt to the recording folder, raw and normalized JSON to its data/ folder.

    result keys: provider, model, duration, elapsed_s, cost_usd, text,
                 segments [{start,end,text,speaker?}], words [{word,start,end,speaker?}]
    Returns the recording folder.
    """
    name = f"{audio.stem}.{result['provider']}.{result['model']}"
    rec, data = recording_dir(out_dir, audio.stem), data_dir(out_dir, audio.stem)
    data.mkdir(parents=True, exist_ok=True)
    (data / f"{name}.raw.json").write_text(json.dumps(raw, indent=1), encoding="utf-8")
    (data / f"{name}.norm.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    (rec / f"{name}.txt").write_text(result["text"].strip() + "\n", encoding="utf-8")
    (rec / f"{name}.srt").write_text(build_srt(result["segments"]), encoding="utf-8")
    print(f"{result['provider']}/{result['model']}: {result['duration']:.1f}s audio in "
          f"{result['elapsed_s']:.1f}s, est. cost ${result['cost_usd']:.4f}")
    print(f"Saved {rec / name}.{{txt,srt}} (+ data/{name}.{{raw,norm}}.json)")
    return rec
