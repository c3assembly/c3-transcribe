"""Trim benchmark: how close the message finder's cuts come to the right ones.

The weekly run asks a Claude session where the message (sermon) starts and ends. This checks those
answers against an answer key a person has confirmed by listening, for several models and several
tries each. It uses the weekly run's own task text and cut code (episode.py), so a score here is what
the team would get.

Usage:
    python trim_benchmark.py tasks [--models sonnet opus] [--runs 3]
        write a "find the message" task per recording, model and try, and say what to give each session
    python trim_benchmark.py score
        score every answer written so far -> benchmark/trim/report.md
    python trim_benchmark.py propose
        fill answer-key entries that are still empty with the answers' middle cut (marked "proposed")
    python trim_benchmark.py listen [<recording> ...]
        cut short clips around each answer-key start and end, to check by ear -> benchmark/trim/listen/
    python trim_benchmark.py locate <published episode> <recording> [--save]
        find where a hand-cut episode sits in its recording (both transcribed by process.py first)

The answer key, benchmark/trim/truth.json, has one entry per recording (its name without extension):
    "audio":        the original recording, relative to this folder (for the applause check and clips)
    "message":      false if the recording has no message (the whole service is the right answer)
    "start":        when the first word of the message begins, e.g. "7:49.2"
    "end":          when the last word to keep ends
    "applause_end": where the sound should stop after the applause (null: not checked)
    "status":       "proposed" (not yet checked by ear), "confirmed" (checked by ear) or "published episode"
    "note":         who set it and anything unusual

Only truth.json and report.md are kept in git. The tasks, answers and clips hold sermon text and audio.
Free: no API calls (the answers come from Claude sessions, ffmpeg makes the clips).
"""

import argparse
import difflib
import json
import re
import statistics
import subprocess
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import episode
from common import DEFAULT_OUT, SCRIPT_DIR

HERE = SCRIPT_DIR / "benchmark" / "trim"
TRUTH = HERE / "truth.json"
TASKS, ANSWERS, LISTEN, REPORT = HERE / "tasks", HERE / "answers", HERE / "listen", HERE / "report.md"
RIGHT = 10.0              # within this many seconds of the answer key counts as right (about a sentence)
LOCATE_BLOCK = 6          # words in a row that must match to count as the same speech
CLIP_BEFORE, CLIP_AFTER = 40.0, 20.0
CHECKED = ("confirmed", "published episode")


# --- Times ---------------------------------------------------------------------------------------

def secs(value: object) -> float | None:
    """Seconds from "m:ss", "h:mm:ss" (decimals allowed) or a number; None if it isn't a time."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    m = re.fullmatch(r"\s*(?:(\d+):)?(\d{1,2}):(\d{2}(?:\.\d+)?)\s*", value) if isinstance(value, str) else None
    if not m:
        return None
    return int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def clock(t: float) -> str:
    """1:02:03.5 or 1:31.0"""
    t = round(t, 1)
    h, rest = divmod(t, 3600)
    m, s = divmod(rest, 60)
    return f"{int(h)}:{int(m):02}:{s:04.1f}" if h else f"{int(m)}:{s:04.1f}"


# --- Scoring one answer --------------------------------------------------------------------------

@dataclass
class Score:
    kind: str                         # cut | whole (whole service) | invalid (answer needs fixing) | missing
    why: str = ""
    start: float | None = None        # first word of the message (cut only)
    end: float | None = None          # end of the last word kept
    start_off: float | None = None    # + late: misses the beginning;   - early: includes what comes before
    end_off: float | None = None      # + late: includes what comes after;  - early: cuts off the end
    right_start: bool | None = None   # None: no answer key to compare with
    right_end: bool | None = None
    applause_off: float | None = None


def score(data: object, words: list[dict], duration: float, truth: dict, audio: Path | None = None) -> Score:
    """Compare one answer (the parsed sermon.json) with the answer key, using episode.py's own cut."""
    if data is None:
        return Score("missing", "no answer written")
    if data == "not valid JSON":
        return Score("invalid", "not valid JSON")
    problems, found = episode.check(data, words)
    if problems:
        return Score("invalid", "; ".join(problems))
    p = episode.plan(words, duration, data)
    expected = truth.get("message", True)
    if not p.sermon:
        return Score("whole", p.why, right_start=not expected, right_end=not expected)
    i0, i1 = found
    s = Score("cut", p.why, start=words[i0]["start"], end=words[i1]["end"])
    if not expected:
        s.right_start = s.right_end = False
        return s
    for side in ("start", "end"):
        t = secs(truth.get(side))
        if t is not None:
            off = round(getattr(s, side) - t, 1)
            setattr(s, f"{side}_off", off)
            setattr(s, f"right_{side}", abs(off) <= RIGHT)
    heard = secs(truth.get("applause_end"))
    if heard is not None and audio is not None and audio.exists():
        s.applause_off = round(episode.message_end(p, words, audio) - heard, 1)
    return s


