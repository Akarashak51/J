"""Tests for job_store.py  -  run:  python test_job_store.py"""
from typing import Any
import contextlib
import csv
import io
import os
import tempfile
import threading

import job_store as _js
js: Any = _js


def job(title, url, **extra):
    base = {"title": title, "location": "Pune", "url": url, "source": "greenhouse", "posted": "2026-10-16T05:00:00+00:00",
            "date_kind": "published", "description": "0-2 years of experience", "job_type": "full-time",
            "match": "exact", "experience": "fit", "note": "", "min_years": None}
    base.update(extra)
    return base


def run(*pairs, unreachable: tuple[str, ...] = ()):
    """pairs: (company, role, [jobs]) -> a results dict shaped like run_batch's."""
    results = [{"company": c, "role": r, "status": "found" if j else "no_role", "scanned": 5, "jobs": j} for c, r, j in pairs]
    results += [{"company": c, "role": "Software Engineer", "status": "unreachable", "reason": "x", "jobs": []} for c in unreachable]
    return {"generated_at": "2026-10-16T06:00:00+00:00", "profile": {}, "results": results}


def statuses(db):
    return {j["title"]: j["status"] for j in js.load_jobs(db)}


def test_job_key_ignores_tracking_noise_but_not_real_ids():
    a = js.job_key("https://Stripe.com/jobs/search?gh_jid=123&utm_source=x&gh_src=abc#top")
    b = js.job_key("https://stripe.com/jobs/search?gh_jid=123")
    assert a == b == "https://stripe.com/jobs/search?gh_jid=123"
    assert js.job_key("https://stripe.com/jobs/search?gh_jid=124") != a                   # a different job id is a different job
    assert js.job_key("https://x.com/job/1/") == js.job_key("https://x.com/job/1")        # trailing slash
    assert js.job_key("", "Acme", "Engineer", "Pune") == "acme|engineer|pune"


def test_same_job_found_by_two_roles_is_one_job():
    data = run(("A", "Software Engineer", [job("SE", "https://a.com/1")]),
               ("A", "Embedded Engineer", [job("SE", "https://a.com/1?utm_source=z")]))
    flat = js.flatten_results(data)
    assert len(flat) == 1 and flat[0]["roles"] == ["Software Engineer", "Embedded Engineer"]


def test_a_job_is_new_only_once():
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "jobs.db")
        first = js.ingest_run(db, run(("A", "Software Engineer", [job("J1", "https://a.com/1"), job("J2", "https://a.com/2")])))
        assert (first["found"], first["new"], first["total"]) == (2, 2, 2)
        second = js.ingest_run(db, run(("A", "Software Engineer", [job("J1", "https://a.com/1"), job("J2", "https://a.com/2")])))
        assert (second["found"], second["new"], second["total"]) == (2, 0, 2)             # nothing new the second time
        assert {j["title"]: j["times_seen"] for j in js.load_jobs(db)} == {"J1": 2, "J2": 2}


def test_new_jobs_are_archived_only_after_they_were_shown():
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "jobs.db")
        js.ingest_run(db, run(("A", "Software Engineer", [job("J1", "https://a.com/1")])))
        # run 2 happens BEFORE the dashboard ever displayed J1 -> it must stay New, not vanish
        r2 = js.ingest_run(db, run(("A", "Software Engineer", [job("J1", "https://a.com/1"), job("J2", "https://a.com/2")])))
        assert r2["archived"] == 0 and statuses(db) == {"J1": "new", "J2": "new"}
        assert js.mark_shown(db) == 2                                                     # the dashboard displays both
        assert js.mark_shown(db) == 0                                                     # showing again changes nothing
        assert statuses(db) == {"J1": "new", "J2": "new"}                                 # a page reload still shows them
        r3 = js.ingest_run(db, run(("A", "Software Engineer", [job("J1", "https://a.com/1"), job("J3", "https://a.com/3")])))
        assert r3["archived"] == 2 and r3["new"] == 1
        assert statuses(db) == {"J1": "seen", "J2": "seen", "J3": "new"}                  # only J3 is new now
        js.ingest_run(db, run(("A", "Software Engineer", [job("J1", "https://a.com/1")])))
        assert statuses(db)["J1"] == "seen"                                               # a seen job never becomes new again


