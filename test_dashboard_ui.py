"""Real-browser test of the dashboard  -  run:  python test_dashboard_ui.py
Needs:  pip install playwright  and  playwright install chromium   (skipped automatically if not available)"""
from typing import Any
# pyright: reportMissingImports=false
import json
import os
import tempfile
import threading
import time

try:
    from playwright.sync_api import sync_playwright
    from werkzeug.serving import make_server
except ImportError:
    raise SystemExit("SKIPPED: playwright is not installed (this test is optional)")

import dashboard_server as _ds
ds: Any = _ds
import job_store as _store
store: Any = _store

PROFILE = {"roles": ["Software Engineer", "Embedded Engineer"], "max_exp": 2, "days": 3, "include_internships": True, "grad_year": 2027}


def job(title, n, **extra):
    base = {"title": title, "location": "Pune", "url": f"https://a.com/{n}", "source": "greenhouse",
            "posted": "2026-10-16T05:00:00+00:00", "date_kind": "published", "description": "0-2 years of experience",
            "job_type": "full-time", "match": "exact", "experience": "fit", "note": "", "min_years": None}
    base.update(extra)
    return base


def run_data(*jobs):
    return {"generated_at": "2026-10-16T06:00:00+00:00", "profile": PROFILE,
            "results": [{"company": "Acme", "role": "Software Engineer", "status": "found", "scanned": 3, "jobs": list(jobs)},
                        {"company": "Down Co", "role": "Software Engineer", "status": "unreachable", "reason": "HTTP 403", "jobs": []},
                        {"company": "Quiet Co", "role": "Software Engineer", "status": "no_role", "scanned": 9, "jobs": []}]}


def tab_counts(page):
    return {t.get_attribute("data-tab"): int(t.inner_text().split("(")[-1].rstrip(")")) for t in page.query_selector_all(".tab")}


def titles(page):
    return [e.inner_text() for e in page.query_selector_all(".card .title")]


def click_action(page, title, status):
    card = page.locator(".card", has=page.locator(".title", has_text=title))
    card.locator(f'.act[data-status="{status}"]').click()