@dataclass
class Row:
    model: str
    run: int
    rec: str
    score: Score


def summarise(rows: list[Row]) -> dict[str, dict]:
    """Per model: how many tries, what kind of result, how many right, and how far off."""
    out = {}
    for model in sorted({r.model for r in rows}):
        mine = [r.score for r in rows if r.model == model]
        s = {"tries": len(mine), **{k: sum(x.kind == k for x in mine) for k in ("cut", "whole", "invalid", "missing")}}
        for side in ("start", "end"):
            judged = [getattr(x, f"right_{side}") for x in mine if getattr(x, f"right_{side}") is not None]
            s[f"right_{side}"] = (sum(judged), len(judged))
            offs = [abs(getattr(x, f"{side}_off")) for x in mine if getattr(x, f"{side}_off") is not None]
            s[f"median_{side}"] = statistics.median(offs) if offs else None
            s[f"worst_{side}"] = max(offs) if offs else None
        out[model] = s
    return out


def spread(rows: list[Row]) -> dict[tuple[str, str], tuple[float, float]]:
    """For each model and recording tried more than once: how far apart the tries' starts and ends were."""
    out = {}
    for key in sorted({(r.model, r.rec) for r in rows}):
        cuts = [r.score for r in rows if (r.model, r.rec) == key and r.score.kind == "cut"]
        if len(cuts) > 1:
            out[key] = (round(max(c.start for c in cuts) - min(c.start for c in cuts), 1),
                        round(max(c.end for c in cuts) - min(c.end for c in cuts), 1))
    return out


def propose(rows: list[Row], rec: str) -> tuple[float, float] | None:
    """The middle start and end of all cuts for a recording (a real word's time, not an average)."""
    cuts = [r.score for r in rows if r.rec == rec and r.score.kind == "cut"]
    if not cuts:
        return None
    return statistics.median_low(c.start for c in cuts), statistics.median_low(c.end for c in cuts)


# --- Finding a hand-cut episode in its recording -------------------------------------------------

def locate(rec_words: list[dict], ep_words: list[dict]) -> tuple[float, float] | None:
    """(start of the first word, end of the last word) of the recording that the episode contains.

    The episode's intro and outro aren't in the recording, so they don't match and are ignored.
    """
    def tokens(words):
        keep = [i for i, w in enumerate(words) if episode._norm(w["word"])]
        return keep, [episode._norm(words[i]["word"]) for i in keep]

    ri, rt = tokens(rec_words)
    _, et = tokens(ep_words)
    blocks = [b for b in difflib.SequenceMatcher(None, rt, et, autojunk=False).get_matching_blocks()
              if b.size >= LOCATE_BLOCK]
    if not blocks:
        return None
    return rec_words[ri[blocks[0].a]]["start"], rec_words[ri[blocks[-1].a + blocks[-1].size - 1]]["end"]


# --- Files ---------------------------------------------------------------------------------------

def load_truth() -> dict:
    return json.loads(TRUTH.read_text(encoding="utf-8"))