def test_your_decisions_survive_new_runs():
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "jobs.db")
        js.ingest_run(db, run(("A", "Software Engineer", [job("J1", "https://a.com/1"), job("J2", "https://a.com/2"), job("J3", "https://a.com/3")])))
        js.mark_shown(db)
        keys = {j["title"]: j["job_key"] for j in js.load_jobs(db)}
        js.set_status(db, keys["J1"], "applied")
        js.set_status(db, keys["J2"], "saved")
        js.ingest_run(db, run(("A", "Software Engineer", [job("J1", "https://a.com/1")])))
        assert statuses(db) == {"J1": "applied", "J2": "saved", "J3": "seen"}              # applied/saved are never auto-changed
        js.set_status(db, keys["J1"], "new")                                              # undo works
        assert statuses(db)["J1"] == "new"
        for bad_status, bad_key in (("seen", keys["J1"]), ("hacked", keys["J1"]), ("applied", "no-such-job")):
            try:
                js.set_status(db, bad_key, bad_status)
                raise AssertionError("should have been refused")
            except ValueError:
                pass


def test_closed_jobs_are_flagged_and_details_are_kept_out_of_the_page_data():
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "jobs.db")
        js.ingest_run(db, run(("A", "Software Engineer", [job("Old", "https://a.com/1"), job("Stay", "https://a.com/2", description="")])))
        js.ingest_run(db, run(("A", "Software Engineer", [job("Stay", "https://a.com/2", description="")])))
        by = {j["title"]: j for j in js.load_jobs(db)}
        assert by["Old"]["still_listed"] is False and by["Stay"]["still_listed"] is True    # gone from the portal -> may be closed
        assert "description" not in by["Old"] and by["Old"]["desc_read"] is True and by["Stay"]["desc_read"] is False
        assert by["Old"]["age_text"].endswith("(published)") and by["Old"]["roles"] == ["Software Engineer"]


def test_run_summary_is_recorded_and_backup_is_kept():
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "jobs.db")
        js.ingest_run(db, run(("A", "Software Engineer", [job("J1", "https://a.com/1")]), ("B", "Software Engineer", []), unreachable=("C", "D")))
        assert not os.path.exists(db + ".bak")                                             # nothing to back up on the very first run
        js.ingest_run(db, run(("A", "Software Engineer", [])))
        assert os.path.exists(db + ".bak")
        lr = js.last_run(db)
        assert lr is not None
        assert lr["run_id"] == 2 and lr["found"] == 0 and lr["companies"] == 1
        assert js.counts(db) == {"new": 1, "applied": 0, "saved": 0, "skipped": 0, "seen": 0}


def test_missing_database_is_handled():
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "nope.db")
        assert js.load_jobs(db) == [] and js.last_run(db) is None and js.mark_shown(db) == 0
        assert not os.path.exists(db)                                                      # reading never creates the file


def test_export_csv():
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "jobs.db")
        data = run(("A", "Software Engineer", [job("Caf\u00e9 Engineer, Senior-ish", "https://a.com/1")]),
                   ("A", "Embedded Engineer", [job("Caf\u00e9 Engineer, Senior-ish", "https://a.com/1")]))
        js.ingest_run(db, data)
        rows = list(csv.DictReader(io.StringIO(js.export_csv_text(db))))
        assert len(rows) == 1 and rows[0]["title"] == "Caf\u00e9 Engineer, Senior-ish"        # commas and accents survive
        assert rows[0]["roles"] == "Software Engineer, Embedded Engineer" and rows[0]["status"] == "new"
        assert "description" not in rows[0]


