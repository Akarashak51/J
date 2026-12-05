"""Tests for custom_portal.py and probe_custom.py  -  run:  python test_custom_portal.py"""
import csv
import json
import os
import tempfile

import custom_portal as cp
import job_agent as ja
import probe_custom as pc

JSONLD = """<html><script type="application/ld+json">{"@context":"https://schema.org","@graph":[
{"@type":"JobPosting","title":"Embedded Software Engineer","datePosted":"2026-11-30","url":"/jobs/11",
 "description":"<p>Write firmware. 0-2 years.</p>","hiringOrganization":{"name":"Acme"},
 "jobLocation":{"@type":"Place","address":{"addressLocality":"Pune","addressCountry":"IN"}}},
{"@type":"JobPosting","title":"Remote Data Analyst","jobLocationType":"TELECOMMUTE","url":"/jobs/12"}]}</script></html>"""

LINKS = """<html><nav><a href="/careers">Careers</a><a href="/about">About us</a></nav>
<a href="/careers/jobs/1001-software-engineer">Software Engineer</a>
<a href="/careers/jobs/1002-hardware-engineer"><span>Hardware Engineer</span></a>
<a href="/careers/jobs/1003-qa-engineer">QA Engineer</a><a href="/careers/jobs/1003-qa-engineer">QA Engineer</a>
<a href="/blog/post-about-life">A very long blog post about our life</a><a href="/jobs/apply">Apply now</a></html>"""

SPA = "<html><body><div id=root></div><script src=app.js></script></body></html>"


def with_page(page, fn):
    real = cp._text
    cp._text = lambda url: (url, page)
    try:
        return fn()
    finally:
        cp._text = real


def test_schema_org_jobs_are_read_with_location_and_date():
    jobs = with_page(JSONLD, lambda: cp.fetch_custom("https://acme.example/careers"))
    assert [j.title for j in jobs] == ["Embedded Software Engineer", "Remote Data Analyst"]
    assert jobs[0].location == "Pune, IN" and jobs[0].posted is not None and "firmware" in jobs[0].description
    assert jobs[0].url == "https://acme.example/jobs/11" and jobs[1].location == "Remote"


def test_a_list_of_job_links_is_read_but_navigation_and_blogs_are_not():
    jobs = with_page(LINKS, lambda: cp.fetch_custom("https://acme.example/careers"))
    assert [j.title for j in jobs] == ["Software Engineer", "Hardware Engineer", "QA Engineer"]


def test_two_links_or_an_empty_javascript_page_give_zero_jobs_not_an_error():
    two = '<a href="/jobs/1-aaaa-bbbb">Software Engineer</a><a href="/jobs/2-cccc-dddd">Data Scientist</a>'
    assert len(with_page(two, lambda: cp.fetch_custom("https://x.example/c"))) == 0
    assert len(with_page(SPA, lambda: cp.fetch_custom("https://x.example/c"))) == 0


def test_detect_picks_the_right_reader():
    assert cp.detect("https://edel.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1")["ats"] == "oracle"
    assert cp.detect("https://jobs.smartrecruiters.com/Acme")["ats"] == "smartrecruiters"
    assert cp.detect("https://apply.workable.com/acme/")["ats"] == "workable"
    assert cp.detect("https://acme.example/careers")["ats"] == "custom"


def test_oracle_smartrecruiters_workable_feeds():
    real_get, real_post = ja.http_get_json, ja.http_post_json
    try:
        seen = []

        def fake_get(url):
            seen.append(url)
            if "oraclecloud" in url:
                return {"items": [{"requisitionList": [{"Id": "55", "Title": "Software Engineer", "PrimaryLocation": "Bengaluru, India",
                                                        "PostedDate": "2026-11-20"}]}]}
            return {"content": [{"id": "9", "name": "Data Engineer", "releasedDate": "2026-11-01T00:00:00Z",
                                 "location": {"city": "Pune", "country": "in"}}]}
        ja.http_get_json = fake_get
        ja.http_post_json = lambda url, payload: {"results": [{"shortcode": "AB1", "title": "QA Engineer",
                                                              "location": {"city": "Noida", "country": "India"}}]}
        o = cp.fetch_oracle("https://e.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_7")
        assert o[0].url.endswith("/sites/CX_7/job/55") and "siteNumber=CX_7" in seen[0] and o[0].location == "Bengaluru, India"
        s = cp.fetch_smartrecruiters("https://jobs.smartrecruiters.com/Acme")
        assert s[0].location == "Pune, IN" and s[0].url == "https://jobs.smartrecruiters.com/Acme/9"
        w = cp.fetch_workable("https://apply.workable.com/acme/")
        assert w[0].title == "QA Engineer" and w[0].url == "https://apply.workable.com/acme/j/AB1/"
    finally:
        ja.http_get_json, ja.http_post_json = real_get, real_post


def test_search_url_now_searches_a_custom_page_and_filters_by_role_and_country():
    real = cp._text
    cp._text = lambda url: (url, JSONLD)
    ja.clear_board_cache()
    try:
        res = ja.search_url("https://acme.example/careers", "Embedded Engineer", 2, 3650,
                            geo_opts={"countries": ["India"], "include_remote": False, "include_unknown_location": False})
        assert res["status"] == "found" and res["jobs"][0].title == "Embedded Software Engineer"
        assert ja.search_url("not a link", "x", 2, 3)["status"] == "unreachable"
    finally:
        cp._text = real
        ja.clear_board_cache()


def test_probe_adds_only_companies_whose_jobs_were_read():
    d = tempfile.mkdtemp()
    with open(os.path.join(d, "report.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["company", "bucket", "ats", "entry_url", "evidence", "detail", "original_url"])
        w.writerow(["Good Co", "custom_alive", "", "", "", "", "https://good.example/careers"])
        w.writerow(["Spa Co", "custom_alive", "", "", "", "", "https://spa.example/careers"])
        w.writerow(["Down Co", "dead", "", "", "", "", "https://down.example/careers"])
        w.writerow(["Already", "ready", "lever", "https://jobs.lever.co/x", "", "", "https://x"])
    pages = {"https://good.example/careers": JSONLD, "https://spa.example/careers": SPA}

    def fake(url):
        if url in pages:
            return url, pages[url]
        raise ja.PortalError("URLError: down")
    real = cp._text
    cp._text = fake
    try:
        comp = os.path.join(d, "companies.json")
        json.dump([], open(comp, "w"))
        assert pc.main(["--out", d, "--extra", "--workers", "2", "--merge", comp]) == 0
        assert json.load(open(comp)) == [{"name": "Good Co", "url": "https://good.example/careers"}]
        rep = {r["company"]: r["result"] for r in csv.DictReader(open(os.path.join(d, "custom_report.csv"), encoding="utf-8-sig"))}
        assert rep == {"Good Co": "ready", "Spa Co": "no_jobs", "Down Co": "dead"}
    finally:
        cp._text = real


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
    print("All custom portal tests passed.")
