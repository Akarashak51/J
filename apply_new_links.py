"""
apply_new_links.py  -  use the corrected links in triage_out/needs_new_link.csv

That file already holds the correct careers link for many companies (company, bucket, entry_url, detail ...).
This tool
  1. adds every company whose new link is a portal the agent can read (Workday, Greenhouse, Lever, Ashby)
     to companies.json  (after testing the connection; a backup companies.json.bak is made)
  2. skips companies that shut down / have no public portal
  3. writes new_links_leftover.csv: the rest (custom career sites, Darwinbox, Oracle ...), for your records

Run:   python apply_new_links.py triage_out/needs_new_link.csv --companies companies.json
       (add --offline to skip the connection test)
"""
import argparse
import csv
import json
import sys

import add_company as ac
import import_companies as ic
import triage_companies as tc

SKIP_BUCKETS = {"shut_down_or_invalid", "no_public_portal"}


def split(rows: list[dict]):
    direct, leftover, skipped = [], [], []
    for r in rows:
        name, url = (r.get("company") or "").strip(), (r.get("entry_url") or "").strip()
        if not name or r.get("bucket") in SKIP_BUCKETS:
            skipped.append(r)
            continue
        hit = next((h for h in tc.find_ats(f"{url} {r.get('detail') or ''}")
                    if h["ats"] in tc.SUPPORTED and h["complete"]), None)
        if hit:
            direct.append({"name": name, "url": hit["entry_url"]})
        else:
            leftover.append(r)
    return direct, leftover, skipped


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("csv")
    p.add_argument("--companies", default="companies.json")
    p.add_argument("--offline", action="store_true", help="do not test the connections")
    p.add_argument("--out", default="new_links_leftover.csv")
    a = p.parse_args(argv)
    try:
        with open(a.csv, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
        if not rows or "company" not in rows[0] or "entry_url" not in rows[0]:
            raise ValueError("needs the columns company and entry_url")
    except (OSError, ValueError) as e:
        print(f"Cannot use {a.csv}: {e}")
        return 1
    direct, leftover, skipped = split(rows)
    good = []
    for c in direct:
        if a.offline:
            good.append(c)
            continue
        ok, message = ac.check(c)
        print(f"  {'OK  ' if ok else 'FAIL'} {c['name']}: {message}")
        if ok:
            good.append(c)
    added, there = ic.merge_into(a.companies, good)
    if leftover:
        with open(a.out, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(leftover[0]))
            w.writeheader()
            w.writerows(leftover)
    print(f"\nAdded {added} to {a.companies} ({there} already there, {len(direct) - len(good)} failed the test).")
    print(f"Skipped {len(skipped)} (shut down / no public portal); {len(leftover)} use a portal the agent cannot read yet"
          f" -> {a.out if leftover else 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