def test_threads_writing_at_the_same_time_do_not_lock_each_other_out():
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "jobs.db")
        js.ingest_run(db, run(("A", "Software Engineer", [job(f"J{i}", f"https://a.com/{i}") for i in range(30)])))
        key = js.load_jobs(db)[0]["job_key"]
        errors = []

        def clicker():
            try:
                for i in range(25):
                    js.set_status(db, key, ("applied", "saved")[i % 2])
                    js.mark_shown(db)
            except Exception as e:
                errors.append(e)

        def runner():
            try:
                for _ in range(3):
                    js.ingest_run(db, run(("A", "Software Engineer", [job(f"J{i}", f"https://a.com/{i}") for i in range(30)])))
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=clicker) for _ in range(3)] + [threading.Thread(target=runner)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert errors == [] and js.counts(db)["new"] + js.counts(db)["applied"] + js.counts(db)["saved"] + js.counts(db)["seen"] == 30


def test_apply_link_and_graduation_verdict_are_stored_and_exported():
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "jobs.db")
        data = run(("A", "Software Engineer", [
            job("With link", "https://a.com/1", apply_url="https://a.com/1/apply", batch="yes", batch_note="2027 graduates welcome"),
            job("Plain", "https://a.com/2")]))
        js.ingest_run(db, data)
        by = {j["title"]: j for j in js.load_jobs(db)}
        assert by["With link"]["apply_url"] == "https://a.com/1/apply" and by["With link"]["batch"] == "yes"
        assert by["With link"]["batch_note"] == "2027 graduates welcome"
        assert by["Plain"]["apply_url"] == "https://a.com/2" and by["Plain"]["batch"] == ""       # falls back to the job page
        js.ingest_run(db, run(("A", "Software Engineer", [job("With link", "https://a.com/1", apply_url="https://a.com/1/new-apply",
                                                              batch="internship", batch_note="")])))
        again = {j["title"]: j for j in js.load_jobs(db)}["With link"]
        assert again["apply_url"].endswith("/new-apply") and again["batch"] == "internship"       # refreshed on every sighting
        rows = list(csv.DictReader(io.StringIO(js.export_csv_text(db))))
        assert {"apply_url", "batch", "batch_note"} <= set(rows[0]) and rows[0]["apply_url"]


def test_one_job_can_be_read_back_with_its_full_description():
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "jobs.db")
        jd = "About the role.\n\n\u2022 Write Python\n\u2022 Review code"
        js.ingest_run(db, run(("A", "Software Engineer", [job("With JD", "https://a.com/1", description=jd, apply_url="https://a.com/1/apply"),
                                                           job("No JD", "https://a.com/2", description="")])))
        keys = {j["title"]: j["job_key"] for j in js.load_jobs(db)}
        full = js.get_job(db, keys["With JD"])
        assert full is not None and full["description"] == jd                                   # line breaks and bullets survive storage
        assert full["apply_url"] == "https://a.com/1/apply" and full["roles"] == ["Software Engineer"] and full["age_text"]
        assert "description" not in js.load_jobs(db)[0]                                          # the page data stays small
        assert js.get_job(db, "nope") is None and js.get_job(os.path.join(tmp, "missing.db"), "x") is None
        none = js.get_job(db, keys["No JD"])
        assert none is not None and none["description"] == "" and none["apply_url"] == "https://a.com/2"
        js.set_description(db, keys["No JD"], "Fetched later")
        filled = js.get_job(db, keys["No JD"])
        assert filled is not None and filled["description"] == "Fetched later"
        js.ingest_run(db, run(("A", "Software Engineer", [job("No JD", "https://a.com/2", description="")])))   # seen again, still unread
        again = js.get_job(db, keys["No JD"])
        assert again is not None and again["description"] == "Fetched later"                      # an unread sighting never erases a saved JD
        js.ingest_run(db, run(("A", "Software Engineer", [job("No JD", "https://a.com/2", description="Updated text")])))
        updated = js.get_job(db, keys["No JD"])
        assert updated is not None and updated["description"] == "Updated text"                   # but a real new text replaces it


