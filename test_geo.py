"""Tests for geo.py and the country filter in job_agent  -  run:  python test_geo.py"""
from datetime import datetime, timezone

import geo
import job_agent as ja


def test_catalogue_lists_countries_only_and_includes_russia_and_china():
    cat = geo.catalogue()
    names = {c["name"] for c in cat}
    assert len(cat) >= 80 and {"Russia", "China", "India", "Germany", "Japan", "South Korea", "Kazakhstan"} <= names
    assert all(set(c) == {"name", "code", "region", "popular"} and len(c["code"]) == 2 for c in cat)
    assert len({c["code"] for c in cat}) == len(cat) and {c["region"] for c in cat} <= set(geo.REGION_ORDER)
    assert all(n in names for n in geo.POPULAR)
    assert geo.normalize_country("ru") == "Russia" and geo.normalize_country(" CHINA ") == "China" and geo.normalize_country("Narnia") is None


def test_places_are_recognised():
    cases = {
        "Bengaluru, Karnataka": ["India"], "Moscow": ["Russia"], "Shanghai, China": ["China"], "Hangzhou": ["China"],
        "Seattle, WA": ["United States"], "US, CA, Santa Clara": ["United States"], "Toronto, ON": ["Canada"],
        "Raanana, Israel": ["Israel"], "Remote - India": ["India"], "Albuquerque, New Mexico": ["United States"],
        "Tbilisi, Georgia": ["Georgia"], "Atlanta, Georgia": ["United States"], "Belfast, Northern Ireland": ["United Kingdom"],
        "Seoul, South Korea": ["South Korea"], "Almaty": ["Kazakhstan"], "Delhi NCR": ["India"],
        "Pune; Berlin": ["India", "Germany"], "3 Locations": [], "": [], "Remote": [],
    }
    for text, expected in cases.items():
        assert geo.detect_countries(text) == expected, (text, geo.detect_countries(text))


def test_location_check_statuses_and_the_any_country_default():
    assert geo.location_check("Pune", ["India"]) == ("yes", "India")
    assert geo.location_check("Moscow", ["India"]) == ("no", "Russia")
    assert geo.location_check("Moscow", ["India", "Russia"])[0] == "yes"
    assert geo.location_check("Remote", ["India"]) == ("remote", "Remote")
    assert geo.location_check("2 Locations", ["India"]) == ("unknown", "")
    assert geo.location_check("Moscow", [])[0] == "yes" and geo.location_check("Moscow", None)[0] == "yes"
    assert geo.location_allowed("Remote", ["India"], include_remote=False) is False
    assert geo.location_allowed("2 Locations", ["India"], include_unknown=False) is False
    assert geo.location_allowed("Remote - Germany", ["India"]) is False


def make(title, location, **kw):
    return ja.Job(title=title, company="Acme", location=location, url=f"https://a.com/{title}/{location}", source="greenhouse",
                  posted=datetime.now(timezone.utc), date_kind="published", description="0-2 years of experience", **kw)


def test_filter_jobs_applies_the_chosen_countries():
    jobs = [make("Software Engineer", loc) for loc in ("Pune", "Moscow", "Shanghai, China", "Remote", "2 Locations")]

    def kept(**kw):
        return sorted(j.location for j in ja.filter_jobs(jobs, "Software Engineer", 2, 3, **kw))
    assert len(kept()) == 5                                                              # no countries chosen: everything
    assert kept(countries=["India"]) == ["2 Locations", "Pune", "Remote"]
    assert kept(countries=["India"], include_remote=False) == ["2 Locations", "Pune"]
    assert kept(countries=["India"], include_remote=False, include_unknown_location=False) == ["Pune"]
    assert kept(countries=["Russia", "China"], include_remote=False, include_unknown_location=False) == ["Moscow", "Shanghai, China"]
    got = ja.filter_jobs(jobs, "Software Engineer", 2, 3, countries=["Russia"], include_remote=False, include_unknown_location=False)
    assert got[0].countries == ["Russia"] and got[0].geo == "yes"


def test_workday_skips_description_downloads_for_other_countries():
    calls = []
    real_post, real_get = ja.http_post_json, ja.http_get_json
    ja.REQUEST_DELAY, old_delay = 0, ja.REQUEST_DELAY
    ja.http_post_json = lambda url, payload: {"jobPostings": [
        {"title": "Software Engineer", "externalPath": "/job/Pune/a_1", "locationsText": "Pune", "postedOn": "Posted Today"},
        {"title": "Software Engineer", "externalPath": "/job/Moscow/b_2", "locationsText": "Moscow", "postedOn": "Posted Today"}]}
    ja.http_get_json = lambda url: calls.append(url) or {"jobPostingInfo": {"jobDescription": "0-2 years"}}
    try:
        got = ja.fetch_workday("h.myworkdayjobs.com", "h", "Site", "Software Engineer", 3, countries=["India"])
    finally:
        ja.http_post_json, ja.http_get_json, ja.REQUEST_DELAY = real_post, real_get, old_delay
    assert [j.location for j in got] == ["Pune"] and len(calls) == 1 and "Pune" in calls[0]


def test_run_batch_passes_the_countries_to_the_search():
    import run_batch as rb
    seen = []
    real = ja.search_company
    ja.search_company = lambda slug, role, max_exp, days, inc=True, gy=None, unspec=False, geo_opts=None: (
        seen.append(geo_opts) or {"status": "no_role", "jobs": [], "scanned": 0})
    try:
        rb.run_one({"name": "A", "slug": "a"}, "Software Engineer", {"countries": ["Russia"], "include_remote": False})
        rb.run_one({"name": "A", "slug": "a"}, "Software Engineer", {"countries": []})
    finally:
        ja.search_company = real
    assert seen[0] == {"countries": ["Russia"], "include_remote": False, "include_unknown_location": True}
    assert seen[1] is None                                                               # no countries: no filter at all


def test_detection_is_fast_enough_for_big_boards():
    import time
    start = time.time()
    for i in range(30000):
        geo.detect_countries(f"Office {i % 700}, Somewhere {i % 90}")
    assert time.time() - start < 3


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
    print("All geo tests passed.")