def scenario_tabs():
    errors = []
    with tempfile.TemporaryDirectory() as tmp:
        results_path, db = os.path.join(tmp, "results.json"), os.path.join(tmp, "jobs.db")
        data = run_data(job("Software Engineer A", 1, min_years=2, batch="yes", apply_url="https://a.com/apply/1",
                            batch_note="We welcome 2025, 2026 and 2027 graduates"),
                        job("Software Engineer B", 2, match="related", batch="unspecified"),
                        job("Software Engineer Intern C", 3, job_type="internship", batch="internship"))
        json.dump(data, open(results_path, "w"))
        store.ingest_run(db, data)
        app = ds.create_app(results_path=results_path, db_path=db, runner=lambda: None,
                            profile_path=os.path.join(tmp, "profile.json"), companies_path=os.path.join(tmp, "companies.json"))
        server = make_server("127.0.0.1", 0, app, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"

        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1000, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base)
            page.wait_for_selector(".card")

            assert tab_counts(page) == {"new": 3, "saved": 0, "applied": 0, "skipped": 0, "seen": 0, "all": 3}, tab_counts(page)
            assert sorted(titles(page)) == ["Software Engineer A", "Software Engineer B", "Software Engineer Intern C"]
            assert "Asks for 2+ yrs" in page.inner_text(".card")

            # every job has a direct Apply button; the graduation-year verdict and the sentence behind it are shown
            assert page.locator(".card .applybtn").count() == 3
            card_a = page.locator(".card", has=page.locator(".title", has_text="Software Engineer A"))
            assert card_a.locator(".applybtn").get_attribute("href") == "https://a.com/apply/1"       # the explicit apply link
            assert card_a.locator(".applybtn").get_attribute("target") == "_blank"
            assert "Open to 2027 graduates" in card_a.inner_text()
            assert 'The posting says: "We welcome 2025, 2026 and 2027 graduates"' in card_a.inner_text()
            card_b = page.locator(".card", has=page.locator(".title", has_text="Software Engineer B"))
            assert card_b.locator(".applybtn").get_attribute("href") == "https://a.com/2"            # no apply link: the job page
            assert "Graduation year not mentioned" in card_b.inner_text()
            assert "Internship - open to students" in page.locator(".card", has=page.locator(".title", has_text="Intern C")).inner_text()
            for value, expected in (("yes", ["Software Engineer A"]), ("internship", ["Software Engineer Intern C"]),
                                    ("other", ["Software Engineer B"]), ("", None)):
                page.select_option("#batch", value)
                if expected is not None:
                    assert titles(page) == expected, (value, titles(page))
            assert len(titles(page)) == 3
            assert page.inner_text("#broken").startswith("Down Co") and "Quiet Co" in page.inner_text("#quiet")
            page.screenshot(path="/tmp/dashboard_new.png")

            # Applied / Save for later / Skip move jobs between tabs, instantly
            click_action(page, "Software Engineer A", "applied")
            page.wait_for_function("document.querySelectorAll('.card').length === 2")
            click_action(page, "Software Engineer B", "saved")
            page.wait_for_function("document.querySelectorAll('.card').length === 1")
            click_action(page, "Software Engineer Intern C", "skipped")
            page.wait_for_function("document.querySelector('.empty') !== null")
            assert tab_counts(page) == {"new": 0, "saved": 1, "applied": 1, "skipped": 1, "seen": 0, "all": 3}
            assert "No new jobs" in page.inner_text(".empty")

            page.click('.tab[data-tab="applied"]')
            assert titles(page) == ["Software Engineer A"]
            assert [b.inner_text() for b in page.query_selector_all(".card .act")] == ["Back to New"]
            page.click('.tab[data-tab="saved"]')
            assert titles(page) == ["Software Engineer B"]
            assert [b.inner_text() for b in page.query_selector_all(".card .act")] == ["Applied", "Skip", "Back to New"]

            # your decisions are remembered by the database: reload the page
            page.reload()
            page.wait_for_selector(".tab")
            assert tab_counts(page) == {"new": 0, "saved": 1, "applied": 1, "skipped": 1, "seen": 0, "all": 3}
            page.click('.tab[data-tab="skipped"]')
            click_action(page, "Software Engineer Intern C", "new")           # undo
            page.wait_for_function("document.querySelector('.empty') !== null")
            page.click('.tab[data-tab="new"]')
            assert titles(page) == ["Software Engineer Intern C"]

            # the next search: one old job again + one brand new one. The one you looked at moves to 'Seen earlier'.
            store.ingest_run(db, run_data(job("Software Engineer Intern C", 3, job_type="internship"), job("Fresh Role D", 4)))
            page.reload()
            page.wait_for_selector(".tab")
            counts = tab_counts(page)
            assert counts["new"] == 1 and counts["seen"] == 1 and counts["all"] == 4, counts
            assert titles(page) == ["Fresh Role D"]                           # ONLY the new job is on the main tab
            page.click('.tab[data-tab="seen"]')
            assert titles(page) == ["Software Engineer Intern C"] and "Seen in 2 runs" in page.inner_text(".card")
            page.click('.tab[data-tab="all"]')
            page.fill("#q", "intern")
            assert titles(page) == ["Software Engineer Intern C"]
            page.screenshot(path="/tmp/dashboard_after.png")
            browser.close()
        server.shutdown()
    assert errors == [], errors


def chip_is_on(page, role):
    return "on" in (page.get_attribute(f'.chip[data-role="{role}"]', "class") or "").split()


