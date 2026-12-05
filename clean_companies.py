"""
clean_companies.py  -  remove wrong or useless companies from companies.json

1. Name GUESSES nobody approved (guesses_to_confirm.csv) are removed. A guessed board is often another company
   with a similar name (e.g. 'TCS' -> a nursing agency), which fills your results with unrelated jobs.
   Guesses you approved (approve = yes in review.csv) stay.
2. Every company that uses a custom page or a saved job feed is read again. It stays only if its jobs really look
   like job postings (engineer, manager, analyst ...). Menus and link lists that were mistaken for jobs are removed.
   A site that cannot be opened right now is kept (nothing is known against it).
3. A backup is saved first: companies.json.before_clean

Run:   python clean_companies.py --companies companies.json
       (add --offline to only remove the unapproved guesses; Ctrl+C is safe, run again to continue)
"""
import argparse
import csv
import json
import os
import shutil
import sys

import custom_portal as cp
import job_agent as ja
import triage_companies as tc


def _key(url: str) -> str:
    return (url or "").strip().lower().rstrip("/")


def read_csv(path: str) -> list[dict]:
    try:
        with open(path, encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def unapproved_guesses(guesses_path: str, review_path: str) -> set:
    """Links of guessed boards that you have NOT approved."""
    approved = {_key(r.get("entry_url")) for r in read_csv(review_path)
                if (r.get("approve") or "").strip().lower() in ("y", "yes", "1", "true")}
    return {_key(r.get("entry_url")) for r in read_csv(guesses_path)} - approved


def verify_one(row: dict) -> dict:
    url = row["original_url"]
    rec = {"company": row["company_name"], "original_url": url, "bucket": "dead", "ats": "", "entry_url": url,
           "evidence": "", "detail": ""}
    d = cp.detect(url)
    try:
        jobs = ja.fetch_board_cached(d["ats"], d["slug"])
    except (ja.PortalNotFound, ja.PortalError) as e:
        rec["detail"] = f"could not open: {e}"[:160]
    else:
        if jobs and (d["ats"] in ("oracle", "smartrecruiters", "workable") or cp.plausible_jobs(jobs, 2, 0.4)):
            rec.update(bucket="ready", detail=f"{len(jobs)} jobs: " + " | ".join(j.title for j in list(jobs)[:3])[:150])
        else:
            rec.update(bucket="no_jobs", detail="what was read does not look like job postings")
    ja.clear_board_cache()
    return rec


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--companies", default="companies.json")
    p.add_argument("--out", default="triage_out")
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--offline", action="store_true")
    p.add_argument("--fresh", action="store_true", help="forget earlier re-check results")
    a = p.parse_args(argv)
    try:
        with open(a.companies, encoding="utf-8") as f:
            companies = json.load(f)
    except (OSError, ValueError) as e:
        print(f"Cannot read {a.companies}: {e}")
        return 1
    bad = unapproved_guesses(os.path.join(a.out, "guesses_to_confirm.csv"), os.path.join(a.out, "review.csv"))
    removed, kept = [], []
    for c in companies:
        if c.get("url") and _key(c["url"]) in bad:
            removed.append((c, "unconfirmed name guess (approve it in review.csv if it is really this company)"))
        else:
            kept.append(c)
    checks = [c for c in kept if c.get("url") and not ja.detect_from_url(c["url"])]
    if checks and not a.offline:
        cache = os.path.join(a.out, "clean_cache.json")
        if a.fresh and os.path.exists(cache):
            os.remove(cache)
        rows = [{"company_name": c.get("name", ""), "original_url": c["url"]} for c in checks]
        results = {r["original_url"]: r for r in tc.run(rows, cache, a.workers, fn=verify_one)}
        drop = {u for u, r in results.items() if r["bucket"] == "no_jobs"}
        still = []
        for c in kept:
            if c.get("url") in drop:
                removed.append((c, results[c["url"]]["detail"]))
            else:
                still.append(c)
        kept = still
        unsure = sum(1 for r in results.values() if r["bucket"] == "dead")
        print(f"{unsure} companies could not be opened right now and were kept.")
    if removed:
        backup = a.companies + ".before_clean"
        if not os.path.exists(backup):
            shutil.copyfile(a.companies, backup)
        tc.save_json_atomic(a.companies, kept)
        os.makedirs(a.out, exist_ok=True)
        with open(os.path.join(a.out, "clean_report.csv"), "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["company", "link", "why removed"])
            for c, why in removed:
                w.writerow([c.get("name"), c.get("url"), why])
    print(f"Removed {len(removed)}, kept {len(kept)}." + (f" Details: {a.out}/clean_report.csv. Restart the website." if removed else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
