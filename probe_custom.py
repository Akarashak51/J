"""
probe_custom.py  -  find which "custom" career sites the agent can really read, and add them to companies.json

Every company that triage put in "custom career site", "portal not supported yet", "blocks scripts" or
"needs a new link" is opened with the new readers (Oracle, SmartRecruiters, Workable, and the generic page reader).
A company is added ONLY when jobs were really read from its page, so nothing broken is added.

Run (after the triage and apply_new_links steps):
    python probe_custom.py                      (resumes automatically; Ctrl+C any time)
    python probe_custom.py --merge companies.json
    python probe_custom.py --limit 20           (try a few first)

JavaScript sites (the "page loads but job list is built by JavaScript" ones). One-time setup on your PC:
    pip install playwright
    python -m playwright install chromium
then:
    python probe_custom.py --browser --limit 10        (try a few first)
    python probe_custom.py --browser --merge companies.json
Each page is opened once in a real (hidden) browser, the address the page loads its jobs from is found and tested, and
that address is saved in companies.json. Searching afterwards needs NO browser. Companies whose jobs are only visible
inside a browser are listed as "browser_only" and not added.
Files: triage_out/custom_report.csv (every company, how many jobs were read), triage_out/custom_ready.json
"""
import argparse
import csv
import json
import os
import sys

import custom_portal as cp
import import_companies as ic
import job_agent as ja
import triage_companies as tc

PROBE_BUCKETS = {"custom_alive", "other_ats", "blocked", "dead", "check_failed", "needs_attention"}   # NOT "guess": unconfirmed name guesses


def read_targets(out_dir: str, extra: list[str]) -> list[dict]:
    """Companies to probe, each with the best link to try. Order: corrected links first."""
    rows, seen = [], set()
    paths = [os.path.join(out_dir, "report.csv")] + extra
    for path in paths:
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                name = (r.get("company") or "").strip()
                url = (r.get("entry_url") or r.get("original_url") or "").strip()
                if not name or not url.startswith("http") or r.get("bucket") in ("ready", "ready_unverified"):
                    continue
                if r.get("bucket") in ("shut_down_or_invalid", "no_public_portal"):
                    continue
                if path.endswith("report.csv") and r.get("bucket") not in PROBE_BUCKETS:
                    continue
                if name.lower() in seen or ja.detect_from_url(url):
                    continue                                  # a standard portal (Workday/Greenhouse/...) has its own exact reader
                seen.add(name.lower())
                rows.append({"company_name": name, "original_url": url})
    return rows


def probe_one(row: dict) -> dict:
    url = row["original_url"]
    rec = {"company": row["company_name"], "original_url": url, "bucket": "dead", "ats": "", "entry_url": "",
           "evidence": "", "detail": ""}
    d = cp.detect(url)
    try:
        jobs = ja.fetch_board_cached(d["ats"], d["slug"])
    except ja.PortalNotFound:
        rec["detail"] = "page not found"
    except ja.PortalError as e:
        rec["detail"] = f"could not read: {e}"[:200]
    else:
        n = len(jobs)
        if n:
            sample = " | ".join(j.title for j in list(jobs)[:3])[:160]
            rec.update(bucket="ready", ats=d["ats"], entry_url=url, evidence="jobs-read",
                       detail=f"{n} jobs read ({d['ats']}): {sample}")
        else:
            rec.update(bucket="no_jobs", ats=d["ats"], detail="page loads, but no job list could be read from it "
                                                               "(it is probably built with JavaScript)")
    ja.clear_board_cache()                                   # do not keep 1000 sites in memory
    return rec