def scenario_run_search():
    """What you do: pick roles and experience on the page, press Run search, watch it, run again."""
    errors = []
    with tempfile.TemporaryDirectory() as tmp:
        paths = {n: os.path.join(tmp, n) for n in ("profile.json", "results.json", "jobs.db", "companies.json")}
        json.dump({"roles": ["Software Engineer"], "max_exp": 2, "days": 3, "include_internships": True}, open(paths["profile.json"], "w"))
        json.dump([{"name": n, "slug": n.lower()} for n in ("A", "B", "C")], open(paths["companies.json"], "w"))
        runs, seen_by_runs, holder = {"n": 0}, [], {}

        def runner():
            runs["n"] += 1
            profile = json.load(open(paths["profile.json"]))                    # the settings AS THE RUN SEES THEM
            seen_by_runs.append(profile)
            for step in range(1, 5):
                holder["app"].report_progress(step, 4)
                time.sleep(0.6)
            jobs = [job(f"{role} Opening", i) for i, role in enumerate(profile["roles"])]
            if runs["n"] == 2:
                jobs.append(job("Brand New Opening", 99))
            data = run_data(*jobs)
            json.dump(data, open(paths["results.json"], "w"))
            store.ingest_run(paths["jobs.db"], data)

        app = ds.create_app(companies_path=paths["companies.json"], profile_path=paths["profile.json"],
                            results_path=paths["results.json"], runner=runner, min_gap=60, db_path=paths["jobs.db"])
        holder["app"] = app
        server = make_server("127.0.0.1", 0, app, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"

        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1000, "height": 1100})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base)
            page.wait_for_selector("#livebox")

            # 1. the panel shows the saved settings
            assert page.input_value("#s_exp") == "2" and page.input_value("#s_days") == "3" and page.is_checked("#s_intern")
            assert page.input_value("#s_year") == "2027" and page.is_visible("#s_unspec_label") and not page.is_checked("#s_unspec")
            assert [o.inner_text() for o in page.query_selector_all("#s_days option")] == ["1 day", "2 days", "3 days", "4 days", "5 days"]
            assert [e.inner_text() for e in page.query_selector_all("#s_roles .rolegroup > .fieldname")] == ["Software", "ECE / hardware", "General (any branch)"]
            assert page.locator("#s_roles .chip").count() >= 50
            assert chip_is_on(page, "Software Engineer") and not chip_is_on(page, "Embedded Engineer")
            assert "3 companies x 1 role(s) = 3 searches" in page.inner_text("#s_hint")
            assert "No search has been run yet" in page.inner_text("#sub")

            # 2. choose different settings: fresher, 2 days, no internships, one more preset, one typed-in role
            page.select_option("#s_exp", "0")
            page.select_option("#s_days", "2")
            page.uncheck("#s_intern")
            page.select_option("#s_year", "")                                          # 'any year' hides the extra switch
            assert not page.is_visible("#s_unspec_label")
            page.select_option("#s_year", "2028")
            assert page.is_visible("#s_unspec_label")
            page.check("#s_unspec")
            page.click('.chip[data-role="Embedded Engineer"]')
            page.fill("#s_custom", "Systems Specialist")
            page.press("#s_custom", "Enter")
            assert chip_is_on(page, "Embedded Engineer") and chip_is_on(page, "Systems Specialist")
            assert [e.inner_text() for e in page.query_selector_all("#s_roles .rolegroup > .fieldname")][-1] == "Your own roles"
            summary = page.inner_text("#settingsSummary")
            assert "Software Engineer, Embedded Engineer, Systems Specialist" in summary and "Fresher (0 years)" in summary
            assert "internships off" in summary and "2028 graduates" in summary
            assert "3 companies x 3 role(s) = 9 searches" in page.inner_text("#s_hint")
            assert "open to 2028 graduates are kept, plus jobs that do not mention a graduation year" in page.inner_text("#s_hint")
            page.screenshot(path="/tmp/dashboard_settings.png")

            # 3. press Run search: progress is shown and the controls lock while it runs
            page.click("#run")
            page.wait_for_function("document.getElementById('rstatus').textContent.includes(' of 4')", timeout=10000)
            assert page.is_visible("#progress") and page.is_disabled("#run") and page.is_disabled("#s_exp")
            page.screenshot(path="/tmp/dashboard_running.png")

            # 4. it finishes by itself and the page shows the new jobs, with a finished message
            page.wait_for_selector("#done:not([hidden])", timeout=30000)
            assert "3 new job(s)" in page.inner_text("#done")
            assert sorted(titles(page)) == ["Embedded Engineer Opening", "Software Engineer Opening", "Systems Specialist Opening"]
            assert seen_by_runs == [{"roles": ["Software Engineer", "Embedded Engineer", "Systems Specialist"], "max_exp": 0, "days": 2,
                                     "include_internships": False, "grad_year": 2028, "include_unspecified_batch": True}]
            assert json.load(open(paths["profile.json"])) == seen_by_runs[0]          # saved for next time
            assert page.input_value("#s_exp") == "0" and page.input_value("#s_days") == "2" and not page.is_checked("#s_intern")
            assert page.input_value("#s_year") == "2028" and page.is_checked("#s_unspec")      # saved for next time
            assert chip_is_on(page, "Systems Specialist") and not page.is_disabled("#run")

            # 5. pressing Run again with nothing changed does not repeat the search
            page.click("#run")
            page.wait_for_function("document.getElementById('rstatus').textContent.includes('finished a moment ago')", timeout=10000)
            assert runs["n"] == 1

            # 6. change one setting and run: only the NEW job is on the main tab; the rest is saved as 'Seen earlier'
            page.select_option("#s_days", "5")
            page.click("#run")
            page.wait_for_function("document.getElementById('done').textContent.includes('1 new job(s)')", timeout=30000)
            assert runs["n"] == 2
            assert titles(page) == ["Brand New Opening"]
            assert tab_counts(page)["seen"] == 3 and tab_counts(page)["all"] == 4
            page.screenshot(path="/tmp/dashboard_second_run.png")

            # 7. remove a typed-in role and save the settings without running
            page.click('.chip[data-role="Systems Specialist"]')
            assert page.query_selector('.chip[data-role="Systems Specialist"]') is None
            page.click("#save")
            page.wait_for_function("document.getElementById('rstatus').textContent.includes('Settings saved')", timeout=10000)
            assert json.load(open(paths["profile.json"]))["roles"] == ["Software Engineer", "Embedded Engineer"] and runs["n"] == 2

            # 8. at least one role is required
            page.click('.chip[data-role="Software Engineer"]')
            page.click('.chip[data-role="Embedded Engineer"]')
            page.click("#run")
            assert "Choose at least one role" in page.inner_text("#rstatus") and runs["n"] == 2
            browser.close()
        server.shutdown()
    assert errors == [], errors


