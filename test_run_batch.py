"""Offline tests for run_batch.py  -  run:  python test_run_batch.py"""
from typing import Any
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone

import job_agent as _ja
ja: Any = _ja
REAL_SEARCH_URL, REAL_SEARCH_COMPANY = _ja.search_url, _ja.search_company     # earlier tests swap these for fakes
import run_batch as _rb
rb: Any = _rb
import job_store as _store
store: Any = _store

NOW = datetime.now(timezone.utc)


def fake_job(title, hours_ago=5):
    return ja.Job(title=title, company="x", location="Pune", url="https://x/1", source="test",
                  posted=NOW - timedelta(hours=hours_ago), date_kind="published",
                  description="0-2 years of experience", match="exact", experience="fit")


def fake_search_company(slug, role, max_exp, days, include_internships=True, grad_year=None, include_unspecified=False):
    if slug == "broken":
        raise RuntimeError("boom")
    if slug == "quiet":
        return {"company": slug, "status": "no_role", "scanned": 10, "jobs": []}
    return {"company": slug, "status": "found", "scanned": 10, "jobs": [fake_job(role)]}


def fake_search_url(url, role, max_exp, days, include_internships=True, grad_year=None, include_unspecified=False):
    return {"company": url, "status": "unreachable", "reason": "portal type not recognised", "jobs": []}


def test_batch_runs_every_company_and_role():
    ja.search_company, ja.search_url = fake_search_company, fake_search_url
    companies = [{"name": "A", "slug": "a"}, {"name": "Q", "slug": "quiet"},
                 {"name": "Bad", "slug": "broken"}, {"name": "U", "url": "https://example.com"},
                 {"name": "Empty"}]
    profile = {**rb.DEFAULT_PROFILE, "roles": ["Software Engineer", "Embedded Engineer"]}
    results = rb.run_batch(companies, profile, workers=3)
    assert len(results) == 10                                   # 5 companies x 2 roles
    by = {(r["company"], r["role"]): r for r in results}
    assert by[("A", "Embedded Engineer")]["status"] == "found"
    assert by[("Q", "Software Engineer")]["status"] == "no_role"
    assert by[("Bad", "Software Engineer")]["status"] == "unreachable"   # exception contained
    assert "boom" in by[("Bad", "Software Engineer")]["reason"]
    assert "slug" in by[("Empty", "Software Engineer")]["reason"]
    assert by[("U", "Software Engineer")]["status"] == "unreachable"


def test_profile_values_are_converted_to_the_right_types():
    seen = {}

    def spy(slug, role, max_exp, days, include_internships=True, grad_year=None, include_unspecified=False):
        seen.update(max_exp=max_exp, days=days, inc=include_internships, year=grad_year, unspec=include_unspecified)
        return {"company": slug, "status": "no_role", "scanned": 1, "jobs": []}

    ja.search_company = spy
    rb.run_one({"name": "A", "slug": "a"}, "Software Engineer",
               {"max_exp": "2", "days": "3", "include_internships": False, "grad_year": "2027", "include_unspecified_batch": True})
    assert seen == {"max_exp": 2, "days": 3, "inc": False, "year": 2027, "unspec": True}
    for nothing in (None, "", 0):                                                   # "no graduation-year filtering"
        rb.run_one({"name": "A", "slug": "a"}, "Software Engineer", {"grad_year": nothing})
        assert seen["year"] is None, nothing
    rb.run_one({"name": "A", "slug": "a"}, "Software Engineer", {})                # old profile.json without the new keys
    assert seen["year"] is None and seen["unspec"] is False


def test_default_profile_is_for_2027_graduates():
    assert rb.DEFAULT_PROFILE["grad_year"] == 2027 and rb.DEFAULT_PROFILE["include_unspecified_batch"] is False


