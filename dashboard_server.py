"""
dashboard_server.py
Local web dashboard. Choose your roles and experience on the page, press "Run search",
and see only the jobs you have not seen before. Everything older stays saved in the database.

Setup (once):   pip install flask
Run:            python dashboard_server.py
Then open:      http://127.0.0.1:5000

Options:
  --db jobs.db       the job database (remembers every job, so you only see new ones)
  --port 5000        port to listen on
  --workers 4        parallel portal searches
  --auto-hours 6     also run the search automatically every N hours (0 = off, default)
"""

import argparse
import hmac
import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from flask import Flask, Response, jsonify, request, send_file

import build_dashboard as bd
import job_store as store
import run_batch as rb

MIN_GAP_SECONDS = 60       # ignore Run clicks that arrive right after a finished run (unless the settings changed)

MAX_ROLES = 15
MAX_ROLE_LENGTH = 60
MAX_EXPERIENCE_YEARS = 10
MAX_DAYS = 5                # jobs older than about 5 days have usually collected too many applicants
MIN_GRAD_YEAR = 2024
MAX_GRAD_YEAR = 2032

# Roles offered as one-click choices on the page, in groups. Anything else can be typed in.
ROLE_GROUPS = [
    {"group": "Software", "roles": [
        "Software Engineer", "Software Developer", "Associate Software Engineer", "Software Development Engineer",
        "Full Stack Developer", "Backend Developer", "Frontend Developer", "Web Developer", "Mobile Developer",
        "Java Developer", "Python Developer", "Application Developer", "DevOps Engineer", "Cloud Engineer",
        "Site Reliability Engineer", "Platform Engineer", "QA Engineer", "Test Engineer", "Security Engineer",
        "Data Engineer", "Data Analyst", "Data Scientist", "Machine Learning Engineer", "AI Engineer",
        "Business Analyst"]},
    {"group": "ECE / hardware", "roles": [
        "Embedded Engineer", "Firmware Engineer", "IoT Engineer", "Hardware Engineer", "Electronics Engineer",
        "VLSI Engineer", "RTL Design Engineer", "Design Verification Engineer", "Physical Design Engineer",
        "Analog Design Engineer", "FPGA Engineer", "PCB Design Engineer", "Validation Engineer",
        "Power Electronics Engineer", "RF Engineer", "Wireless Engineer", "Network Engineer", "Telecom Engineer",
        "Signal Processing Engineer", "Robotics Engineer"]},
    {"group": "General (any branch)", "roles": [
        "Intern", "Graduate Engineer Trainee", "Graduate Trainee", "Management Trainee", "Trainee Engineer",
        "Associate Engineer", "Analyst", "Project Engineer", "Product Engineer", "Technical Support Engineer"]},
]
ROLE_PRESETS = [role for group in ROLE_GROUPS for role in group["roles"]]


