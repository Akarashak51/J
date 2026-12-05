"""Tests for the big-employer / extra portal readers in custom_portal.py  -  run:  python test_big_portals.py"""
import custom_portal as cp
import job_agent as ja


class Fake:
    """Swap the network functions for canned answers, always restored."""
    def __init__(self, get=None, post=None, text=None):
        self.get, self.post, self.text = get, post, text

    def __enter__(self):
        self.saved = (ja.http_get_json, ja.http_post_json, cp._text)
        if self.get:
            ja.http_get_json = self.get
        if self.post:
            ja.http_post_json = self.post
        if self.text:
            cp._text = self.text
        ja.clear_board_cache()

    def __exit__(self, *a):
        ja.http_get_json, ja.http_post_json, cp._text = self.saved
        ja.clear_board_cache()


def test_amazon_reads_india_jobs_with_pagination_and_dates():
    calls = []

    def get(url):
        calls.append(url)
        n = 100 if "offset=0" in url else 3
        return {"jobs": [{"title": f"Software Development Engineer {i}", "job_path": f"/en/jobs/{i}", "normalized_location": "Bengaluru, KA, IND",
                          "posted_date": "November 12, 2026", "description": "Build things", "basic_qualifications": "BTech"} for i in range(n)]}
    with Fake(get=get):
        jobs = cp.fetch_amazon("https://www.amazon.jobs/en/search?base_query=engineer")
    assert len(jobs) == 103 and "loc_query=India" in calls[0] and "country=IND" in calls[0] and "base_query=engineer" in calls[0]
    assert jobs[0].url == "https://www.amazon.jobs/en/jobs/0" and jobs[0].posted.year == 2026 and "BTech" in jobs[0].description


def test_phenom_widget_feed():
    bodies = []

    def post(url, body):
        bodies.append((url, body))
        batch = [{"title": f"Network Engineer {i}", "city": "Bengaluru", "country": "India", "applyUrl": f"https://careers.cisco.com/global/en/job/{i}/apply",
                  "postedDate": "2026-11-20T00:00:00.000+0000"} for i in range(bodies[-1][1]["from"], min(bodies[-1][1]["from"] + 50, 60))]
        return {"refineSearch": {"totalHits": 60, "data": {"jobs": batch}}}
    with Fake(post=post):
        jobs = cp.fetch_phenom("https://careers.cisco.com/global/en/home")
    assert len(jobs) == 60 and bodies[0][0] == "https://careers.cisco.com/widgets" and bodies[0][1]["lang"] == "en_global"
    assert jobs[0].location == "Bengaluru, India" and jobs[0].url.endswith("/job/0") and jobs[0].posted.year == 2026


def test_eightfold_recruitee_bamboohr_pinpoint_breezy_personio():
    def get(url):
        if "eightfold" in url:
            assert "domain=stmicroelectronics.com" in url
            return {"count": 1, "positions": [{"name": "Design Engineer", "locations": ["Noida, India"], "canonicalPositionUrl": "https://x/1", "id": 1}]}
        if "recruitee" in url:
            return {"offers": [{"title": "Backend Developer", "city": "Pune", "country": "India", "careers_url": "https://a.recruitee.com/o/1"}]}
        if "bamboohr" in url:
            return {"result": [{"id": "7", "jobOpeningName": "Support Engineer", "location": {"city": "Mumbai", "state": "MH"}}]}
        if "pinpointhq" in url:
            return {"data": [{"title": "Data Analyst", "location": {"name": "Delhi"}, "url": "https://a.pinpointhq.com/p/1"}]}
        if "breezy" in url:
            return [{"name": "QA Engineer", "location": {"name": "Chennai"}, "url": "https://a.breezy.hr/p/1"}]
        raise AssertionError(url)
    xml = '<workzag-jobs><position><id>5</id><office>Berlin</office><name>Product Manager</name><createdAt>2026-11-01T10:00:00+00:00</createdAt></position></workzag-jobs>'
    with Fake(get=get, text=lambda url: (url, xml)):
        assert cp.fetch_eightfold("https://stmicroelectronics.eightfold.ai/careers")[0].location == "Noida, India"
        assert cp.fetch_recruitee("https://a.recruitee.com")[0].location == "Pune, India"
        assert cp.fetch_bamboohr("https://a.bamboohr.com/careers")[0].url == "https://a.bamboohr.com/careers/7"
        assert cp.fetch_pinpoint("https://a.pinpointhq.com")[0].location == "Delhi"
        assert cp.fetch_breezy("https://a.breezy.hr")[0].title == "QA Engineer"
        p = cp.fetch_personio("https://a.jobs.personio.de")
        assert p[0].title == "Product Manager" and p[0].url == "https://a.jobs.personio.de/job/5"


def test_a_normal_looking_page_that_runs_on_a_known_portal_uses_its_exact_feed():
    page = '<html><a href="https://acme.bamboohr.com/careers">Open roles</a></html>'
    with Fake(get=lambda url: {"result": [{"id": "1", "jobOpeningName": "Support Engineer", "location": {"city": "Pune"}}]},
              text=lambda url: (url, page)):
        jobs = cp.fetch_custom("https://acme.example/careers")
    assert [j.title for j in jobs] == ["Support Engineer"]
    phenom = '<script src="https://cdn.phenompeople.com/x.js"></script>'
    with Fake(post=lambda url, body: {"refineSearch": {"totalHits": 1, "data": {"jobs": [{"title": "Sales Manager", "city": "Pune"}]}}},
              text=lambda url: (url, phenom)):
        jobs = cp.fetch_custom("https://careers.acme.example/us/en/home")
    assert jobs[0].title == "Sales Manager"
    broken = '<a href="https://acme.bamboohr.com/careers">x</a><a href="/jobs/1-software-engineer-role">Software Engineer</a>'

    def boom(url):
        raise ja.PortalError("down")
    with Fake(get=boom, text=lambda url: (url, broken)):
        assert cp.fetch_custom("https://acme.example/careers") == []         # falls back to the generic reader (1 link: nothing)


def test_detect_knows_all_the_new_portals():
    for url, name in [("https://www.amazon.jobs/en/search?x=1", "amazon"), ("https://st.eightfold.ai/careers", "eightfold"),
                      ("https://a.recruitee.com/", "recruitee"), ("https://a.bamboohr.com/careers", "bamboohr"),
                      ("https://a.jobs.personio.com/", "personio"), ("https://a.pinpointhq.com/", "pinpoint"), ("https://a.breezy.hr/", "breezy")]:
        assert cp.detect(url)["ats"] == name, url
    assert cp.detect("https://acme.example/careers")["ats"] == "custom"


def test_search_url_works_end_to_end_for_amazon():
    def get(url):
        return {"jobs": [{"title": "Software Development Engineer I", "job_path": "/en/jobs/1", "normalized_location": "Hyderabad, TS, IND",
                          "posted_date": "December 01, 2026", "description": "x"}]}
    with Fake(get=get):
        res = ja.search_url("https://www.amazon.jobs/en/search?base_query=india", "Software Engineer", 2, 3650,
                            geo_opts={"countries": ["India"], "include_remote": False, "include_unknown_location": False})
    assert res["status"] == "found" and res["jobs"][0].title.startswith("Software Development Engineer")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
    print("All big portal tests passed.")
