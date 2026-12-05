"""Tests the real-browser probe against a small local web server. SKIPPED when the browser is not installed.
run:  python test_browser_probe.py"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

os.environ["NO_PROXY"] = "127.0.0.1,localhost"
os.environ["no_proxy"] = "127.0.0.1,localhost"
try:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as _p:
        _p.chromium.launch().close()
except Exception as e:                                         # no playwright / no chromium
    print(f"SKIPPED: browser not available ({type(e).__name__})")
    sys.exit(0)

import custom_portal as cp
import job_agent as ja
import probe_custom as pc
import triage_companies as tc

JOBS = [{"jobTitle": "Embedded Software Engineer", "jobId": 11, "locationName": "Pune, India", "postedOn": "2026-11-30"},
        {"jobTitle": "Hardware Design Engineer", "jobId": 12, "locationName": "Bengaluru, India", "postedOn": "2026-11-29"},
        {"jobTitle": "Verification Engineer", "jobId": 13, "locationName": "Hyderabad, India", "postedOn": "2026-11-28"}]
SHELL = "<html><body><div id=list>loading</div><script>fetch('%s').then(r=>r.json()).then(d=>{" \
        "document.getElementById('list').innerHTML=d.data.items.map(j=>'<p>'+j.jobTitle+'</p>').join('')})</script></body></html>"


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, body, ctype):
        raw = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/open":
            self.reply(SHELL % "/api/jobs", "text/html")
        elif self.path == "/locked":
            self.reply(SHELL % "/api/secret", "text/html")
        elif self.path == "/empty":
            self.reply("<html><body>No openings</body></html>", "text/html")
        elif self.path == "/api/jobs":
            self.reply(json.dumps({"data": {"items": JOBS}}), "application/json")
        elif self.path == "/api/secret":
            if self.headers.get("Referer"):                    # a browser sends it, a plain request does not
                self.reply(json.dumps({"data": {"items": JOBS}}), "application/json")
            else:
                self.send_response(403)
                self.end_headers()
        else:
            self.send_response(404)
            self.end_headers()


def test_browser_finds_a_feed_that_works_without_a_browser():
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    cp.REQUIRE_HTTPS = False
    try:
        ok = pc.probe_browser({"company_name": "Open Co", "original_url": base + "/open"})
        assert ok["bucket"] == "ready" and ok["ats"] == "feed" and "3 jobs" in ok["detail"], ok
        jobs = ja.fetch_board_cached(*(lambda d: (d["ats"], d["slug"]))(cp.detect(ok["entry_url"])))
        assert [j.title for j in jobs][0] == "Embedded Software Engineer" and jobs[0].location == "Pune, India"
        assert jobs[0].url == base + "/open"
        res = ja.search_url(ok["entry_url"], "Embedded Engineer", 2, 3650,
                            geo_opts={"countries": ["India"], "include_remote": False, "include_unknown_location": False})
        assert res["status"] == "found"
        locked = pc.probe_browser({"company_name": "Locked Co", "original_url": base + "/locked"})
        assert locked["bucket"] == "browser_only", locked            # visible in a browser, not repeatable without one
        assert pc.probe_browser({"company_name": "Empty", "original_url": base + "/empty"})["bucket"] == "no_jobs"
        assert pc.probe_browser({"company_name": "Down", "original_url": "http://127.0.0.1:1/x"})["bucket"] in ("dead", "no_jobs")
    finally:
        cp.REQUIRE_HTTPS = True
        ja.clear_board_cache()
        srv.shutdown()


def test_json_job_lists_are_found_in_many_shapes():
    d = {"result": {"hits": [{"title": "Software Engineer", "id": 1, "city": "Pune"}, {"title": "Data Engineer", "id": 2, "city": "Noida"}]},
         "menu": [{"name": "Home", "url": "/"}, {"name": "About us", "url": "/about"}]}
    jobs = cp.jobs_from_json(d, "https://x.example/careers")
    assert [j.title for j in jobs] == ["Software Engineer", "Data Engineer"] and jobs[1].location == "Noida"
    assert cp.jobs_from_json({"menu": d["menu"]}, "https://x.example") == []
    assert cp.jobs_from_json([{"title": "Only one job here", "id": 1}], "https://x.example") == []


if __name__ == "__main__":
    test_json_job_lists_are_found_in_many_shapes()
    print("PASS test_json_job_lists_are_found_in_many_shapes")
    test_browser_finds_a_feed_that_works_without_a_browser()
    print("PASS test_browser_finds_a_feed_that_works_without_a_browser")
