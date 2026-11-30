"""Offline tests for dashboard_server.py  -  run:  python test_dashboard_server.py"""
from typing import Any
import json
import os
import re
import tempfile
import threading
import time

try:
    import flask  # noqa: F401
except ImportError:
    raise SystemExit("Flask is not installed. Run:  pip install flask")

import dashboard_server as _ds
ds: Any = _ds
import job_store as _store
store: Any = _store
import job_agent as _ja
ja: Any = _ja
import run_batch as _rb
rb: Any = _rb

PROFILE = {"roles": ["Software Engineer"], "max_exp": 2, "days": 3, "include_internships": True}


def job(title, n):
    return {"title": title, "location": "Pune", "url": f"https://a.com/{n}", "source": "greenhouse",
            "posted": "2026-10-16T05:00:00+00:00", "date_kind": "published", "description": "0-2 years of experience",
            "job_type": "full-time", "match": "exact", "experience": "fit", "note": "", "min_years": None}


def results(*jobs):
    return {"generated_at": "2026-10-16T06:00:00+00:00", "profile": PROFILE,
            "results": [{"company": "Acme", "role": "Software Engineer", "status": "found" if jobs else "no_role",
                         "scanned": 3, "jobs": list(jobs)},
                        {"company": "Down", "role": "Software Engineer", "status": "unreachable", "reason": "HTTP 403", "jobs": []}]}


def page_data(html):
    m = re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)
    assert m is not None, "the page has no data block"
    return json.loads(m.group(1))


