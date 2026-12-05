"""
check_install.py
Checks that every file in this folder is the CURRENT version, and tells you which ones to replace.

Usage:  python check_install.py
"""

import importlib
import inspect
import json
import os
import sys

EXPECTED_JOB_AGENT = (0, 6, 0)

# (module/file, what it must contain, what that feature is)
CHECKS = [
    ("job_agent", "fetch_ashby", "Ashby support"),
    ("job_agent", "requires_phd", "PhD rule and the fixed experience rule"),
    ("job_agent", "fetch_board_cached", "download-once board cache"),
    ("job_agent", "batch_eligibility", "graduation-year filter (2027 graduates)"),
    ("job_agent", "greenhouse_apply_url", "direct Apply links"),
    ("run_batch", "refresh", "search runner"),
    ("run_batch", "run_batch:progress", "progress counter"),
    ("run_batch", "refresh:db_path", "remembering jobs in the database"),
    ("run_batch", "refresh:on_progress", "the progress bar"),
    ("dashboard_server", "normalize_settings", "choosing roles, experience, countries and companies on the dashboard"),
    ("dashboard_server", "ROLE_GROUPS", "grouped role choices (Software / ECE / General)"),
    ("geo", "catalogue", "the country list (80+ countries)"),
    ("geo", "location_allowed", "searching only the countries you chose"),
    ("job_agent", "filter_jobs:countries", "country filter in the job search"),
    ("users", "login_with_google", "Google sign-in"),
    ("users", "register", "email and password accounts"),
    ("jobs_mongo", "ingest_run", "job storage in MongoDB"),
    ("jobs_mongo", "query_jobs", "fast filtered job lists from MongoDB"),
    ("search_service", "SearchManager", "a separate search for every signed-in person"),
    ("db", "ensure_indexes", "MongoDB indexes"),
    ("job_store", "ingest_run", "job database (only new jobs are shown)"),
    ("job_store", "set_status", "Applied / Save for later / Skip"),
    ("job_store", "_migrate", "automatic upgrade of an older jobs.db"),
    ("build_dashboard", "build_html:live", "dashboard page with settings panel"),
    ("dashboard_server", "create_app:db", "dashboard server connected to MongoDB"),
    ("add_company", "add_entry", "add_company helper"),
    ("triage_companies", "strict_name_match", "strict company-name matching"),
    ("triage_companies", "audit_cache", "--audit"),
    ("triage_companies", "apply_review", "--apply-review"),
    ("triage_companies", "enrich_guesses", "--enrich-review"),
    ("triage_companies", "read_csv_rows", "keeps your review answers safe and tolerates Excel locks"),
    ("custom_portal", "fetch_custom", "reader for custom career sites"),
    ("probe_custom", "probe_one", "probe_custom.py"),
    ("custom_portal", "fetch_amazon", "Amazon / Phenom / Eightfold and other exact readers"),
    ("clean_companies", "verify_one", "clean_companies.py"),
    ("custom_portal", "plausible_jobs", "quality check for custom career pages"),
    ("custom_portal", "find_feed", "browser mode for JavaScript career sites"),
]


def version_tuple(text: str):
    return tuple(int(x) for x in text.split("."))


def main() -> int:
    sys.path.insert(0, os.getcwd())
    problems, loaded = [], {}
    for module in sorted({m for m, _, _ in CHECKS}):
        try:
            loaded[module] = importlib.import_module(module)
        except Exception as e:
            problems.append(f"{module}.py: cannot be loaded ({type(e).__name__}: {e})")
    ja = loaded.get("job_agent")
    if ja:
        version = getattr(ja, "__version__", "0")
        ok = version_tuple(version) >= EXPECTED_JOB_AGENT
        print(f"[{'OK' if ok else 'OLD'}] job_agent.py is v{version} (need v{'.'.join(map(str, EXPECTED_JOB_AGENT))} or newer)")
        if not ok:
            problems.append("job_agent.py is an old version")
    for module, feature, label in CHECKS:
        mod = loaded.get(module)
        if mod is None:
            continue
        name, _, param = feature.partition(":")
        target = getattr(mod, name, None)
        ok = target is not None and (not param or param in inspect.signature(target).parameters)
        print(f"[{'OK' if ok else 'MISSING'}] {module}.py - {label}")
        if not ok:
            problems.append(f"{module}.py is old (missing: {label})")

    ds = loaded.get("dashboard_server")
    if ds is not None and hasattr(ds, "create_app"):
        wired = "SearchManager(" in inspect.getsource(ds.create_app) and "def route_search" in inspect.getsource(ds.create_app)
        print(f"[{'OK' if wired else 'EDITED'}] dashboard_server.py - the Run search button is wired to the real search")
        if not wired:
            problems.append("dashboard_server.py has been edited (the Run search button would fail)")

    print()
    for path, what in (("companies.json", "company list"),):
        try:
            data = json.load(open(path, encoding="utf-8"))
            detail = f"{len(data)} companies"
            print(f"[OK] {path} - {detail}")
        except (OSError, json.JSONDecodeError) as e:
            print(f"[!!] {path} - cannot read the {what}: {e}")
    for path in ("static/app.html", "static/app.js", "static/app.css", "static/login.html", "static/login.js"):
        ok = os.path.exists(path)
        print(f"[{'OK' if ok else 'MISSING'}] {path}")
        if not ok:
            problems.append(f"{path} is missing")
    env = os.environ.get("MONGODB_URI") or (os.path.exists(".env") and "MONGODB_URI" in open(".env", encoding="utf-8-sig").read())
    print("[OK] MongoDB address is set" if env else "[--] .env not found: copy .env.example to .env and fill in MONGODB_URI (default is a local MongoDB)")
    if "job_store" in loaded:
        store = loaded["job_store"]
        if os.path.exists("jobs.db"):
            n = store.counts("jobs.db")
            print(f"[OK] jobs.db (old database) - {sum(n.values())} jobs. Copy them into your account with: "
                  "python manage.py import-sqlite you@example.com jobs.db")
        else:
            print("[--] no old jobs.db - nothing to import")

    print()
    if problems:
        print("REPLACE THESE FILES with the latest copies from the chat:")
        for problem in sorted({p.split(" ")[0] for p in problems}):
            print("  -", problem)
        return 1
    print("EVERYTHING IS UP TO DATE.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