def probe_browser(row: dict) -> dict:
    url = row["original_url"]
    rec = {"company": row["company_name"], "original_url": url, "bucket": "no_jobs", "ats": "", "entry_url": "",
           "evidence": "", "detail": "no job list found even in a real browser"}
    try:
        final, page_html, calls = cp.render(url)
    except Exception as e:                                     # browser crash / timeout: never stop the run
        rec.update(bucket="dead", detail=f"browser could not open it: {type(e).__name__}"[:200])
        return rec
    found = cp.find_feed(final, calls)
    if found:
        feed, n = found
        sample = " | ".join(j.title for j in list(cp.fetch_feed(feed))[:3])[:160]
        rec.update(bucket="ready", ats="feed", entry_url=feed, evidence="browser-feed",
                   detail=f"{n} jobs from the page's own job feed: {sample}")
        return rec
    seen = max([len(cp.jobs_from_json(c[3], final)) for c in calls] +
               [len(cp._from_json_blocks(page_html, final) or cp._from_links(page_html, final))])
    if seen:
        rec.update(bucket="browser_only", detail=f"{seen} jobs visible in a browser, but no feed that works without one")
    return rec


def load_no_jobs(out_dir: str, include_dead: bool = False) -> list[dict]:
    path = os.path.join(out_dir, "custom_cache.json")
    cache = tc.load_cache(path)
    return [{"company_name": r["company"], "original_url": r["original_url"]} for r in cache.values() if r["bucket"] == "no_jobs" or (include_dead and r["bucket"] == "dead")]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", default="triage_out")
    p.add_argument("--extra", nargs="*", default=["new_links_leftover.csv"], help="more csv files with company,entry_url")
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--fresh", action="store_true", help="forget earlier results and check everything again (use after an update)")
    p.add_argument("--retry", action="store_true", help="check again the ones that failed last time")
    p.add_argument("--browser", action="store_true", help="open the JavaScript sites in a real browser (see top)")
    p.add_argument("--include-dead", action="store_true",
                   help="with --browser: also try the sites that could not be opened (some only block scripts)")
    p.add_argument("--merge", metavar="COMPANIES_JSON", help="add the companies whose jobs could be read")
    a = p.parse_args(argv)
    if a.browser:
        try:
            import playwright.sync_api  # noqa: F401
        except ImportError:
            print("Install the browser helper once:\n  pip install playwright\n  python -m playwright install chromium")
            return 1
        rows = load_no_jobs(a.out, a.include_dead)
        if not rows:
            print("Nothing to open in a browser: run  python probe_custom.py  first.")
            return 1
        if a.workers == 8:
            a.workers = 3                                       # a browser is heavy: 3 at a time
    else:
        rows = read_targets(a.out, a.extra)
    if a.limit:
        rows = rows[:a.limit]
    if not rows:
        print(f"Nothing to check: run triage_companies.py first (no {a.out}/report.csv).")
        return 1
    cache = os.path.join(a.out, "custom_browser_cache.json" if a.browser else "custom_cache.json")
    if a.fresh and os.path.exists(cache):
        os.remove(cache)
    records = tc.run(rows, cache, a.workers, retry_dead=a.retry, fn=probe_browser if a.browser else probe_one,
                     budget=150 if a.browser else tc.COMPANY_BUDGET)
    ready = [r for r in records if r["bucket"] == "ready"]
    prefix = "browser_" if a.browser else "custom_"
    with open(os.path.join(a.out, prefix + "report.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["company", "result", "reader", "link", "detail"])
        for r in records:
            w.writerow([r["company"], r["bucket"], r["ats"], r["entry_url"] or r["original_url"], r["detail"]])
    with open(os.path.join(a.out, prefix + "ready.json"), "w", encoding="utf-8") as f:
        json.dump([{"name": r["company"], "url": r["entry_url"]} for r in ready], f, indent=2, ensure_ascii=False)
    kinds = {}
    for r in records:
        kinds[r["bucket"]] = kinds.get(r["bucket"], 0) + 1
    print(f"\nChecked {len(records)}: {kinds.get('ready', 0)} readable | {kinds.get('no_jobs', 0)} page loads but job list "
          f"is built by JavaScript | {kinds.get('dead', 0)} could not be opened")
    print(f"{kinds.get('browser_only', 0)} show jobs only inside a browser (not added)")
    print(f"Files: {a.out}/{prefix}report.csv, {a.out}/{prefix}ready.json")
    if a.merge:
        added, there = ic.merge_into(a.merge, [{"name": r["company"], "url": r["entry_url"]} for r in ready])
        print(f"Merged into {a.merge}: {added} added, {there} already there. Restart the website.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
