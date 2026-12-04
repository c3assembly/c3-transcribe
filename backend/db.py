"""The job list (SQLite). Every upload becomes a row before anything else happens, so nothing gets lost.

status: uploading -> queued -> running -> done | failed   (a failed attempt goes back to queued until 3 tries)
"""

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    original_name TEXT NOT NULL,
    stem          TEXT,
    audio_path    TEXT,
    sha256        TEXT,
    size          INTEGER,
    duration      REAL,
    status        TEXT NOT NULL DEFAULT 'uploading',
    step          TEXT NOT NULL DEFAULT '',
    attempts      INTEGER NOT NULL DEFAULT 0,
    not_before    REAL NOT NULL DEFAULT 0,
    error         TEXT NOT NULL DEFAULT '',
    uploaded_by   TEXT NOT NULL DEFAULT '',
    created       REAL,
    started       REAL,
    finished      REAL
);
CREATE INDEX IF NOT EXISTS jobs_queue ON jobs (status, not_before);
CREATE INDEX IF NOT EXISTS jobs_sha ON jobs (sha256);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30, isolation_level=None, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")     # web app and worker can use it at the same time
    con.executescript(SCHEMA)
    return con