def save_truth(truth: dict) -> None:
    TRUTH.write_text(json.dumps(truth, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return "not valid JSON"


def batch_name(folder: Path) -> tuple[str, int] | None:
    m = re.fullmatch(r"(.+)\.run(\d+)", folder.name)
    return (m.group(1), int(m.group(2))) if m else None


def answer_files(root: Path = ANSWERS):
    """(model, try, recording, parsed answer) for every answers/<model>.run<N>/<recording>.json"""
    for folder in sorted(root.glob("*.run*")):
        if (name := batch_name(folder)) and folder.is_dir():
            for f in sorted(folder.glob("*.json")):
                yield (*name, f.stem, read_json(f))


def audio_of(entry: dict) -> Path | None:
    return SCRIPT_DIR / entry["audio"] if entry.get("audio") else None


# --- Commands ------------------------------------------------------------------------------------

def cmd_tasks(models: list[str], runs: int, out: Path) -> None:
    recordings = load_truth()["recordings"]
    for model in models:
        for n in range(1, runs + 1):
            name, todo = f"{model}.run{n}", 0
            for rec in recordings:
                merged = episode.load_words(out, rec)
                if merged is None:
                    print(f"  skipped {rec}: no merged transcript in {out} (run process.py first)")
                    continue
                answer = ANSWERS / name / f"{rec}.json"
                if answer.exists():
                    continue
                task = TASKS / name / f"{rec}.md"
                task.parent.mkdir(parents=True, exist_ok=True)
                answer.parent.mkdir(parents=True, exist_ok=True)
                task.write_text(episode.TASK.format(stem=rec, answer=answer.as_posix(),
                                                    timeline=episode.timeline(merged[0])), encoding="utf-8")
                todo += 1
            if todo:
                print(f"{name}: {todo} task(s). Give one {model} session: "
                      f"\"Read every .md file in {(TASKS / name).as_posix()} and do what each one says.\"")
    print("Then run: python trim_benchmark.py score")


def all_rows(out: Path) -> list[Row]:
    recordings = load_truth()["recordings"]
    answered = {(m, n, rec): data for m, n, rec, data in answer_files()}
    expected = {(*batch_name(folder), task.stem) for folder in TASKS.glob("*.run*") if batch_name(folder)
                for task in folder.glob("*.md")}
    rows = []
    for model, n, rec in sorted(expected | set(answered)):
        entry = recordings.get(rec)
        merged = episode.load_words(out, rec)
        if entry is None or merged is None:
            continue
        rows.append(Row(model, n, rec, score(answered.get((model, n, rec)), merged[0], merged[1], entry,
                                             audio_of(entry))))
    return rows


def off(value: float | None) -> str:
    return "" if value is None else f"{value:+.1f}"


def secs_or_dash(value: float | None) -> str:
    return "–" if value is None else f"{value:.1f} s"


def cmd_score(out: Path) -> None:
    truth = load_truth()["recordings"]
    rows = all_rows(out)
    if not rows:
        sys.exit("No answers yet. Run: python trim_benchmark.py tasks")
    checked = [r for r, e in truth.items() if e.get("status") in CHECKED]
    lines = [f"# Trim benchmark ({date.today().isoformat()})", "",
             f"Answer key: {len(truth)} recordings, **{len(checked)} checked by ear** "
             f"({', '.join(checked) or 'none yet'}).",
             "Scores against a key that's only *proposed* show agreement with that proposal, not accuracy.", "",
             f"**Right** = within {RIGHT:.0f} s of the answer key (about one sentence). **Start off**: + starts late "
             "(misses the beginning), − starts early (includes what comes before). **End off**: + ends late "
             "(includes what comes after), − ends early (cuts off the end). **Whole service**: the safety net "
             "was used instead of a cut.", "", "## By model", "",
             "| Model | Tries | Cut | Whole service | Answer to fix | No answer | Start right | End right "
             "| Median start off | Median end off | Worst start | Worst end |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for model, s in summarise(rows).items():
        lines.append(f"| {model} | {s['tries']} | {s['cut']} | {s['whole']} | {s['invalid']} | {s['missing']} "
                     f"| {s['right_start'][0]}/{s['right_start'][1]} | {s['right_end'][0]}/{s['right_end'][1]} "
                     f"| {secs_or_dash(s['median_start'])} | {secs_or_dash(s['median_end'])} "
                     f"| {secs_or_dash(s['worst_start'])} | {secs_or_dash(s['worst_end'])} |")
    lines += ["", "## Every try", "",
              "| Recording | Key | Model | Try | Result | Start | Start off | End | End off | Applause off |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r: (r.rec, r.model, r.run)):
        s = r.score
        result = {"cut": "cut", "whole": "whole service", "invalid": "answer to fix", "missing": "no answer"}[s.kind]
        if s.kind == "cut" and (s.right_start is False or s.right_end is False):
            result = "**cut, off**"
        lines.append(f"| {r.rec} | {truth[r.rec].get('status', '')} | {r.model} | {r.run} | {result} "
                     f"| {clock(s.start) if s.start is not None else ''} | {off(s.start_off)} "
                     f"| {clock(s.end) if s.end is not None else ''} | {off(s.end_off)} | {off(s.applause_off)} |")
    gaps = spread(rows)
    if gaps:
        lines += ["", "## Same model, different tries", "",
                  "How far apart the tries landed (0 = the same cut every time).", "",
                  "| Recording | Model | Starts spread over | Ends spread over |", "|---|---|---|---|"]
        lines += [f"| {rec} | {model} | {a:.1f} s | {b:.1f} s |" for (model, rec), (a, b) in gaps.items()]
    notes = [r for r in rows if r.score.kind in ("whole", "invalid")]
    if notes:
        lines += ["", "## Why the safety net was used or the answer needs fixing", ""]
        lines += [f"- {r.rec}, {r.model} try {r.run}: {r.score.why}" for r in notes]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:lines.index("## Every try")]))
    print(f"Full report: {REPORT}")


def cmd_propose(out: Path) -> None:
    truth = load_truth()
    rows = all_rows(out)
    for rec, entry in truth["recordings"].items():
        if entry.get("start") or not entry.get("message", True):
            continue
        cut = propose(rows, rec)
        if cut is None:
            print(f"{rec}: no cuts to propose from")
            continue
        n = sum(r.rec == rec and r.score.kind == "cut" for r in rows)
        entry.update(start=clock(cut[0]), end=clock(cut[1]), status="proposed",
                     note=f"Middle of {n} model cuts ({date.today().isoformat()}); not yet checked by ear.")
        print(f"{rec}: proposed {entry['start']} to {entry['end']}")
    save_truth(truth)


def words_near(words: list[dict], t: float, before: bool, n: int = 12) -> str:
    picked = [w for w in words if (w["end"] <= t + 0.05 if before else w["start"] >= t - 0.05)]
    return " ".join(w["word"] for w in (picked[-n:] if before else picked[:n]))


def cut_clip(src: Path, a: float, b: float, dest: Path) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, a):.2f}", "-to", f"{b:.2f}", "-i", str(src),
                    "-map", "0:a:0", "-ac", "1", "-b:a", "96k", str(dest)], check=True)


