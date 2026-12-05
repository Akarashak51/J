"""Tests for clean_companies.py  -  run:  python test_clean_companies.py"""
import csv
import json
import os
import tempfile

import clean_companies as cc
import custom_portal as cp
import job_agent as ja

GOOD = """<script type="application/ld+json">{"@graph":[{"@type":"JobPosting","title":"Embedded Software Engineer","url":"/j/1"},
{"@type":"JobPosting","title":"Data Analyst","url":"/j/2"}]}</script>"""
MENU = '<a href="/careers/team/ourstory">Our story and values</a><a href="/careers/team/press">Press and media room</a><a href="/careers/team/blog">Company blog posts</a>'


def write(path, header, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def test_removes_unapproved_guesses_and_junk_but_keeps_good_and_unreachable():
    d = tempfile.mkdtemp()
    H = ["company", "bucket", "ats", "entry_url", "evidence", "detail", "original_url", "approve"]
    write(os.path.join(d, "guesses_to_confirm.csv"), H[:7], [
        ["TCS", "guess", "greenhouse", "https://boards.greenhouse.io/tcs", "", "", "u1"],
        ["Meesho", "guess", "lever", "https://jobs.lever.co/meesho", "", "", "u2"]])
    write(os.path.join(d, "review.csv"), H, [
        ["TCS", "", "", "https://boards.greenhouse.io/tcs", "", "", "u1", "no"],
        ["Meesho", "", "", "https://jobs.lever.co/meesho", "", "", "u2", "yes"]])
    comp = os.path.join(d, "companies.json")
    json.dump([{"name": "TCS", "url": "https://boards.greenhouse.io/tcs"},
               {"name": "Meesho", "url": "https://jobs.lever.co/meesho"},
               {"name": "Stripe", "url": "https://boards.greenhouse.io/stripe"},
               {"name": "Good Co", "url": "https://good.example/careers"},
               {"name": "Menu Co", "url": "https://menu.example/careers"},
               {"name": "Down Co", "url": "https://down.example/careers"}], open(comp, "w"))
    pages = {"https://good.example/careers": GOOD, "https://menu.example/careers": MENU}

    def fake(url):
        if url in pages:
            return url, pages[url]
        raise ja.PortalError("URLError: down")
    real = cp._text
    cp._text = fake
    try:
        assert cc.main(["--companies", comp, "--out", d, "--workers", "2"]) == 0
    finally:
        cp._text = real
    assert [c["name"] for c in json.load(open(comp))] == ["Meesho", "Stripe", "Good Co", "Down Co"]
    assert os.path.exists(comp + ".before_clean") and len(json.load(open(comp + ".before_clean"))) == 6
    why = {r["company"]: r["why removed"] for r in csv.DictReader(open(os.path.join(d, "clean_report.csv"), encoding="utf-8-sig"))}
    assert set(why) == {"TCS", "Menu Co"}


def test_quality_gate():
    J = lambda *t: [ja.Job(title=x, company="c", location="", url="u", source="custom", posted=None, date_kind="unknown", description="") for x in t]
    assert cp.plausible_jobs(J("Software Engineer", "Senior Data Analyst", "Our story"))
    assert not cp.plausible_jobs(J("Our story", "Press room", "Contact us"))
    assert not cp.plausible_jobs(J("Software Engineer"))


if __name__ == "__main__":
    test_removes_unapproved_guesses_and_junk_but_keeps_good_and_unreachable()
    test_quality_gate()
    print("PASS")
