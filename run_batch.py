"""
run_batch.py  -  STEP 3
Run job_agent over many companies and many roles in one go.

Files used:
  profile.json    your roles, experience limit, freshness window
  companies.json  the companies to check (a slug OR a careers page link each)
Output:
  results.json    everything found, with a status per company/role (the dashboard will read this)

Usage:
  python run_batch.py
  python run_batch.py --companies companies.json --profile profile.json --out results.json --workers 4
"""

import argparse
import json
import os
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone

import job_agent as ja
import job_store as store

DEFAULT_PROFILE = {"roles": ["Software Engineer"], "max_exp": 2, "days": 3, "include_internships": True,
                   "grad_year": 2027, "include_unspecified_batch": False,
                   "countries": [], "include_remote": True, "include_unknown_location": True}   # no countries = any


def load_json(path: str):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def job_to_dict(job: ja.Job) -> dict:
    d = asdict(job)
    d["posted"] = job.posted.isoformat() if job.posted else None
    d["age_text"] = ja.age_text(job)
    return d


def run_one(entry: dict, role: str, profile: dict) -> dict:
    """Search one company for one role. Never raises: problems become an 'unreachable' result."""
    name = entry.get("name") or entry.get("slug") or entry.get("url") or "?"
    try:
        max_exp = int(profile.get("max_exp", 2))
        days = int(profile.get("days", 3))
        include = bool(profile.get("include_internships", True))
        raw_year = profile.get("grad_year")
        grad_year = int(raw_year) if raw_year not in (None, "", 0) else None     # None = do not filter by graduation year
        unspecified = bool(profile.get("include_unspecified_batch", False))
        extra = {}
        if profile.get("countries"):                       # only pass the country options when the user chose countries
            extra["geo_opts"] = {"countries": list(profile["countries"]),
                                 "include_remote": bool(profile.get("include_remote", True)),
                                 "include_unknown_location": bool(profile.get("include_unknown_location", True))}
        if entry.get("url"):
            res = ja.search_url(entry["url"], role, max_exp, days, include, grad_year, unspecified, **extra)
        elif entry.get("slug"):
            res = ja.search_company(entry["slug"], role, max_exp, days, include, grad_year, unspecified, **extra)
        else:
            res = {"status": "unreachable", "reason": "entry needs a 'slug' or a 'url'", "jobs": []}
    except Exception as e:  # one bad company must not stop the whole run
        res = {"status": "unreachable", "reason": f"unexpected error: {type(e).__name__}: {e}", "jobs": []}
    res["company"] = name
    res["role"] = role
    return res


def _elapsed(start: float) -> str:
    seconds = int(time.time() - start)
    return f"{seconds // 60}m{seconds % 60:02d}s"


def run_batch(companies: list[dict], profile: dict, workers: int = 4,
              progress: Callable[[str], None] | None = print,
              on_progress: Callable[[int, int], None] | None = None, fresh: bool = True) -> list[dict]:
    if fresh:
        ja.clear_board_cache()                  # the command line starts with fresh downloads; the server reuses recent ones
    roles = profile["roles"]
    total = len(roles) * len(companies)
    results: list = [None] * total                          # role-major order, whatever order the threads finish in
    start = time.time()
    lock = threading.Lock()
    done = 0
    if on_progress:
        on_progress(0, total)                              # lets the dashboard show "0 of N" straight away

    def tick() -> None:
        nonlocal done
        with lock:
            done += 1
            if on_progress:
                on_progress(done, total)
            if progress and (done % 25 == 0 or done == total):
                progress(f"  ...{done}/{total} searches done ({_elapsed(start)})")

    def run_company(ci: int, company: dict) -> None:
        # One thread takes one company for ALL roles: its board is unpacked once and freed afterwards, so memory
        # stays small however many roles are chosen.
        with ja.board_scope():
            for ri, role in enumerate(roles):
                results[ri * len(companies) + ci] = run_one(company, role, profile)   # never raises
                tick()

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for fut in [pool.submit(run_company, ci, c) for ci, c in enumerate(companies)]:
            fut.result()
    return results