def test_the_terminal_summary_shows_the_apply_link_and_batch(capsys=None):
    import contextlib, io
    j = ja.Job(title="SWE", company="x", location="Pune", url="https://x/1", source="test", posted=NOW, date_kind="published",
               description="d", match="exact", experience="fit", batch="yes", apply_url="https://x/1/apply")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rb.print_summary([{"company": "X", "role": "Software Engineer", "status": "found", "jobs": [j]}],
                         {"roles": ["Software Engineer"], "days": 3})
    assert "apply: https://x/1/apply" in out.getvalue() and "[batch: yes]" in out.getvalue()


def test_progress_is_reported_and_order_is_stable():
    ja.search_company = lambda slug, role, max_exp, days, include_internships=True, grad_year=None, include_unspecified=False: {
        "company": slug, "status": "no_role", "scanned": 1, "jobs": []}
    companies = [{"name": f"C{i}", "slug": f"c{i}"} for i in range(30)]
    profile = {**rb.DEFAULT_PROFILE, "roles": ["Software Engineer", "Embedded Engineer"]}
    lines = []
    results = rb.run_batch(companies, profile, workers=5, progress=lines.append)
    assert [(r["company"], r["role"]) for r in results] == [(f"C{i}", role) for role in profile["roles"] for i in range(30)]
    assert any("25/60" in line for line in lines) and "60/60 searches done" in lines[-1]
    quiet = rb.run_batch(companies[:3], profile, progress=None)                            # progress can be switched off
    assert len(quiet) == 6


def test_refresh_remembers_jobs_in_the_database():
    ja.search_company = fake_search_company
    with tempfile.TemporaryDirectory() as tmp:
        c, p, out, db = (os.path.join(tmp, n) for n in ("c.json", "p.json", "r.json", "jobs.db"))
        json.dump([{"name": "A", "slug": "a"}], open(c, "w"))
        json.dump({"roles": ["Software Engineer"]}, open(p, "w"))
        rb.refresh(c, p, out, db_path=db)
        assert store.counts(db)["new"] == 1
        rb.refresh(c, p, out, db_path=db)                                   # same jobs again: nothing new
        last = store.last_run(db)
        assert last is not None and last["new_jobs"] == 0 and len(store.load_jobs(db)) == 1
        rb.refresh(c, p, out)                                               # no db_path: database untouched
        last = store.last_run(db)
        assert last is not None and last["run_id"] == 2


def test_progress_counter_for_the_dashboard():
    ja.search_company = lambda slug, role, max_exp, days, include_internships=True, grad_year=None, include_unspecified=False: {
        "company": slug, "status": "no_role", "scanned": 1, "jobs": []}
    companies = [{"name": f"C{i}", "slug": f"c{i}"} for i in range(7)]
    profile = {**rb.DEFAULT_PROFILE, "roles": ["Software Engineer", "Embedded Engineer"]}
    calls = []
    rb.run_batch(companies, profile, workers=3, progress=None, on_progress=lambda done, total: calls.append((done, total)))
    assert calls[0] == (0, 14) and calls[-1] == (14, 14)
    assert [d for d, _ in calls] == sorted(d for d, _ in calls) and len(calls) == 15       # 0..14, never goes backwards