def test_jobs_that_name_your_graduation_year_come_first():
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "jobs.db")
        js.ingest_run(db, run(("A", "Software Engineer", [
            job("Unspecified exact", "https://a.com/1", batch="unspecified", match="exact"),
            job("Internship exact", "https://a.com/2", batch="internship", match="exact"),
            job("Names 2027 related", "https://a.com/3", batch="yes", match="related"),
            job("Names 2027 exact", "https://a.com/4", batch="yes", match="exact"),
            job("Unverified", "https://a.com/5", batch="unverified", match="exact"),
            job("No filter used", "https://a.com/6", batch="", match="exact")])))
        assert [j["title"] for j in js.load_jobs(db)] == ["Names 2027 exact", "Names 2027 related", "Internship exact",
                                                           "Unverified", "Unspecified exact", "No filter used"]


def test_an_old_database_is_upgraded_without_losing_anything():
    import sqlite3
    old_schema = """
    CREATE TABLE jobs (job_key TEXT PRIMARY KEY, title TEXT NOT NULL, company TEXT NOT NULL, location TEXT, url TEXT,
        source TEXT, job_type TEXT, match TEXT, experience TEXT, min_years INTEGER, date_kind TEXT, posted TEXT,
        description TEXT, note TEXT, roles TEXT, status TEXT NOT NULL DEFAULT 'new', first_seen TEXT NOT NULL,
        last_seen TEXT NOT NULL, first_run INTEGER, last_run INTEGER, times_seen INTEGER NOT NULL DEFAULT 1,
        shown_at TEXT, status_changed TEXT);
    CREATE TABLE runs (run_id INTEGER PRIMARY KEY AUTOINCREMENT, finished_at TEXT, companies INTEGER, found INTEGER,
        new_jobs INTEGER, archived INTEGER, unreachable INTEGER);
    """
    with tempfile.TemporaryDirectory() as tmp:
        db = os.path.join(tmp, "jobs.db")
        con = sqlite3.connect(db)
        con.executescript(old_schema)
        con.execute("INSERT INTO runs(finished_at, found) VALUES ('2026-10-01T00:00:00+00:00', 1)")
        con.execute("INSERT INTO jobs(job_key, title, company, url, roles, status, first_seen, last_seen, first_run, last_run, posted, date_kind) "
                    "VALUES ('https://old.com/1', 'Old Job', 'Old Co', 'https://old.com/1', '[\"Software Engineer\"]', 'applied', "
                    "'2026-10-01T00:00:00+00:00', '2026-10-01T00:00:00+00:00', 1, 1, '2026-10-01T00:00:00+00:00', 'published')")
        con.commit()
        con.close()
        old = js.load_jobs(db)[0]                                                               # opening the file upgrades it
        assert old["title"] == "Old Job" and old["status"] == "applied"                          # nothing lost
        assert old["apply_url"] == "https://old.com/1" and old["batch"] == "" and old["batch_note"] == ""
        js.ingest_run(db, run(("A", "Software Engineer", [job("New Job", "https://a.com/1", batch="yes")])))
        assert {j["title"]: j["status"] for j in js.load_jobs(db)} == {"Old Job": "applied", "New Job": "new"}
        con = sqlite3.connect(db)
        assert {"apply_url", "batch", "batch_note"} <= {r[1] for r in con.execute("PRAGMA table_info(jobs)")}
        con.close()


def test_command_line_stats_export_and_import():
    cwd = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                assert js.main(["stats"]) == 1 and "No jobs.db yet" in out.getvalue()
            import json
            json.dump(run(("A", "Software Engineer", [job("J1", "https://a.com/1")])), open("results.json", "w"))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                assert js.main(["import", "results.json"]) == 0
                assert js.main(["stats"]) == 0
                assert js.main(["export", "out.csv"]) == 0
            text = out.getvalue()
            assert "1 new" in text and "1 jobs stored: 1 new" in text
            assert open("out.csv", "rb").read().startswith(b"\xef\xbb\xbf")                # BOM so Excel shows accents correctly
            assert js.main(["import", "missing.json"]) == 1
        finally:
            os.chdir(cwd)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
    print("All job-store tests passed.")
