"""Web app: team login, upload page with progress bar, job list, and a results page per job.

Run locally:   uvicorn backend.app:app --port 8000        (from the project folder)
On the VPS it runs as the c3-web service behind Caddy (HTTPS). See docs/deploy.md.
"""

import hashlib
import hmac
import html
import json
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import ClientDisconnect

from backend import db as dbm
from backend.config import (ALLOWED_EXTENSIONS, APP_PASSWORD, BASE_URL, DB_PATH, LOGS, MAX_UPLOAD_BYTES, OUTPUT,
                            SECRET_KEY, UPLOADS)

if not APP_PASSWORD or not SECRET_KEY or SECRET_KEY == "change-me":
    raise SystemExit("Set APP_PASSWORD and SECRET_KEY in .env before starting the web app (see .env.example).")

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY, max_age=30 * 24 * 3600, same_site="lax",
                   https_only=BASE_URL.startswith("https://"))
con = dbm.connect(DB_PATH)
e = html.escape

STYLE = """
body{font:15px/1.5 system-ui,sans-serif;max-width:980px;margin:2rem auto;padding:0 1rem;color:#1d1d1f}
h1{font-size:1.4rem;margin:0 0 1rem}h2{font-size:1.1rem;margin-top:2rem}a{color:#0b57d0}
header{display:flex;justify-content:space-between;align-items:baseline;border-bottom:1px solid #ddd;margin-bottom:1.5rem}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:.45rem .6rem;border-bottom:1px solid #eee;vertical-align:top}
th{font-weight:600;color:#555;font-size:.85rem}
.box{border:2px dashed #bbb;border-radius:10px;padding:1.5rem;text-align:center}
.box.drag{border-color:#0b57d0;background:#f2f6fe}
progress{width:100%;height:1rem;margin-top:.8rem}
.s{display:inline-block;padding:.05rem .5rem;border-radius:99px;font-size:.8rem;font-weight:600}
.queued{background:#eef}.running{background:#fff4d6}.done{background:#e3f6e8}.failed{background:#fde4e4}
pre{background:#f6f6f6;padding:1rem;overflow:auto;font-size:.8rem;white-space:pre-wrap}
input[type=password],input[type=text]{padding:.5rem;width:16rem;margin:.3rem 0 1rem}
button{padding:.45rem 1rem;border-radius:6px;border:1px solid #888;background:#fff;cursor:pointer}
.muted{color:#777;font-size:.85rem}
"""


def page(title: str, body: str, user: str | None = None) -> HTMLResponse:
    nav = f'<span class="muted">{e(user)} · <a href="/logout">Log out</a></span>' if user else ""
    return HTMLResponse(f"<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width'>"
                        f"<title>{e(title)}</title><style>{STYLE}</style></head><body>"
                        f"<header><h1><a href='/' style='color:inherit;text-decoration:none'>C3 Transcription</a></h1>{nav}</header>"
                        f"{body}</body></html>")


def user_of(request: Request) -> str | None:
    return request.session.get("user")


# ---------- login ----------

@app.get("/login")
def login_form(error: str = ""):
    msg = '<p style="color:#b00">Wrong password.</p>' if error else ""
    return page("Log in", f"""{msg}<form method=post action=/login>
      <label>Your name<br><input type=text name=name required autocomplete=name></label><br>
      <label>Team password<br><input type=password name=password required autocomplete=current-password></label><br>
      <button>Log in</button></form>""")


@app.post("/login")
async def login(request: Request):
    form = parse_qs((await request.body()).decode("utf-8", "replace"))
    name, pw = form.get("name", [""])[0].strip()[:60], form.get("password", [""])[0]
    if not hmac.compare_digest(pw.encode(), APP_PASSWORD.encode()):
        time.sleep(1)       # slow down password guessing
        return RedirectResponse("/login?error=1", status_code=303)
    request.session["user"] = name or "team"
    return RedirectResponse("/", status_code=303)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@app.get("/healthz")
def healthz():
    return PlainTextResponse("ok")


# ---------- home: upload + job list ----------

