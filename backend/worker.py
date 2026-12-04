"""Background worker: takes queued jobs one at a time and runs process.py on each.

Run locally:   python -m backend.worker        (from the project folder)
On the VPS it runs as the c3-worker service; systemd restarts it if it stops.

Reliability:
  - Jobs that were running when the worker stopped (crash, reboot, deploy) are put back in the queue at start-up.
  - A failed attempt is retried after 1, then 5 minutes; after 3 attempts the job is marked failed and
    the team is notified. Retries never pay twice: process.py skips steps that already finished.
  - A job that runs longer than 90 minutes is stopped and counts as a failed attempt.
"""

import os
import re
import subprocess
import sys
import time

from backend import db as dbm
from backend.config import BASE_URL, DB_PATH, LOGS, OUTPUT, ROOT, UPLOADS
from backend.notify import notify

MAX_ATTEMPTS = 3
RETRY_AFTER = [60, 300]           # seconds before attempt 2 and 3
JOB_TIMEOUT = 90 * 60
POLL_SECONDS = 5
STEP_NAMES = {"1": "transcribing", "2": "merging", "3": "AI review"}
STEP_LINE = re.compile(r"^([123])/3 ")


def recover(con) -> None:
    n = con.execute("UPDATE jobs SET status = 'queued', step = 'restarting after an interruption' "
                    "WHERE status = 'running'").rowcount
    con.execute("DELETE FROM jobs WHERE status = 'uploading' AND created < ?", (time.time() - 6 * 3600,))
    if n:
        print(f"Put {n} interrupted job(s) back in the queue", flush=True)


def claim(con):
    """Atomically take the oldest job that's due."""
    con.execute("BEGIN IMMEDIATE")
    try:
        job = con.execute("SELECT * FROM jobs WHERE status = 'queued' AND not_before <= ? ORDER BY id LIMIT 1",
                          (time.time(),)).fetchone()
        if job:
            con.execute("UPDATE jobs SET status = 'running', step = 'starting', attempts = attempts + 1, "
                        "started = ? WHERE id = ?", (time.time(), job["id"]))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return con.execute("SELECT * FROM jobs WHERE id = ?", (job["id"],)).fetchone() if job else None


def current_step(log_path) -> str | None:
    try:
        with open(log_path, "rb") as f:
            f.seek(max(0, f.seek(0, 2) - 8000))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        m = STEP_LINE.match(line)
        if m:
            return f"{STEP_NAMES[m.group(1)]}…"
    return None


def run_job(con, job) -> None:
    jid, name = job["id"], job["original_name"]
    log_path = LOGS / f"job-{jid}.log"
    print(f"Job {jid} ({name}): attempt {job['attempts']}", flush=True)
    with open(log_path, "a", encoding="utf-8") as log:
        log.write(f"\n===== attempt {job['attempts']} · {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n")
        log.flush()
        proc = subprocess.Popen([sys.executable, str(ROOT / "process.py"), job["audio_path"], "--out", str(OUTPUT)],
                                stdout=log, stderr=subprocess.STDOUT, cwd=ROOT,
                                env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"})
        started, timed_out = time.time(), False
        while proc.poll() is None:
            time.sleep(3)
            step = current_step(log_path)
            if step:
                con.execute("UPDATE jobs SET step = ? WHERE id = ?", (step, jid))
            if time.time() - started > JOB_TIMEOUT:
                proc.kill()
                proc.wait()
                timed_out = True
                log.write("\nStopped: took longer than 90 minutes.\n")

    link = f"{BASE_URL}/jobs/{jid}"
    if proc.returncode == 0 and not timed_out:
        review = OUTPUT / job["stem"] / f"{job['stem']}.review.md"
        if review.exists():
            m = re.search(r"\*\*(\d+)\*\* need a person to listen", review.read_text(encoding="utf-8"))
            step = f"ready · {m.group(1)} spots to listen to" if m else "ready"
        else:
            step = "ready · AI review skipped (see log)"
        con.execute("UPDATE jobs SET status = 'done', step = ?, error = '', finished = ? WHERE id = ?",
                    (step, time.time(), jid))
        notify(f"Transcript ready: {name}", f"{step}\n{link}")
        print(f"Job {jid}: done ({step})", flush=True)
        return

    tail = "\n".join(log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-12:])
    if job["attempts"] < MAX_ATTEMPTS:
        wait = RETRY_AFTER[job["attempts"] - 1]
        con.execute("UPDATE jobs SET status = 'queued', step = ?, error = ?, not_before = ? WHERE id = ?",
                    (f"attempt {job['attempts']} failed, retrying in {wait // 60} min", tail, time.time() + wait, jid))
        print(f"Job {jid}: attempt {job['attempts']} failed, retry in {wait}s", flush=True)
    else:
        con.execute("UPDATE jobs SET status = 'failed', step = 'gave up after 3 attempts', error = ?, finished = ? "
                    "WHERE id = ?", (tail, time.time(), jid))
        notify(f"Transcription FAILED: {name}", f"Gave up after {MAX_ATTEMPTS} attempts. Last lines:\n{tail}\n{link}")
        print(f"Job {jid}: failed", flush=True)


def main():
    for d in (UPLOADS, OUTPUT, LOGS):
        d.mkdir(parents=True, exist_ok=True)
    con = dbm.connect(DB_PATH)
    recover(con)
    print(f"Worker started. Jobs: {DB_PATH}", flush=True)
    while True:
        job = claim(con)
        if job:
            run_job(con, job)
        else:
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Worker stopped.")