def wait_done(client, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        s = client.get("/status").get_json()
        if not s["running"]:
            return s
        time.sleep(0.02)
    raise AssertionError("run did not finish")


def make(tmp, runner, min_gap=0):
    path, db = os.path.join(tmp, "results.json"), os.path.join(tmp, "jobs.db")
    return ds.create_app(results_path=path, runner=lambda: runner(path, db), min_gap=min_gap, db_path=db), path, db


def run_with(*jobs):
    """A fake search run: writes results.json and remembers the jobs, like the real refresh does."""
    def runner(path, db):
        data = results(*jobs)
        json.dump(data, open(path, "w"))
        store.ingest_run(db, data)
    return runner


def test_first_visit_shows_never_run_refresh_and_download():
    with tempfile.TemporaryDirectory() as tmp:
        app, _, _ = make(tmp, run_with())
        html = app.test_client().get("/").get_data(as_text=True)
        assert "Run search" in html and "/export.csv" in html and 'id="livebox"' in html
        data = page_data(html)
        assert data["never_run"] is True and data["jobs"] == [] and data["live"] is True
        assert app.test_client().get("/results.json").status_code == 404


def test_refresh_runs_in_background_and_the_page_shows_the_stored_jobs():
    with tempfile.TemporaryDirectory() as tmp:
        def slow(path, db):
            time.sleep(0.1)
            run_with(job("Engineer One", 1))(path, db)
        app, _, _ = make(tmp, slow)
        c = app.test_client()
        assert c.post("/refresh").get_json() == {"started": True}
        assert c.get("/status").get_json()["running"] is True
        assert c.post("/refresh").get_json()["started"] is False             # no double runs
        assert wait_done(c)["error"] is None
        data = page_data(c.get("/").get_data(as_text=True))
        assert not data.get("never_run") and [j["title"] for j in data["jobs"]] == ["Engineer One"]
        assert data["jobs"][0]["status"] == "new" and data["last_run"]["new_jobs"] == 1
        assert [r["status"] for r in data["results"]] == ["found", "unreachable"]   # the red 'could not check' panel still works


def test_second_run_shows_only_new_jobs_in_the_new_tab():
    with tempfile.TemporaryDirectory() as tmp:
        app, path, db = make(tmp, run_with(job("Old Job", 1)))
        c = app.test_client()
        c.post("/refresh"); wait_done(c)
        first = page_data(c.get("/").get_data(as_text=True))                   # you look at the dashboard
        assert {j["title"]: j["status"] for j in first["jobs"]} == {"Old Job": "new"}
        again = page_data(c.get("/").get_data(as_text=True))                   # a reload still shows it as New
        assert {j["title"]: j["status"] for j in again["jobs"]} == {"Old Job": "new"}
        store.ingest_run(db, results(job("Old Job", 1), job("Fresh Job", 2)))  # the next search finds one more job
        data = page_data(c.get("/").get_data(as_text=True))
        status = {j["title"]: j["status"] for j in data["jobs"]}
        assert status == {"Old Job": "seen", "Fresh Job": "new"}               # the old one moved out of the way
        assert data["last_run"]["new_jobs"] == 1 and data["last_run"]["archived"] == 1


def test_failed_run_is_reported_and_server_survives():
    with tempfile.TemporaryDirectory() as tmp:
        def runner(path, db):
            raise RuntimeError("portal exploded")
        app, _, _ = make(tmp, runner)
        c = app.test_client()
        c.post("/refresh")
        assert "portal exploded" in wait_done(c)["error"]
        assert c.get("/").status_code == 200


def test_rapid_second_click_is_ignored():
    with tempfile.TemporaryDirectory() as tmp:
        app, _, _ = make(tmp, run_with(job("J", 1)), min_gap=60)
        c = app.test_client()
        assert c.post("/refresh").get_json()["started"] is True
        wait_done(c)
        assert c.post("/refresh").get_json() == {"started": False, "reason": "a run just finished"}


def test_refresh_and_status_require_post():
    with tempfile.TemporaryDirectory() as tmp:
        app, _, _ = make(tmp, run_with())
        c = app.test_client()
        assert c.get("/refresh").status_code == 405 and c.get("/job/status").status_code == 405


def test_marking_jobs_applied_saved_skipped_is_saved_and_validated():
    with tempfile.TemporaryDirectory() as tmp:
        app, _, db = make(tmp, run_with(job("J1", 1), job("J2", 2)))
        c = app.test_client()
        c.post("/refresh"); wait_done(c)
        keys = {j["title"]: j["job_key"] for j in store.load_jobs(db)}
        ok = c.post("/job/status", json={"job_key": keys["J1"], "status": "applied"})
        assert ok.status_code == 200 and ok.get_json()["status"] == "applied"
        assert c.post("/job/status", json={"job_key": keys["J2"], "status": "saved"}).status_code == 200
        assert {j["title"]: j["status"] for j in store.load_jobs(db)} == {"J1": "applied", "J2": "saved"}
        assert c.post("/job/status", json={"job_key": keys["J1"], "status": "seen"}).status_code == 400     # system-only status
        assert c.post("/job/status", json={"job_key": "nope", "status": "applied"}).status_code == 400
        assert c.post("/job/status", data="job_key=x&status=applied").status_code == 400                     # not JSON
        assert c.post("/job/status", json=["x"]).status_code == 400


def test_clicks_from_other_websites_are_refused():
    with tempfile.TemporaryDirectory() as tmp:
        app, _, db = make(tmp, run_with(job("J1", 1)))
        c = app.test_client()
        c.post("/refresh"); wait_done(c)
        key = store.load_jobs(db)[0]["job_key"]
        evil = {"Origin": "https://evil.example.com"}
        assert c.post("/job/status", json={"job_key": key, "status": "applied"}, headers=evil).status_code == 403
        assert c.post("/refresh", headers=evil).status_code == 403
        assert store.load_jobs(db)[0]["status"] == "new"
        assert c.post("/job/status", json={"job_key": key, "status": "applied"},
                      headers={"Origin": "http://127.0.0.1:5000"}).status_code == 200
        assert c.post("/job/status", json={"job_key": key, "status": "new"},
                      headers={"Origin": "http://localhost:5000"}).status_code == 200


def test_export_csv_download():
    with tempfile.TemporaryDirectory() as tmp:
        app, _, _ = make(tmp, run_with(job("Caf\u00e9 Engineer", 1)))
        c = app.test_client()
        c.post("/refresh"); wait_done(c)
        r = c.get("/export.csv")
        assert r.status_code == 200 and "attachment" in r.headers["Content-Disposition"]
        assert r.data.startswith(b"\xef\xbb\xbf") and "Caf\u00e9 Engineer" in r.data.decode("utf-8")


def test_real_refresh_function_writes_results_and_remembers_jobs():
    with tempfile.TemporaryDirectory() as tmp:
        cpath, ppath, rpath, db = (os.path.join(tmp, n) for n in ("c.json", "p.json", "r.json", "jobs.db"))
        json.dump([{"name": "A", "slug": "a"}], open(cpath, "w"))
        json.dump({"roles": ["Software Engineer"]}, open(ppath, "w"))
        ja.search_company = lambda slug, role, max_exp, days, include_internships=True, grad_year=None, include_unspecified=False: {
            "company": slug, "status": "no_role", "scanned": 3, "jobs": []}
        data = rb.refresh(cpath, ppath, rpath, db_path=db)
        assert json.load(open(rpath))["results"][0]["status"] == "no_role"
        assert not os.path.exists(rpath + ".tmp") and data["profile"]["days"] == 3
        last = store.last_run(db)
        assert last is not None and last["run_id"] == 1



# ---------------------------------------------------------------- settings chosen on the dashboard
def settings(**changes):
    base = {"roles": ["Software Engineer", "Embedded Engineer"], "max_exp": 1, "days": 5, "include_internships": False,
            "grad_year": 2027, "include_unspecified_batch": False}
    base.update(changes)
    return base


def make_with_profile(tmp, runner, min_gap=0):
    paths = {n: os.path.join(tmp, n) for n in ("profile.json", "results.json", "jobs.db", "companies.json")}
    json.dump(PROFILE, open(paths["profile.json"], "w"))
    json.dump([{"name": n, "slug": n.lower()} for n in ("A", "B", "C")], open(paths["companies.json"], "w"))
    app = ds.create_app(companies_path=paths["companies.json"], profile_path=paths["profile.json"],
                        results_path=paths["results.json"], runner=runner, min_gap=min_gap, db_path=paths["jobs.db"])
    return app, paths


def saved_profile(paths):
    return json.load(open(paths["profile.json"]))


def test_normalize_settings_cleans_and_validates():
    current = {"roles": ["Old"], "max_exp": 2, "days": 3, "include_internships": True, "note": "keep me"}
    out = ds.normalize_settings({"roles": ["  Software   Engineer ", "software engineer", "", "VLSI Engineer"],
                                 "max_exp": "0", "days": 5, "include_internships": False}, current)
    assert out == {"roles": ["Software Engineer", "VLSI Engineer"], "max_exp": 0, "days": 5, "include_internships": False,
                   "grad_year": None, "include_unspecified_batch": False, "note": "keep me"}   # cleaned, de-duplicated, other keys kept
    good = settings()
    bad = [({**good, "roles": []}, "at least one role"), ({**good, "roles": ["  ", ""]}, "at least one role"),
           ({**good, "roles": "Software Engineer"}, "at least one role"), ({**good, "roles": [5]}, "must be text"),
           ({**good, "roles": [f"Role {i}" for i in range(16)]}, "at most 15"), ({**good, "roles": ["x" * 61]}, "too long"),
           ({**good, "max_exp": -1}, "between 0 and 10"), ({**good, "max_exp": 11}, "between 0 and 10"),
           ({**good, "max_exp": True}, "whole number"), ({**good, "max_exp": 1.5}, "whole number"),
           ({**good, "max_exp": None}, "whole number"), ({**good, "max_exp": "abc"}, "whole number"),
           ({**good, "days": 0}, "between 1 and 5"), ({**good, "days": 6}, "between 1 and 5"),
           ({**good, "grad_year": 1999}, "between 2024 and 2032"), ({**good, "grad_year": 2040}, "between 2024 and 2032"),
           ({**good, "grad_year": True}, "whole number"), ({**good, "grad_year": "soon"}, "whole number"),
           ({**good, "include_unspecified_batch": "yes"}, "on or off"),
           ({**good, "include_internships": "yes"}, "on or off"), ("nope", "missing"), (None, "missing")]
    for raw, message in bad:
        try:
            ds.normalize_settings(raw, current)
            raise AssertionError(f"should have refused: {raw}")
        except ValueError as e:
            assert message in str(e), (raw, str(e))


def test_settings_endpoint_saves_the_profile_and_refuses_bad_input():
    with tempfile.TemporaryDirectory() as tmp:
        app, paths = make_with_profile(tmp, lambda: None)
        c = app.test_client()
        ok = c.post("/settings", json={"settings": settings()})
        assert ok.status_code == 200 and ok.get_json()["saved"] is True
        assert saved_profile(paths) == settings()
        assert not os.path.exists(paths["profile.json"] + ".tmp")
        before = open(paths["profile.json"], "rb").read()
        assert c.post("/settings", json={"settings": settings(roles=[])}).status_code == 400
        assert c.post("/settings", data="x=1").status_code == 400
        assert c.post("/settings", json={"settings": settings()}, headers={"Origin": "https://evil.example.com"}).status_code == 403
        assert open(paths["profile.json"], "rb").read() == before                       # nothing changed by the refused requests


def test_run_search_saves_the_chosen_settings_and_the_run_uses_them():
    with tempfile.TemporaryDirectory() as tmp:
        seen = []
        holder = {}
        app, paths = make_with_profile(tmp, lambda: seen.append(saved_profile(holder["paths"])))
        holder["paths"] = paths
        c = app.test_client()
        assert c.post("/refresh", json={"settings": settings(roles=["Firmware Engineer"], max_exp=0)}).get_json() == {"started": True}
        wait_done(c)
        assert seen == [{"roles": ["Firmware Engineer"], "max_exp": 0, "days": 5, "include_internships": False,
                         "grad_year": 2027, "include_unspecified_batch": False}]


def test_invalid_settings_do_not_start_a_run_or_touch_the_profile():
    with tempfile.TemporaryDirectory() as tmp:
        started = []
        app, paths = make_with_profile(tmp, lambda: started.append(1))
        c = app.test_client()
        before = open(paths["profile.json"], "rb").read()
        r = c.post("/refresh", json={"settings": settings(days=99)})
        assert r.status_code == 400 and "between 1 and 5" in r.get_json()["error"]
        assert c.get("/status").get_json()["running"] is False and started == []
        assert open(paths["profile.json"], "rb").read() == before


def test_settings_cannot_change_under_a_running_search():
    with tempfile.TemporaryDirectory() as tmp:
        release = threading.Event()
        app, paths = make_with_profile(tmp, lambda: release.wait(5))
        c = app.test_client()
        assert c.post("/refresh").get_json() == {"started": True}
        before = open(paths["profile.json"], "rb").read()
        r = c.post("/refresh", json={"settings": settings(roles=["Data Analyst"])})
        assert r.get_json() == {"started": False, "reason": "already running"}
        assert open(paths["profile.json"], "rb").read() == before                       # the running search keeps its settings
        release.set()
        wait_done(c)


def test_changed_settings_skip_the_one_minute_wait_but_unchanged_ones_do_not():
    with tempfile.TemporaryDirectory() as tmp:
        runs = []
        app, _ = make_with_profile(tmp, lambda: runs.append(1), min_gap=60)
        c = app.test_client()
        assert c.post("/refresh", json={"settings": settings()}).get_json()["started"] is True
        wait_done(c)
        assert c.post("/refresh", json={"settings": settings()}).get_json() == {"started": False, "reason": "a run just finished"}
        assert c.post("/refresh", json={"settings": settings(days=4)}).get_json()["started"] is True       # a real change: run now
        wait_done(c)
        assert len(runs) == 2


def test_status_reports_progress_while_running():
    with tempfile.TemporaryDirectory() as tmp:
        release = threading.Event()
        holder = {}

        def runner():
            holder["app"].report_progress(3, 12)
            release.wait(5)

        app, _ = make_with_profile(tmp, runner)
        holder["app"] = app
        c = app.test_client()
        c.post("/refresh")
        end = time.time() + 5
        while time.time() < end and c.get("/status").get_json()["total"] == 0:
            time.sleep(0.02)
        s = c.get("/status").get_json()
        assert (s["running"], s["done"], s["total"]) == (True, 3, 12)
        release.set()
        wait_done(c)


def test_a_real_run_searches_every_company_for_every_chosen_role_and_counts_them():
    seen = []

    def fake_search(slug, role, max_exp, days, include_internships=True, grad_year=None, include_unspecified=False):
        seen.append((slug, role, max_exp, days, include_internships, grad_year, include_unspecified))
        return {"company": slug, "status": "no_role", "scanned": 1, "jobs": []}

    ja.search_company = fake_search
    with tempfile.TemporaryDirectory() as tmp:
        app, paths = make_with_profile(tmp, None)                                        # None = the real search runner
        c = app.test_client()
        r = c.post("/refresh", json={"settings": settings(roles=["Software Engineer", "VLSI Engineer"], max_exp=3, days=2, include_internships=True, include_unspecified_batch=True)})
        assert r.get_json() == {"started": True}
        s = wait_done(c)
        assert s["error"] is None and (s["done"], s["total"]) == (6, 6)                  # 3 companies x 2 roles
        assert sorted(seen) == sorted((slug, role, 3, 2, True, 2027, True) for slug in "abc" for role in ("Software Engineer", "VLSI Engineer"))
        assert store.last_run(paths["jobs.db"]) is not None


def test_graduation_year_settings_can_be_any_year_or_a_specific_year():
    current = {"roles": ["x"], "max_exp": 2, "days": 3, "include_internships": True, "grad_year": 2027, "include_unspecified_batch": False}
    base = {"roles": ["Software Engineer"], "max_exp": 1, "days": 3, "include_internships": True}
    assert ds.normalize_settings({**base, "grad_year": "2028"}, current)["grad_year"] == 2028      # a <select> sends text
    for none in (None, "", "any"):
        assert ds.normalize_settings({**base, "grad_year": none}, current)["grad_year"] is None      # no graduation-year filtering
    kept = ds.normalize_settings(base, current)                                                      # an older page that does not send it
    assert kept["grad_year"] == 2027 and kept["include_unspecified_batch"] is False
    assert ds.normalize_settings({**base, "include_unspecified_batch": True}, current)["include_unspecified_batch"] is True


def test_role_groups_cover_software_ece_and_general_without_duplicates():
    groups = {g["group"]: g["roles"] for g in ds.ROLE_GROUPS}
    assert set(groups) == {"Software", "ECE / hardware", "General (any branch)"}
    for role in ("Software Engineer", "Full Stack Developer", "DevOps Engineer", "Data Analyst"):
        assert role in groups["Software"]
    for role in ("Embedded Engineer", "VLSI Engineer", "Design Verification Engineer", "FPGA Engineer", "RF Engineer", "PCB Design Engineer"):
        assert role in groups["ECE / hardware"]
    for role in ("Intern", "Graduate Engineer Trainee", "Management Trainee"):
        assert role in groups["General (any branch)"]
    assert len(ds.ROLE_PRESETS) == len(set(ds.ROLE_PRESETS)) and max(len(r) for r in ds.ROLE_PRESETS) <= ds.MAX_ROLE_LENGTH


def test_page_carries_the_saved_settings_the_role_choices_and_the_company_count():
    with tempfile.TemporaryDirectory() as tmp:
        app, paths = make_with_profile(tmp, lambda: None)
        c = app.test_client()
        first = page_data(c.get("/").get_data(as_text=True))                             # before any run
        assert first["never_run"] is True and first["companies_count"] == 3
        assert first["settings"]["roles"] == ["Software Engineer"] and "Embedded Engineer" in first["presets"]
        assert first["settings"]["grad_year"] == 2027 and first["settings"]["include_unspecified_batch"] is False    # the default is 2027
        assert [g["group"] for g in first["role_groups"]] == ["Software", "ECE / hardware", "General (any branch)"]
        assert len(first["presets"]) == len(set(first["presets"])) >= 50 and "VLSI Engineer" in first["presets"]
        c.post("/settings", json={"settings": settings()})
        again = page_data(c.get("/").get_data(as_text=True))
        assert again["settings"] == settings()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
    print("All server tests passed.")