@app.get("/")
def home(request: Request):
    user = user_of(request)
    if not user:
        return RedirectResponse("/login", status_code=303)
    exts = ", ".join(sorted(ALLOWED_EXTENSIONS))
    return page("C3 Transcription", f"""
<div class=box id=box>
  <p><b>Drop a recording here</b> or <input type=file id=file accept="{exts}"></p>
  <p class=muted>Audio or video ({e(exts)}), up to {MAX_UPLOAD_BYTES / 1e9:.0f} GB. A 48-minute service takes about 2 minutes once uploaded.</p>
  <progress id=bar value=0 max=1 hidden></progress><p id=msg></p>
</div>
<h2>Recordings</h2>
<table><thead><tr><th>#</th><th>File</th><th>Status</th><th>Uploaded</th><th>By</th></tr></thead><tbody id=jobs></tbody></table>
<script>
const box = document.getElementById('box'), bar = document.getElementById('bar'), msg = document.getElementById('msg');
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
function upload(file) {{
  const xhr = new XMLHttpRequest();
  xhr.open('PUT', '/api/upload?name=' + encodeURIComponent(file.name));
  bar.hidden = false; bar.value = 0; msg.textContent = 'Uploading ' + file.name + '...';
  xhr.upload.onprogress = ev => {{ if (ev.lengthComputable) {{ bar.value = ev.loaded / ev.total;
      msg.textContent = 'Uploading ' + file.name + ': ' + Math.round(100 * ev.loaded / ev.total) + '%'; }} }};
  xhr.onload = () => {{ let r = {{}}; try {{ r = JSON.parse(xhr.responseText); }} catch (_) {{}}
      msg.textContent = r.message || ('Upload failed (' + xhr.status + ')'); bar.hidden = true; refresh(); }};
  xhr.onerror = () => {{ msg.textContent = 'Upload failed: connection lost. Please try again.'; bar.hidden = true; }};
  xhr.send(file);
}}
document.getElementById('file').onchange = ev => ev.target.files[0] && upload(ev.target.files[0]);
box.ondragover = ev => {{ ev.preventDefault(); box.classList.add('drag'); }};
box.ondragleave = () => box.classList.remove('drag');
box.ondrop = ev => {{ ev.preventDefault(); box.classList.remove('drag'); ev.dataTransfer.files[0] && upload(ev.dataTransfer.files[0]); }};
async function refresh() {{
  const r = await fetch('/api/jobs'); if (r.status === 401) return location.href = '/login';
  const jobs = await r.json();
  document.getElementById('jobs').innerHTML = jobs.map(j => `<tr><td>${{j.id}}</td>
    <td><a href="/jobs/${{j.id}}">${{esc(j.original_name)}}</a></td>
    <td><span class="s ${{j.status}}">${{esc(j.status)}}</span> <span class=muted>${{esc(j.step)}}</span></td>
    <td class=muted>${{new Date(j.created * 1000).toLocaleString()}}</td><td class=muted>${{esc(j.uploaded_by)}}</td></tr>`).join('')
    || '<tr><td colspan=5 class=muted>Nothing uploaded yet.</td></tr>';
}}
refresh(); setInterval(refresh, 5000);
</script>""", user)


@app.get("/api/jobs")
def api_jobs(request: Request):
    if not user_of(request):
        return JSONResponse({"error": "login required"}, status_code=401)
    rows = con.execute("SELECT id, original_name, status, step, created, duration, uploaded_by FROM jobs "
                       "WHERE status != 'uploading' ORDER BY id DESC LIMIT 100").fetchall()
    return [dict(r) for r in rows]


# ---------- upload ----------

