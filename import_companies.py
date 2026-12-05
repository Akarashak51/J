"""
import_companies.py
Turns your verified master list (verified_india_tech_careers_master.csv) into companies the platform can search.

The search can only read companies that hire through a supported portal (Workday, Greenhouse, Lever, Ashby).
Most careers links in the master list are a company's OWN website, so this tool does two things:

  1. Companies whose link is already a supported portal are added to companies.json straight away
     (a backup companies.json.bak is made first).
  2. Every other live company is written to  master_for_triage.csv  in the format triage_companies.py reads.
     Triage opens each careers page, finds the real portal behind it, tests it, and tells you which are ready.

Companies marked SHUT_DOWN_OR_INACTIVE, ACQUIRED_OR_MERGED or NO_DEDICATED_PORTAL are skipped (see skipped_companies.csv).

Usage:
  python import_companies.py verified_india_tech_careers_master.csv
  python import_companies.py verified_india_tech_careers_master.csv --no-merge     (only write the files, change nothing)
"""

import argparse
import csv
import json
import os
import shutil
import sys

import job_agent as ja

SKIP_STATUSES = {"SHUT_DOWN_OR_INACTIVE", "ACQUIRED_OR_MERGED", "NO_DEDICATED_PORTAL"}
REQUIRED = {"company_name", "status"}
# What the triage tool's offline fallback understands (status_code + note)
TRIAGE_STATUS = {"BOT_PROTECTED_OK": ("403", "Blocked by bot-protection (site likely fine for humans)")}


def best_url(row: dict) -> str:
    return (row.get("final_verified_url") or row.get("original_url") or "").strip()


def read_master(path: str) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows or not REQUIRED <= set(rows[0]):
        raise ValueError(f"{path} must have the columns company_name and status (found: {list(rows[0]) if rows else 'none'})")
    return rows


def split_rows(rows: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """-> (direct: supported portal link, rest: live companies for triage, skipped)"""
    direct, rest, skipped = [], [], []
    seen: set[str] = set()
    for row in rows:
        name, url = (row.get("company_name") or "").strip(), best_url(row)
        key = name.lower()
        if not name or key in seen:
            continue
        seen.add(key)
        if row["status"].strip() in SKIP_STATUSES or not url:
            skipped.append({"company_name": name, "status": row["status"], "note": row.get("note", "")})
            continue
        if ja.detect_from_url(url):
            direct.append({"name": name, "url": url})
        else:
            rest.append(row)
    return direct, rest, skipped


def write_triage_csv(path: str, rows: list[dict]) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["company_name", "original_url", "final_url", "status_code", "note"])
        w.writeheader()
        for r in rows:
            code, note = TRIAGE_STATUS.get(r["status"].strip(), ("200", "OK"))
            url = best_url(r)
            w.writerow({"company_name": r["company_name"].strip(), "original_url": url, "final_url": url,
                        "status_code": code, "note": note})


def merge_into(companies_path: str, direct: list[dict]) -> tuple[int, int]:
    """Add the direct-portal companies to companies.json. Returns (added, already_there)."""
    try:
        with open(companies_path, encoding="utf-8") as f:
            current = json.load(f)
    except FileNotFoundError:
        current = []
    names = {str(c.get("name", "")).lower() for c in current}
    urls = {c.get("url") or c.get("slug") for c in current}
    added = 0
    for c in direct:
        if c["name"].lower() in names or c["url"] in urls:
            continue
        current.append(c)
        names.add(c["name"].lower())
        urls.add(c["url"])
        added += 1
    if added:
        if os.path.exists(companies_path):
            shutil.copyfile(companies_path, companies_path + ".bak")
        tmp = companies_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(current, f, indent=2, ensure_ascii=False)
        os.replace(tmp, companies_path)
    return added, len(direct) - added


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Import the verified master company list")
    p.add_argument("csv", help="verified_india_tech_careers_master.csv")
    p.add_argument("--companies", default="companies.json")
    p.add_argument("--out", default=".", help="folder for master_for_triage.csv and skipped_companies.csv")
    p.add_argument("--no-merge", action="store_true", help="write the files but do not change companies.json")
    args = p.parse_args(argv)
    try:
        rows = read_master(args.csv)
    except (OSError, ValueError) as e:
        print(e)
        return 1
    direct, rest, skipped = split_rows(rows)
    os.makedirs(args.out, exist_ok=True)
    triage_path = os.path.join(args.out, "master_for_triage.csv")
    write_triage_csv(triage_path, rest)
    with open(os.path.join(args.out, "skipped_companies.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["company_name", "status", "note"])
        w.writeheader()
        w.writerows(skipped)
    print(f"{len(rows)} companies in the master list")
    print(f"  {len(skipped)} skipped (shut down, merged, or no careers portal): skipped_companies.csv")
    print(f"  {len(direct)} already use a portal the search can read")
    print(f"  {len(rest)} are custom careers pages: written to {triage_path}")
    if args.no_merge:
        print("Nothing changed in companies.json (--no-merge).")
    else:
        added, existed = merge_into(args.companies, direct)
        print(f"companies.json: {added} added, {existed} were already there.")
    print("\nNEXT: find the real portal behind the other pages (needs internet, takes a while, safe to stop and rerun):")
    print(f"  python triage_companies.py --csv {triage_path}")
    print("then:  python triage_companies.py --audit --merge companies.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