def scenario_reopen_during_a_run():
    """Close the tab mid-search and open the dashboard again: it shows the progress and updates itself at the end."""
    errors = []
    with tempfile.TemporaryDirectory() as tmp:
        paths = {n: os.path.join(tmp, n) for n in ("profile.json", "results.json", "jobs.db", "companies.json")}
        json.dump({"roles": ["Software Engineer"], "max_exp": 2, "days": 3, "include_internships": True}, open(paths["profile.json"], "w"))
        json.dump([{"name": "A", "slug": "a"}], open(paths["companies.json"], "w"))
        holder = {}

        def runner():
            for step in range(1, 5):
                holder["app"].report_progress(step, 4)
                time.sleep(0.7)
            data = run_data(job("Late Arrival", 7))
            json.dump(data, open(paths["results.json"], "w"))
            store.ingest_run(paths["jobs.db"], data)

        app = ds.create_app(companies_path=paths["companies.json"], profile_path=paths["profile.json"],
                            results_path=paths["results.json"], runner=runner, db_path=paths["jobs.db"])
        holder["app"] = app
        server = make_server("127.0.0.1", 0, app, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        with sync_playwright() as p:
            browser = p.chromium.launch()
            context = browser.new_context()
            started = context.request.post(base + "/refresh")                       # a search is started elsewhere
            assert started.json() == {"started": True}
            page = context.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base)                                                         # ... and THIS page opens while it runs
            page.wait_for_function("document.getElementById('rstatus').textContent.includes(' of 4')", timeout=10000)
            assert page.is_visible("#progress") and page.is_disabled("#run")
            page.wait_for_function("document.getElementById('done') && !document.getElementById('done').hidden", timeout=30000)
            assert titles(page) == ["Late Arrival"] and "1 new job(s)" in page.inner_text("#done")
            browser.close()
        server.shutdown()
    assert errors == [], errors


def main():
    scenario_tabs()
    scenario_run_search()
    scenario_reopen_during_a_run()


if __name__ == "__main__":
    main()
    print("PASS dashboard works in a real browser: tabs and buttons, choosing roles and experience, Run search with progress, only new jobs on the next run, reopening mid-search")