def probe(path: Path) -> float | None:
    """Duration in seconds if the file has an audio track, else None."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                        "stream=codec_type:format=duration", "-of", "json", str(path)], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    info = json.loads(r.stdout or "{}")
    if not info.get("streams"):
        return None
    return float(info.get("format", {}).get("duration") or 0) or None


@app.put("/api/upload")
async def upload(request: Request, name: str):
    user = user_of(request)
    if not user:
        return JSONResponse({"ok": False, "message": "Please log in again."}, status_code=401)
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        return JSONResponse({"ok": False, "message": f"{ext or 'That file type'} isn't supported. "
                             f"Use one of: {', '.join(sorted(ALLOWED_EXTENSIONS))}"}, status_code=400)
    if int(request.headers.get("content-length") or 0) > MAX_UPLOAD_BYTES:
        return JSONResponse({"ok": False, "message": "File is too big."}, status_code=413)

    UPLOADS.mkdir(parents=True, exist_ok=True)
    job_id = con.execute("INSERT INTO jobs (original_name, status, uploaded_by, created) VALUES (?, 'uploading', ?, ?)",
                         (name[:200], user, time.time())).lastrowid
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).stem).strip("._")[:60] or "recording"
    stem = f"job{job_id:04d}_{safe}"          # unique per job, so two files with the same name never mix
    dest, tmp = UPLOADS / f"{stem}{ext}", UPLOADS / f"{stem}.uploading{ext}"

    def discard(message: str, code: int):
        tmp.unlink(missing_ok=True)
        con.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        return JSONResponse({"ok": False, "message": message}, status_code=code)

    sha, size = hashlib.sha256(), 0
    try:
        with open(tmp, "wb") as f:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    break
                sha.update(chunk)
                f.write(chunk)
    except ClientDisconnect:
        return discard("Upload interrupted.", 400)
    if size > MAX_UPLOAD_BYTES:
        return discard("File is too big.", 413)
    if size == 0:
        return discard("The file was empty.", 400)

    digest = sha.hexdigest()
    dup = con.execute("SELECT id FROM jobs WHERE sha256 = ? AND status IN ('queued', 'running', 'done') AND id != ?",
                      (digest, job_id)).fetchone()
    if dup:
        discard("", 200)
        return JSONResponse({"ok": True, "job": dup["id"],
                             "message": f"This exact file was already uploaded: see recording #{dup['id']}."})

    duration = await run_in_threadpool(probe, tmp)
    if not duration:
        return discard("That doesn't look like an audio or video file with sound.", 400)
    tmp.replace(dest)
    con.execute("UPDATE jobs SET status = 'queued', step = 'waiting for the worker', stem = ?, audio_path = ?, "
                "sha256 = ?, size = ?, duration = ? WHERE id = ?", (stem, str(dest), digest, size, duration, job_id))
    return {"ok": True, "job": job_id,
            "message": f"Uploaded ({int(duration // 60)}:{int(duration % 60):02d} long). Recording #{job_id} is in the queue."}


# ---------- job page ----------

ORDER = [".review.md", ".reviewed.", ".combined.", ".deepgram.", ".openrouter.", ".groq."]


def result_files(stem: str) -> dict[str, Path]:
    folder = OUTPUT / stem
    files = [p for p in folder.iterdir() if p.is_file()] if folder.is_dir() else []
    rank = lambda p: next((i for i, k in enumerate(ORDER) if k in p.name), len(ORDER))
    return {p.name: p for p in sorted(files, key=lambda p: (rank(p), p.name))}


def get_job(job_id: int):
    return con.execute("SELECT * FROM jobs WHERE id = ? AND status != 'uploading'", (job_id,)).fetchone()


@app.get("/jobs/{job_id}")
def job_page(request: Request, job_id: int):
    user = user_of(request)
    if not user:
        return RedirectResponse("/login", status_code=303)
    j = get_job(job_id)
    if not j:
        return page("Not found", "<p>No such recording.</p>", user)
    files = result_files(j["stem"])
    rows = "".join(f"<tr><td><a href='/jobs/{job_id}/files/{e(n)}'>{e(n)}</a></td><td class=muted>{p.stat().st_size / 1e3:.0f} KB</td></tr>"
                   for n, p in files.items())
    review = next((p for n, p in files.items() if n.endswith(".review.md")), None)
    log = LOGS / f"job-{job_id}.log"
    log_tail = "\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-25:]) if log.exists() else ""
    retry = (f"<form method=post action='/jobs/{job_id}/retry'><button>Try again</button></form>"
             if j["status"] == "failed" else "")
    refresh = "<meta http-equiv=refresh content=5>" if j["status"] in ("queued", "running") else ""
    body = f"""{refresh}<p><a href="/">← All recordings</a></p>
<h2 style="margin-top:0">#{j['id']} {e(j['original_name'])}</h2>
<p><span class="s {e(j['status'])}">{e(j['status'])}</span> {e(j['step'])}
<span class=muted> · {int((j['duration'] or 0) // 60)}:{int((j['duration'] or 0) % 60):02d} long · uploaded by {e(j['uploaded_by'])} · attempt {j['attempts']}</span></p>
{f"<pre>{e(j['error'])}</pre>" if j['error'] else ""}{retry}
<h2>Files</h2>{f"<table>{rows}</table>" if rows else "<p class=muted>Results appear here when processing finishes.</p>"}
<p class=muted>Start with <b>review.md</b> (the spots to listen to). Final captions: <b>.reviewed…srt</b>, or <b>.combined…srt</b> if the AI review was skipped.</p>
{f"<h2>Review list</h2><pre>{e(review.read_text(encoding='utf-8'))}</pre>" if review else ""}
{f"<h2>Log</h2><pre>{e(log_tail)}</pre>" if log_tail else ""}"""
    return page(j["original_name"], body, user)


@app.get("/jobs/{job_id}/files/{fname}")
def job_file(request: Request, job_id: int, fname: str):
    if not user_of(request):
        return RedirectResponse("/login", status_code=303)
    j = get_job(job_id)
    files = result_files(j["stem"]) if j else {}
    if fname not in files:          # only names from the job's own folder, never a path from the URL
        return PlainTextResponse("Not found", status_code=404)
    return FileResponse(files[fname], filename=fname)


@app.post("/jobs/{job_id}/retry")
def retry(request: Request, job_id: int):
    if not user_of(request):
        return RedirectResponse("/login", status_code=303)
    con.execute("UPDATE jobs SET status = 'queued', attempts = 0, not_before = 0, error = '', "
                "step = 'waiting for the worker' WHERE id = ? AND status = 'failed'", (job_id,))
    return RedirectResponse(f"/jobs/{job_id}", status_code=303)
