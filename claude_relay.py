"""
Voice-to-Claude-Code relay service.
Runs on the Windows host (NOT inside Docker).
Receives coding commands from AlexaAIBridge and executes them via `claude -p`.

Start: python claude_relay.py   (or run start_relay.bat)
Port:  8091 by default (set RELAY_PORT env var to change)
"""
import json, logging, os, re, shutil, subprocess, threading, time, uuid
from pathlib import Path
from flask import Flask, request, jsonify, abort

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("claude-relay")

PORT         = int(os.environ.get("RELAY_PORT", "8091"))
PROJECTS_FILE = Path(__file__).parent / "projects.json"
DEFAULT_ROOT  = os.environ.get("CODE_DEFAULT_ROOT", "").rstrip("/\\")
JOB_TTL  = 900   # keep results 15 min
MAX_JOBS = 5     # max concurrent CC processes
JOB_TIMEOUT = 300  # kill CC after 5 min

CLAUDE_EXE = shutil.which("claude") or shutil.which("claude.cmd") or "claude"

_jobs  = {}
_jlock = threading.Lock()
_plock = threading.Lock()   # protects projects.json reads/writes

app = Flask(__name__)


def _load_projects():
    try:
        return json.loads(PROJECTS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_projects(projects):
    PROJECTS_FILE.write_text(json.dumps(projects, indent=2, ensure_ascii=False), encoding="utf-8")


def _cleanup(jobs):
    cutoff = time.time() - JOB_TTL
    return {k: v for k, v in jobs.items() if v["t"] > cutoff}


_CODE_LINE = re.compile(
    r'[{}\[\]();=]|'
    r'^\s*(def |class |import |from |return |if |elif |for |while |print\(|#)'
)

def _extract_summary(lines):
    for line in reversed(lines):
        if line.strip().upper().startswith("SUMMARY:"):
            return line.strip()[8:].strip()
    # fallback: last line that looks like natural language, not code
    for line in reversed(lines):
        s = line.strip()
        if 20 < len(s) < 300 and not _CODE_LINE.search(s):
            return s
    return "Done."


def _run_job(job, cmd, cwd):
    prompt = (
        cmd
        + "\n\nAfter completing the task, write exactly one final line in this format "
        "(plain text, no markdown):\nSUMMARY: <what you did in one sentence>"
    )
    try:
        proc = subprocess.Popen(
            [CLAUDE_EXE, "-p", prompt, "--dangerously-skip-permissions"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=cwd,
        )
        try:
            stdout, _ = proc.communicate(timeout=JOB_TIMEOUT)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            job["status"] = "error"
            job["error"] = "Claude Code timed out after %ds" % JOB_TIMEOUT
            return

        lines = [l.rstrip() for l in stdout.splitlines() if l.rstrip()]
        if lines:
            job["last_line"] = lines[-1][:200]

        if proc.returncode != 0:
            tail = lines[-1] if lines else ""
            job["status"] = "error"
            job["error"] = "exit code %d. %s" % (proc.returncode, tail[:200])
            return

        job["summary"] = _extract_summary(lines)
        job["status"] = "done"
        log.info("job %s done in %.1fs: %s", job["id"][:8], time.time() - job["t"], job["summary"][:80])

    except Exception as e:
        job["status"] = "error"
        job["error"] = str(e)[:300]
        log.warning("job %s error: %s", job["id"][:8], e)


@app.errorhandler(Exception)
def _json_error(e):
    """Return all errors as JSON so callers can read the description."""
    code = getattr(e, "code", 500)
    desc = getattr(e, "description", str(e))
    return jsonify(description=str(desc)), code


@app.get("/health")
def health():
    return jsonify(ok=True, claude=CLAUDE_EXE, projects=list(_load_projects().keys()))


@app.get("/projects")
def projects():
    return jsonify(_load_projects())


@app.post("/run")
def run():
    body = request.get_json(force=True, silent=True) or {}
    cmd = (body.get("cmd") or "").strip()
    cwd = (body.get("cwd") or "").strip()
    if not cmd or not cwd:
        abort(400, "cmd and cwd are required")

    allowed = set(_load_projects().values())
    if cwd not in allowed:
        log.warning("rejected cwd=%r (not in projects.json)", cwd)
        abort(403, "cwd not in project whitelist — add it to projects.json")

    with _jlock:
        global _jobs
        _jobs = _cleanup(_jobs)
        if sum(1 for j in _jobs.values() if j["status"] == "running") >= MAX_JOBS:
            abort(503, "too many concurrent jobs (%d max)" % MAX_JOBS)
        job_id = str(uuid.uuid4())
        job = {"id": job_id, "status": "running", "summary": None,
               "last_line": "Starting Claude Code...", "error": None, "t": time.time()}
        _jobs[job_id] = job

    threading.Thread(target=_run_job, args=(job, cmd, cwd),
                     daemon=True, name="cc-%s" % job_id[:8]).start()
    log.info("job %s started: %.120s (cwd=%s)", job_id[:8], cmd, cwd)
    return jsonify(job_id=job_id), 202


@app.get("/result/<job_id>")
def result(job_id):
    with _jlock:
        job = _jobs.get(job_id)
    if not job:
        abort(404, "job not found (may have expired)")
    return jsonify(job)


@app.post("/projects")
def add_project():
    body = request.get_json(force=True, silent=True) or {}
    raw_name = (body.get("name") or "").strip().lower()
    name = re.sub(r"[^a-z0-9_-]", "", raw_name)
    path = (body.get("path") or "").strip()

    if not name:
        abort(400, description="'name' is required (lowercase letters, digits, hyphens)")
    if not re.match(r"^[a-z0-9]", name):
        abort(400, description="name must start with a letter or digit")

    if not path:
        if not DEFAULT_ROOT:
            abort(400, description="'path' is required — set CODE_DEFAULT_ROOT in start_relay.bat to enable auto-path")
        path = os.path.join(DEFAULT_ROOT, name)

    path = os.path.abspath(path)

    with _plock:
        projects = _load_projects()
        if name in projects:
            abort(409, description="project '%s' already exists at %s" % (name, projects[name]))
        created = not os.path.isdir(path)
        if created:
            try:
                os.makedirs(path, exist_ok=True)
            except OSError as exc:
                abort(400, "cannot create directory '%s': %s" % (path, exc.strerror))
        projects[name] = path
        _save_projects(projects)

    log.info("project added: %s -> %s%s", name, path, " (dir created)" if created else "")
    return jsonify(ok=True, name=name, path=path, created=created)


@app.delete("/projects/<name>")
def remove_project(name):
    with _plock:
        projects = _load_projects()
        if name not in projects:
            abort(404, description="project '%s' not found" % name)
        path = projects.pop(name)
        _save_projects(projects)

    log.info("project removed: %s (was %s)", name, path)
    return jsonify(ok=True, removed=name, path=path)


if __name__ == "__main__":
    log.info("Claude relay on port %d  (claude=%s)", PORT, CLAUDE_EXE)
    log.info("Projects: %s", list(_load_projects().keys()))
    app.run(host="127.0.0.1", port=PORT, debug=False)
