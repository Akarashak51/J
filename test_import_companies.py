"""Tests for import_companies.py  -  run:  python test_import_companies.py"""
import csv
import json
import os
import tempfile

import import_companies as ic

HEADER = ["company_name", "original_url", "final_verified_url", "status", "tier", "category", "source", "note"]


def make_csv(rows):
    d = tempfile.mkdtemp()
    path = os.path.join(d, "master.csv")
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=HEADER)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in HEADER})
    return d, path


ROWS = [
    {"company_name": "Intel", "original_url": "https://intel.com/jobs", "final_verified_url": "https://intel.wd1.myworkdayjobs.com/External", "status": "FIXED_URL"},
    {"company_name": "Mabl", "original_url": "https://job-boards.greenhouse.io/mabl", "status": "VERIFIED_OK"},
    {"company_name": "Own Site Ltd", "original_url": "https://own.example/careers", "final_verified_url": "https://own.example/careers/", "status": "VERIFIED_OK"},
    {"company_name": "Blocked Co", "original_url": "https://blocked.example/careers", "status": "BOT_PROTECTED_OK"},
    {"company_name": "Gone Inc", "original_url": "https://gone.example", "status": "SHUT_DOWN_OR_INACTIVE"},
    {"company_name": "Bought Co", "original_url": "https://bought.example", "status": "ACQUIRED_OR_MERGED"},
    {"company_name": "No Link", "original_url": "", "final_verified_url": "", "status": "VERIFIED_OK"},
    {"company_name": "intel", "original_url": "https://dup.example", "status": "VERIFIED_OK"},      # same name again: ignored
]


def test_rows_are_sorted_into_direct_triage_and_skipped():
    direct, rest, skipped = ic.split_rows(ROWS)
    assert [d["name"] for d in direct] == ["Intel", "Mabl"]
    assert direct[0]["url"] == "https://intel.wd1.myworkdayjobs.com/External"        # the corrected link wins
    assert [r["company_name"] for r in rest] == ["Own Site Ltd", "Blocked Co"]
    assert sorted(s["company_name"] for s in skipped) == ["Bought Co", "Gone Inc", "No Link"]


def test_main_writes_files_merges_without_duplicates_and_makes_a_backup():
    d, path = make_csv(ROWS)
    companies = os.path.join(d, "companies.json")
    json.dump([{"name": "Stripe", "slug": "stripe"}, {"name": "Mabl", "url": "https://job-boards.greenhouse.io/mabl"}], open(companies, "w"))
    assert ic.main([path, "--companies", companies, "--out", d]) == 0
    merged = json.load(open(companies))
    assert [c["name"] for c in merged] == ["Stripe", "Mabl", "Intel"]                # Mabl was already there
    assert os.path.exists(companies + ".bak") and len(json.load(open(companies + ".bak"))) == 2
    triage = list(csv.DictReader(open(os.path.join(d, "master_for_triage.csv"), encoding="utf-8-sig")))
    assert [r["company_name"] for r in triage] == ["Own Site Ltd", "Blocked Co"]
    assert triage[0]["original_url"] == "https://own.example/careers/" and triage[1]["status_code"] == "403"
    assert {"company_name", "original_url"} <= set(triage[0])                         # what triage_companies.py requires
    assert ic.main([path, "--companies", companies, "--out", d]) == 0                  # running twice adds nothing
    assert len(json.load(open(companies))) == 3


def test_no_merge_leaves_companies_alone_and_bad_files_are_reported():
    d, path = make_csv(ROWS)
    companies = os.path.join(d, "companies.json")
    json.dump([], open(companies, "w"))
    assert ic.main([path, "--companies", companies, "--out", d, "--no-merge"]) == 0
    assert json.load(open(companies)) == []
    bad = os.path.join(d, "bad.csv")
    open(bad, "w").write("a,b\n1,2\n")
    assert ic.main([bad]) == 1 and ic.main([os.path.join(d, "missing.csv")]) == 1


def test_the_output_is_accepted_by_the_triage_reader():
    import triage_companies as tc
    d, path = make_csv(ROWS)
    ic.main([path, "--companies", os.path.join(d, "c.json"), "--out", d, "--no-merge"])
    rows = tc.read_rows(os.path.join(d, "master_for_triage.csv"))
    assert len(rows) == 2 and rows[0]["company_name"] == "Own Site Ltd"
    offline = tc.triage_one(rows[1], offline=True)
    assert offline["bucket"] != "ready"                                              # no false "ready" for a custom page


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
    print("All import tests passed.")