def serialise(results: list[dict], profile: dict) -> dict:
    out = []
    for r in results:
        item = {k: v for k, v in r.items() if k != "jobs"}
        item["jobs"] = [job_to_dict(j) for j in r["jobs"]]
        out.append(item)
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "profile": profile, "results": out}


def store_run(db_path: str, data: dict, say: Callable[[str], None] = print) -> dict:
    """Put a finished run into the job database and say what happened."""
    s = store.ingest_run(db_path, data)
    say(f"Database {db_path}: {s['new']} new job(s), {s['found'] - s['new']} already known, "
        f"{s['archived']} earlier job(s) filed as 'seen', {s['total']} stored in total")
    return s


def refresh(companies_path: str, profile_path: str, out_path: str, workers: int = 4,
            db_path: str | None = None, on_progress: Callable[[int, int], None] | None = None) -> dict:
    """Run the whole search, save results.json safely, and remember the jobs (used by the dashboard server)."""
    companies = load_json(companies_path)
    try:
        profile = {**DEFAULT_PROFILE, **load_json(profile_path)}
    except (OSError, json.JSONDecodeError):
        profile = dict(DEFAULT_PROFILE)
    data = serialise(run_batch(companies, profile, workers, on_progress=on_progress), profile)
    tmp = out_path + ".tmp"                      # write aside, then swap: a crash never leaves half a file
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, out_path)
    if db_path:
        store_run(db_path, data)
    return data


def print_summary(results: list[dict], profile: dict) -> None:
    for role in profile["roles"]:
        rows = [r for r in results if r["role"] == role]
        jobs = [(r["company"], j) for r in rows for j in r["jobs"]]
        print(f"\n=== {role}: {len(jobs)} job(s) in the last {profile['days']} days ===")
        for company, j in jobs:
            exp = j.experience + (", description not read" if j.experience == "unspecified" and not j.description else "")
            batch = f" [batch: {j.batch}]" if j.batch else ""
            print(f"  * {company}: {j.title}  [{j.match}] [{j.job_type}] [exp: {exp}]{batch}")
            print(f"      {j.location or 'location n/a'} | {ja.age_text(j)}")
            print(f"      apply: {j.apply_url or j.url}")
            if j.note:
                print(f"      note: {j.note}")
        quiet = [r["company"] for r in rows if r["status"] == "no_role"]
        broken = [(r["company"], r.get("reason", "")) for r in rows if r["status"] == "unreachable"]
        if quiet:
            print(f"  [-] reached, nothing matching: {', '.join(quiet)}")
        for company, reason in broken:
            print(f"  [X] COULD NOT CHECK {company}: {reason}")


def main() -> int:
    p = argparse.ArgumentParser(description="Batch job search over many companies and roles")
    p.add_argument("--companies", default="companies.json")
    p.add_argument("--profile", default="profile.json")
    p.add_argument("--out", default="results.json")
    p.add_argument("--workers", type=int, default=4, help="parallel searches (default 4)")
    p.add_argument("--db", default="jobs.db", help="job database file (default jobs.db)")
    p.add_argument("--no-db", action="store_true", help="do not remember the jobs")
    args = p.parse_args()

    try:
        companies = load_json(args.companies)
    except (OSError, json.JSONDecodeError) as e:
        print(f"Cannot read {args.companies}: {e}")
        return 1
    try:
        profile = {**DEFAULT_PROFILE, **load_json(args.profile)}
    except (OSError, json.JSONDecodeError) as e:
        print(f"Cannot read {args.profile} ({e}); using defaults: {DEFAULT_PROFILE}")
        profile = dict(DEFAULT_PROFILE)

    print(f"job_agent v{ja.__version__} | {len(companies)} companies x {len(profile['roles'])} role(s) "
          f"| last {profile['days']} days | max {profile['max_exp']} yrs experience")
    results = run_batch(companies, profile, args.workers)
    print_summary(results, profile)

    data = serialise(results, profile)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    print(f"\nSaved {args.out}")
    if not args.no_db:
        try:
            store_run(args.db, data)
        except Exception as e:                      # results.json is already saved; say what went wrong
            print(f"Could not update {args.db}: {type(e).__name__}: {e}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