def cmd_listen(names: list[str], out: Path) -> None:
    recordings = load_truth()["recordings"]
    LISTEN.mkdir(parents=True, exist_ok=True)
    sheet = ["# Check the answer key by ear", "",
             "For each clip, listen around the time given. If the cut is wrong, write the right time (in the "
             "recording, not the clip) into benchmark/trim/truth.json and set \"status\" to \"confirmed\". "
             "If it's right, just set \"status\" to \"confirmed\".", ""]
    for rec, entry in recordings.items():
        if names and rec not in names:
            continue
        start, end, src = secs(entry.get("start")), secs(entry.get("end")), audio_of(entry)
        merged = episode.load_words(out, rec)
        if start is None or end is None or merged is None or src is None or not src.exists():
            print(f"{rec}: skipped (needs start, end, a transcript and the audio)")
            continue
        words = merged[0]
        a0 = max(0.0, start - CLIP_BEFORE)
        cut_clip(src, a0, start + CLIP_AFTER, LISTEN / f"{rec}.start.mp3")
        stop = secs(entry.get("applause_end")) or end
        b0 = max(0.0, end - CLIP_AFTER)
        cut_clip(src, b0, stop + CLIP_AFTER, LISTEN / f"{rec}.end.mp3")
        sheet += [f"## {rec} ({entry.get('status', '')})", "",
                  f"- `{rec}.start.mp3`: the message should begin **{clock(start - a0)} into the clip** "
                  f"({clock(start)} in the recording) with: \"{words_near(words, start, False)}\". "
                  f"Just before it: \"{words_near(words, start, True)}\"",
                  f"- `{rec}.end.mp3`: the last words kept should end **{clock(end - b0)} into the clip** "
                  f"({clock(end)} in the recording): \"{words_near(words, end, True)}\". "
                  f"Right after: \"{words_near(words, end, False)}\"", ""]
        print(f"{rec}: clips written")
    (LISTEN / "listen.md").write_text("\n".join(sheet), encoding="utf-8")
    print(f"Listening sheet: {LISTEN / 'listen.md'}")


def cmd_locate(ep: str, rec: str, save: bool, out: Path) -> None:
    ep_words, rec_words = episode.load_words(out, ep), episode.load_words(out, rec)
    if ep_words is None or rec_words is None:
        sys.exit(f"Both need a merged transcript in {out}: run process.py on each first.")
    found = locate(rec_words[0], ep_words[0])
    if found is None:
        sys.exit(f"{ep} doesn't seem to come from {rec}: no matching speech.")
    print(f"{ep} is {clock(found[0])} to {clock(found[1])} of {rec}")
    if save:
        truth = load_truth()
        entry = truth["recordings"].setdefault(rec, {"audio": None, "message": True})
        entry.update(start=clock(found[0]), end=clock(found[1]), status="published episode",
                     note=f"Where the team's own cut ({ep}) sits in the recording; found by matching words.")
        save_truth(truth)
        print(f"Saved to {TRUTH}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path, default=DEFAULT_OUT, help="where process.py wrote the transcripts")
    sub = p.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("tasks")
    t.add_argument("--models", nargs="+", default=["sonnet", "opus"])
    t.add_argument("--runs", type=int, default=3)
    sub.add_parser("score")
    sub.add_parser("propose")
    li = sub.add_parser("listen")
    li.add_argument("names", nargs="*")
    lo = sub.add_parser("locate")
    lo.add_argument("episode")
    lo.add_argument("recording")
    lo.add_argument("--save", action="store_true")
    args = p.parse_args()
    if args.cmd == "tasks":
        cmd_tasks(args.models, args.runs, args.out)
    elif args.cmd == "score":
        cmd_score(args.out)
    elif args.cmd == "propose":
        cmd_propose(args.out)
    elif args.cmd == "listen":
        cmd_listen(args.names, args.out)
    else:
        cmd_locate(args.episode, args.recording, args.save, args.out)


if __name__ == "__main__":
    main()
