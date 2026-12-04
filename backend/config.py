"""Settings for the web app and worker. Read from the environment first, then from .env in the project folder."""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:          # so `import common`, `process.py` etc. work from here
    sys.path.insert(0, str(ROOT))


def _read_env_file() -> dict[str, str]:
    values, f = {}, ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip().strip('"').strip("'")
    return values


_FILE = _read_env_file()


def setting(name: str, default: str = "") -> str:
    return os.environ.get(name) or _FILE.get(name) or default


DATA_DIR = Path(setting("DATA_DIR", str(ROOT)))
UPLOADS = DATA_DIR / "uploads"
OUTPUT = DATA_DIR / "output"
LOGS = DATA_DIR / "logs"
DB_PATH = DATA_DIR / "jobs.db"

BASE_URL = setting("BASE_URL", "http://localhost:8000").rstrip("/")
APP_PASSWORD = setting("APP_PASSWORD")
SECRET_KEY = setting("SECRET_KEY")
MAX_UPLOAD_BYTES = int(float(setting("MAX_UPLOAD_GB", "4")) * 1e9)
ALLOWED_EXTENSIONS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".webm", ".mp4", ".mov", ".mkv"}
