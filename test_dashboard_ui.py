"""Real-browser test of the website  -  run:  python test_dashboard_ui.py
Needs:  pip install playwright mongomock  and  python -m playwright install chromium   (skipped automatically if missing)"""
# pyright: reportMissingImports=false
import json
import os
import tempfile
import threading

try:
    import mongomock
    import mongomock.collection as _mc
    from playwright.sync_api import expect, sync_playwright
    from werkzeug.serving import make_server
except ImportError:
    raise SystemExit("SKIPPED: playwright or mongomock is not installed (this test is optional)")

import config as cfg
import dashboard_server as ds
import db as dbmod
import geo

_orig = _mc.BulkOperationBuilder.add_update
_mc.BulkOperationBuilder.add_update = lambda self, *a, sort=None, **k: _orig(self, *a, **k)    # mongomock vs new pymongo

CITY = {"India": "Pune", "Russia": "Moscow", "China": "Shanghai, China", "Germany": "Berlin"}


def runner(profile, on_progress):
    """A fake search: one job per chosen country, so the test can see the countries being applied."""
    jobs = []
    for country in profile["countries"] or ["India"]:
        loc = CITY.get(country, country)
        jobs.append({"title": f"{profile['roles'][0]} ({country})", "location": loc, "url": f"https://a.com/{country}",
                     "source": "greenhouse", "posted": "2026-12-03T05:00:00+00:00", "date_kind": "published",
                     "description": "0-2 years of experience", "job_type": "full-time", "match": "exact",
                     "experience": "fit", "note": "", "min_years": None, "countries": geo.detect_countries(loc), "geo": "yes",
                     "batch": "yes", "batch_note": "", "apply_url": f"https://a.com/{country}/apply"})
    on_progress(1, 1)
    return {"profile": profile, "results": [
        {"company": "Acme", "role": profile["roles"][0], "status": "found", "scanned": 3, "jobs": jobs},
        {"company": "Down Co", "role": profile["roles"][0], "status": "unreachable", "reason": "HTTP 403", "jobs": []}]}


def start_server():
    db = mongomock.MongoClient().jobs
    dbmod.ensure_indexes(db)
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, "companies.json")
    json.dump([{"name": "Acme", "slug": "acme"}, {"name": "Down Co", "slug": "down"}], open(path, "w"))
    conf = cfg.Config("x", "t", "k", False, "", False, "127.0.0.1", 0, False)
    app = ds.create_app(db, path, conf, runner=runner, min_gap=0)
    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


def sign_up(page, base, email, name):
    page.goto(base + "/")
    assert page.url.endswith("/login")                                   # not signed in: sent to the login page
    page.click("#tab-register")
    page.fill("#name", name)
    page.fill("#email", email)
    page.fill("#password", "correct horse")
    page.click("#submit")
    page.wait_for_url(base + "/")
    page.wait_for_selector("#atlas .country")


def test_login_countries_search_and_separate_profiles():
    server, base = start_server()
    errors = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            a = browser.new_context().new_page()
            a.on("pageerror", lambda e: errors.append(str(e)))
            a.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            sign_up(a, base, "a@example.com", "Asha Rao")
            assert a.inner_text("#p-name") == "Asha Rao" and a.inner_text("#country-count") == "1 chosen"
            assert a.locator(".country").count() >= 84 and a.locator('.country[title="Russia"]').count() >= 1
            assert "Moscow" not in a.inner_text("#atlas")                            # countries only: no cities listed
            a.fill("#country-q", "chi")
            assert a.locator(".country").count() == 2                                # China, Chile
            a.fill("#country-q", "")
            assert a.inner_text("#company-count") == "2 of 2 chosen"                  # first time: all companies are ticked
            a.click("#company-none")
            assert a.inner_text("#company-count") == "0 of 2 chosen"
            a.click("#run")
            assert "Tick at least one company" in a.inner_text("#rstatus")             # nothing chosen: no search
            a.click("#company-all")                                                  # one click ticks every company
            assert a.inner_text("#company-count") == "2 of 2 chosen"
            a.fill("#company-q", "down")
            a.click("#company-none")                                                 # Clear only touches the listed ones
            assert a.inner_text("#company-count") == "1 of 2 chosen"
            a.fill("#company-q", "")
            a.click('#companies label:has-text("Down Co") input')
            a.click("#company-all")
            a.click('.country[title="Russia"] >> nth=0')
            a.click('.country[title="China"] >> nth=0')
            a.click('.chip:text-is("Embedded Engineer")')
            a.click("#run")
            a.wait_for_selector("#done:not([hidden])", timeout=15000)
            a.wait_for_selector(".job")
            assert "Russia" in a.inner_text("#list") and "China" in a.inner_text("#list") and "India" in a.inner_text("#list")
            assert a.locator(".job").count() == 3
            a.select_option("#f_country", "Russia")
            expect(a.locator(".job")).to_have_count(1)
            a.select_option("#f_country", "")
            a.fill("#q", "china")
            expect(a.locator(".job")).to_have_count(1)
            a.fill("#q", "")
            expect(a.locator(".job")).to_have_count(3)
            assert "Down Co" in a.text_content("#health")                              # unreachable companies are listed
            a.click('.job >> nth=0 >> text="Applied"')
            expect(a.locator(".job")).to_have_count(2)
            assert a.inner_text("#tabs").replace("\n", " ").count("Applied") == 1
            a.reload()                                                               # everything is remembered
            a.wait_for_selector("#atlas .country")
            assert a.inner_text("#country-count") == "3 chosen" and a.locator(".job").count() == 2

            b = browser.new_context().new_page()                                     # another person, another browser
            sign_up(b, base, "b@example.com", "Bala K")
            assert b.inner_text("#p-name") == "Bala K" and b.inner_text("#country-count") == "1 chosen"
            assert b.locator(".job").count() == 0 and "No jobs yet" in b.inner_text("#list")
            b.click("#logout")
            b.wait_for_url(base + "/login")
            browser.close()
    finally:
        server.shutdown()
    assert errors == [], errors


if __name__ == "__main__":
    test_login_countries_search_and_separate_profiles()
    print("PASS test_login_countries_search_and_separate_profiles")
    print("All dashboard UI tests passed.")