def test_whole_chain_portal_data_to_database_with_the_graduation_filter():
    """Seven postings from a Greenhouse-style board, each kept or dropped for a different reason."""
    now = datetime.now(timezone.utc)
    recent, stale = (now - timedelta(hours=10)).isoformat(), (now - timedelta(days=9)).isoformat()

    def posting(n, title, text, published):
        return {"id": n, "title": title, "absolute_url": f"https://boards.greenhouse.io/acme/jobs/{n}",
                "first_published": published, "location": {"name": "Pune"}, "content": f"<p>{text}</p>"}

    payload = {"jobs": [
        posting(1, "Software Engineer", "0-2 years. We welcome 2025, 2026 and 2027 graduates.", recent),   # keep: names 2027
        posting(2, "Software Engineer", "0-2 years. 2026 batch only.", recent),                            # drop: another batch
        posting(3, "Software Engineer", "0-2 years of experience.", recent),                               # drop (unless asked): no batch
        posting(4, "Software Engineer Intern", "Currently pursuing a degree.", recent),                    # keep: internship
        posting(5, "Software Engineer", "0-2 years. 2027 graduates welcome.", stale),                      # drop: 9 days old
        posting(6, "Senior Software Engineer", "2027 graduates.", recent),                                 # drop: senior
        posting(7, "Software Engineer", "5+ years of experience. 2027 graduates.", recent),                # drop: too much experience
    ]}
    real_get = ja.http_get_json
    ja.http_get_json = lambda url: payload
    ja.search_url, ja.search_company = REAL_SEARCH_URL, REAL_SEARCH_COMPANY                  # the real search, not an earlier test's fake
    try:
        with tempfile.TemporaryDirectory() as tmp:
            c, p, out, db = (os.path.join(tmp, n) for n in ("c.json", "p.json", "r.json", "jobs.db"))
            json.dump([{"name": "Acme", "url": "https://boards.greenhouse.io/acme"}], open(c, "w"))
            profile = {"roles": ["Software Engineer"], "max_exp": 2, "days": 5, "include_internships": True,
                       "grad_year": 2027, "include_unspecified_batch": False}
            json.dump(profile, open(p, "w"))
            rb.refresh(c, p, out, db_path=db)
            jobs = {j["title"]: j for j in store.load_jobs(db)}
            assert sorted(jobs) == ["Software Engineer", "Software Engineer Intern"]
            assert jobs["Software Engineer"]["batch"] == "yes" and "2025, 2026 and 2027 graduates" in jobs["Software Engineer"]["batch_note"]
            assert jobs["Software Engineer"]["apply_url"] == "https://boards.greenhouse.io/acme/jobs/1#app"
            assert jobs["Software Engineer Intern"]["batch"] == "internship"

            json.dump({**profile, "include_unspecified_batch": True}, open(p, "w"))              # also show jobs with no batch stated
            rb.refresh(c, p, out, db_path=db)
            assert sorted(j["batch"] for j in store.load_jobs(db)) == ["internship", "unspecified", "yes"]
            assert store.counts(db)["new"] == 3

            json.dump({**profile, "grad_year": None}, open(p, "w"))                              # no graduation-year filtering at all
            rb.refresh(c, p, out, db_path=db)
            assert sorted(j["title"] for j in store.load_jobs(db)).count("Software Engineer") == 3   # jobs 1, 2, 3
    finally:
        ja.http_get_json = real_get


def test_results_json_is_valid():
    ja.search_company, ja.search_url = fake_search_company, fake_search_url
    profile = dict(rb.DEFAULT_PROFILE)
    results = rb.run_batch([{"name": "A", "slug": "a"}], profile)
    data = rb.serialise(results, profile)
    text = json.dumps(data)                                     # must be serialisable
    back = json.loads(text)
    job = back["results"][0]["jobs"][0]
    assert job["title"] == "Software Engineer" and job["posted"] and job["age_text"]
    assert back["profile"]["days"] == 3 and "generated_at" in back


def test_sample_config_files_are_valid():
    here = os.path.dirname(os.path.abspath(__file__))
    comps = rb.load_json(os.path.join(here, "companies.json"))
    prof = rb.load_json(os.path.join(here, "profile.json"))
    assert all(("slug" in c) or ("url" in c) for c in comps)
    assert prof["roles"] and prof["max_exp"] >= 0