def _whole_number(value: object, label: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{label} must be a whole number")
    try:
        number = int(str(value).strip())
    except ValueError:
        raise ValueError(f"{label} must be a whole number") from None
    if not low <= number <= high:
        raise ValueError(f"{label} must be between {low} and {high}")
    return number


def normalize_settings(raw: object, current: dict) -> dict:
    """Check what the page sent and return the profile to save. Raises ValueError with a message for the user."""
    if not isinstance(raw, dict):
        raise ValueError("the settings are missing")
    roles_in = raw.get("roles")
    if not isinstance(roles_in, list):
        raise ValueError("choose at least one role")
    roles: list[str] = []
    for item in roles_in:
        if not isinstance(item, str):
            raise ValueError("each role must be text")
        role = " ".join(item.split())
        if not role:
            continue
        if len(role) > MAX_ROLE_LENGTH:
            raise ValueError(f"a role name is too long (maximum {MAX_ROLE_LENGTH} characters)")
        if role.lower() not in [r.lower() for r in roles]:
            roles.append(role)
    if not roles:
        raise ValueError("choose at least one role")
    if len(roles) > MAX_ROLES:
        raise ValueError(f"choose at most {MAX_ROLES} roles")
    max_exp = _whole_number(raw.get("max_exp"), "experience", 0, MAX_EXPERIENCE_YEARS)
    days = _whole_number(raw.get("days"), "days", 1, MAX_DAYS)
    include = raw.get("include_internships")
    if not isinstance(include, bool):
        raise ValueError("internships must be on or off")
    grad_year: int | None = None                            # None = do not filter by graduation year
    year_in = raw.get("grad_year", current.get("grad_year"))
    if year_in not in (None, "", "any"):
        grad_year = _whole_number(year_in, "graduation year", MIN_GRAD_YEAR, MAX_GRAD_YEAR)
    unspecified = raw.get("include_unspecified_batch", current.get("include_unspecified_batch", False))
    if not isinstance(unspecified, bool):
        raise ValueError("showing jobs that do not mention a batch must be on or off")
    return {**current, "roles": roles, "max_exp": max_exp, "days": days, "include_internships": include,
            "grad_year": grad_year, "include_unspecified_batch": unspecified}


def create_app(companies_path="companies.json", profile_path="profile.json",
               results_path="results.json", workers=4, runner=None, min_gap: float = MIN_GAP_SECONDS,
               db_path="jobs.db"):
    app = Flask(__name__)
    lock = threading.Lock()
    state: dict[str, Any] = {"running": False, "started_at": None, "finished_at": None, "error": None,
                             "done": 0, "total": 0}

    def report_progress(done: int, total: int) -> None:
        with lock:
            state.update(done=done, total=total)

    def default_run() -> dict:
        """What Run search does when no custom runner is given: the real search, saved to the database."""
        return rb.refresh(companies_path, profile_path, results_path, workers, db_path=db_path,
                          on_progress=report_progress)

    run = runner or default_run

    def _worker():
        error = None
        try:
            run()
        except Exception as e:                       # report it on the page, keep the server alive
            error = f"{type(e).__name__}: {e}"
        with lock:
            state.update(running=False, finished_at=time.time(), error=error)

    def trigger(force: bool = False) -> dict:
        """Start a background run unless one is already running (or one just finished and nothing changed)."""
        with lock:
            if state["running"]:
                return {"started": False, "reason": "already running"}
            if not force and state["finished_at"] and time.time() - state["finished_at"] < min_gap:
                return {"started": False, "reason": "a run just finished"}
            state.update(running=True, started_at=time.time(), error=None, done=0, total=0)
        threading.Thread(target=_worker, daemon=True).start()
        return {"started": True}

    def load_profile() -> dict:
        try:
            return {**rb.DEFAULT_PROFILE, **rb.load_json(profile_path)}
        except (OSError, json.JSONDecodeError):
            return dict(rb.DEFAULT_PROFILE)

    def save_profile(profile: dict) -> None:
        tmp = profile_path + ".tmp"                  # write aside, then swap: never a half-written file
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(profile, f, indent=2, ensure_ascii=False)
        os.replace(tmp, profile_path)

    def count_companies() -> int:
        try:
            return len(rb.load_json(companies_path))
        except (OSError, json.JSONDecodeError, TypeError):
            return 0

    def load_data() -> dict:
        """Everything the page needs: remembered jobs, the last run's company statuses, and the saved settings."""
        extras = {"settings": load_profile(), "presets": ROLE_PRESETS, "role_groups": ROLE_GROUPS,
                  "companies_count": count_companies()}
        last = store.last_run(db_path)
        if last is None:                                   # nothing has ever been stored
            return {"generated_at": datetime.now(timezone.utc).isoformat(), "profile": load_profile(),
                    "results": [], "jobs": [], "live": True, "never_run": True, **extras}
        try:
            data = dict(json.loads(Path(results_path).read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            data = {"profile": load_profile(), "results": []}
        data.update(generated_at=last["finished_at"], live=True, jobs=store.load_jobs(db_path), last_run=last, **extras)
        return data

    def from_this_computer() -> bool:
        """Refuse clicks that come from another website (a page cannot read this one, but it could try to press buttons)."""
        origin = request.headers.get("Origin")
        if not origin:
            return True
        host = urlparse(origin).hostname
        # localhost, or the same site that served this page (needed when hosted, e.g. on Render)
        return host in ("127.0.0.1", "localhost") or host == request.host.split(":")[0]

    @app.before_request
    def require_password():
        """Optional: if DASHBOARD_PASSWORD is set (hosted use), ask for it via HTTP Basic auth."""
        pw = os.environ.get("DASHBOARD_PASSWORD")
        if not pw:
            return None
        auth = request.authorization
        if auth and hmac.compare_digest(auth.password or "", pw):
            return None
        return Response("Login required", 401, {"WWW-Authenticate": 'Basic realm="Dashboard"'})

    @app.get("/")
    def route_index():
        data = load_data()
        page = Response(bd.build_html(data, live=True), mimetype="text/html")
        if not data.get("never_run"):
            store.mark_shown(db_path)                      # these New jobs have now been displayed to you
        return page

    @app.post("/job/status")
    def route_job_status():
        if not from_this_computer():
            return jsonify(error="request refused: it did not come from this computer"), 403
        body = request.get_json(silent=True)               # only accepts real JSON, which other sites cannot send
        if not isinstance(body, dict):
            return jsonify(error="expected a JSON body"), 400
        try:
            status = store.set_status(db_path, str(body.get("job_key", "")), str(body.get("status", "")))
        except ValueError as e:
            return jsonify(error=str(e)), 400
        return jsonify(job_key=body["job_key"], status=status)

    @app.post("/settings")
    def route_settings():
        if not from_this_computer():
            return jsonify(error="request refused: it did not come from this computer"), 403
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            return jsonify(error="expected a JSON body"), 400
        try:
            new = normalize_settings(body.get("settings"), load_profile())
        except ValueError as e:
            return jsonify(error=str(e)), 400
        try:
            save_profile(new)
        except OSError as e:
            return jsonify(error=f"could not save {profile_path}: {e}"), 500
        return jsonify(saved=True, settings=new)

    @app.get("/export.csv")
    def route_export_csv():
        return Response("\ufeff" + store.export_csv_text(db_path), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=jobs_export.csv"})

    @app.get("/status")
    def route_status():
        with lock:
            return jsonify(dict(state))

    @app.post("/refresh")
    def route_refresh():
        if not from_this_computer():
            return jsonify(error="request refused: it did not come from this computer"), 403
        body = request.get_json(silent=True)
        if isinstance(body, dict) and "settings" in body:      # Run search: save the chosen settings, then start
            try:
                new = normalize_settings(body["settings"], load_profile())
            except ValueError as e:
                return jsonify(error=str(e)), 400
            with lock:
                busy = state["running"]
            if busy:                                           # never change settings under a running search
                return jsonify(started=False, reason="already running")
            changed = new != load_profile()
            if changed:
                try:
                    save_profile(new)
                except OSError as e:
                    return jsonify(error=f"could not save {profile_path}: {e}"), 500
            return jsonify(trigger(force=changed))
        return jsonify(trigger())

    @app.get("/results.json")
    def route_results_file():
        if not Path(results_path).exists():
            return jsonify({"error": "no results yet"}), 404
        return send_file(Path(results_path).resolve(), mimetype="application/json")

    app.trigger = trigger                              # type: ignore[attr-defined]
    app.report_progress = report_progress              # type: ignore[attr-defined]
    return app


def main() -> int:
    p = argparse.ArgumentParser(description="Local job dashboard server")
    p.add_argument("--companies", default="companies.json")
    p.add_argument("--profile", default="profile.json")
    p.add_argument("--results", default="results.json")
    p.add_argument("--db", default="jobs.db")
    p.add_argument("--port", type=int, default=5000)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--auto-hours", type=float, default=0, help="run the search automatically every N hours (0 = off)")
    args = p.parse_args()

    app = create_app(args.companies, args.profile, args.results, args.workers, db_path=args.db)

    if args.auto_hours > 0:
        def loop():
            while True:
                time.sleep(args.auto_hours * 3600)
                app.trigger()                          # type: ignore[attr-defined]
        threading.Thread(target=loop, daemon=True).start()

    # Hosted (Render etc.) sets PORT: listen on all interfaces. Locally, stay private on 127.0.0.1.
    port = int(os.environ.get("PORT", args.port))
    host = "0.0.0.0" if os.environ.get("PORT") else "127.0.0.1"
    print(f"Dashboard: http://{host}:{port}   (Ctrl+C to stop)")
    app.run(host=host, port=port, debug=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())