def test_board_cache_is_compressed_bounded_and_never_shared_between_callers():
    import job_agent as ja
    from datetime import datetime, timezone
    calls = []

    def adapter(slug):
        calls.append(slug)
        return [ja.Job(title="Software Engineer", company=slug, location="Pune", url=f"https://x/{slug}/{i}", source="greenhouse",
                       posted=datetime.now(timezone.utc), date_kind="published", description="text " * 2000) for i in range(30)]
    saved = dict(ja.ADAPTERS), ja.BOARD_CACHE_BYTES
    ja.ADAPTERS["greenhouse"] = adapter
    ja.clear_board_cache()
    try:
        a = ja.fetch_board_cached("greenhouse", "one")
        b = ja.fetch_board_cached("greenhouse", "one")
        assert calls == ["one"] and a is not b                                   # downloaded once, but separate copies
        a[0].countries = ["Russia"]
        assert ja.fetch_board_cached("greenhouse", "one")[0].countries == []      # one caller cannot change another's jobs
        blob = ja._BOARD_CACHE[("greenhouse", "one")][2]
        assert blob < 30 * 10000 / 5                                               # far smaller than the raw text
        with ja.board_scope():                                                     # inside a scope: unpacked once
            assert ja.fetch_board_cached("greenhouse", "one") is ja.fetch_board_cached("greenhouse", "one")
        ja.BOARD_CACHE_BYTES = int(blob * 2.5)                                     # room for two boards only
        for slug in ("two", "three", "four"):
            ja.fetch_board_cached("greenhouse", slug)
        assert sum(e[2] for e in ja._BOARD_CACHE.values()) <= ja.BOARD_CACHE_BYTES and len(ja._BOARD_CACHE) <= 2
        assert ("greenhouse", "four") in ja._BOARD_CACHE                           # the newest stays, the oldest go
    finally:
        ja.ADAPTERS.clear()
        ja.ADAPTERS.update(saved[0])
        ja.BOARD_CACHE_BYTES = saved[1]
        ja.clear_board_cache()


def test_a_cached_not_found_error_does_not_leak_memory():
    import gc
    import weakref
    import job_agent as ja
    from datetime import datetime, timezone

    class Marker(list):
        pass
    holder = []

    def adapter(slug):
        raise ja.PortalNotFound("no such board")
    saved = dict(ja.ADAPTERS)
    ja.ADAPTERS["lever"] = adapter
    ja.clear_board_cache()
    try:
        depth = 0
        for _ in range(60):
            big = Marker([ja.Job(title="t", company="c", location="l", url="u", source="s", posted=datetime.now(timezone.utc),
                                 date_kind="published", description="x" * 1000)])
            holder.append(weakref.ref(big))
            try:
                ja.fetch_board_cached("lever", "nope")
            except ja.PortalNotFound as e:
                tb, depth = e.__traceback__, 0
                while tb:
                    depth, tb = depth + 1, tb.tb_next
            del big
        gc.collect()
        assert depth <= 2                                                          # a fresh exception each time: no growing chain
        assert sum(1 for r in holder if r() is not None) == 0                      # nothing keeps earlier job lists alive
    finally:
        ja.ADAPTERS.clear()
        ja.ADAPTERS.update(saved)
        ja.clear_board_cache()


def test_run_batch_loads_each_company_once_for_all_roles_and_keeps_result_order():
    import job_agent as ja
    import run_batch as rb
    seen, inside = [], []
    real = rb.run_one
    rb.run_one = lambda entry, role, profile: (seen.append((entry["name"], role)), inside.append(getattr(ja._SCOPE, "memo", None) is not None),
                                               {"status": "no_role", "jobs": [], "company": entry["name"], "role": role})[2]
    ticks = []
    try:
        out = rb.run_batch([{"name": "A", "slug": "a"}, {"name": "B", "slug": "b"}, {"name": "C", "slug": "c"}],
                           {"roles": ["R1", "R2"]}, workers=3, progress=None, on_progress=lambda d, t: ticks.append((d, t)))
    finally:
        rb.run_one = real
    assert [(r["company"], r["role"]) for r in out] == [(c, r) for r in ("R1", "R2") for c in "ABC"]   # role-major, stable
    assert len(seen) == 6 and all(inside) and ticks[0] == (0, 6) and ticks[-1] == (6, 6)
    assert [d for d, _ in ticks] == list(range(7))


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
    print("All batch tests passed.")
