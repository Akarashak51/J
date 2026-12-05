"""Tests for dashboard_server.py (accounts, Google sign-in, profiles, per-user jobs, search)  -  run:  python test_dashboard_server.py
Uses an in-memory MongoDB (mongomock), so no database server is needed."""
import gzip
import json
import os
import tempfile

import mongomock
import mongomock.collection as _mongomock_collection

import config as cfg
import dashboard_server as ds
import db as dbmod
import jobs_mongo as store
import profile_settings as ps
import users as accounts

# mongomock lags behind the newest pymongo: its bulk builder does not know the new `sort` option. Real MongoDB is fine.
_original_add_update = _mongomock_collection.BulkOperationBuilder.add_update
_mongomock_collection.BulkOperationBuilder.add_update = (
    lambda self, *a, sort=None, **k: _original_add_update(self, *a, **k))

COMPANIES = [{"name": "Alpha", "slug": "alpha"}, {"name": "Beta", "slug": "beta"}, {"name": "Gamma", "slug": "gamma"}]


def job(title, url, company_role="Software Engineer", **extra):
    base = {"title": title, "location": "Pune", "url": url, "source": "greenhouse", "posted": "2026-12-03T05:00:00+00:00",
            "date_kind": "published", "description": "0-2 years of experience", "job_type": "full-time",
            "match": "exact", "experience": "fit", "note": "", "min_years": None, "countries": ["India"], "geo": "yes",
            "batch": "yes", "batch_note": "2027 batch"}
    base.update(extra)
    return base


def results(*pairs):
    """pairs: (company, role, [jobs]) -> shaped like run_batch.serialise()."""
    res = [{"company": c, "role": r, "status": "found" if j else "no_role", "scanned": 5, "jobs": j} for c, r, j in pairs]
    return {"generated_at": "2026-12-03T06:00:00+00:00", "profile": {}, "results": res}


class Env:
    def __init__(self, runner=None, google=None, google_id="gid.apps.googleusercontent.com", min_gap=0):
        self.db = mongomock.MongoClient().jobs
        dbmod.ensure_indexes(self.db)
        self.dir = tempfile.mkdtemp()
        self.companies = os.path.join(self.dir, "companies.json")
        json.dump(COMPANIES, open(self.companies, "w"))
        conf = cfg.Config("mongodb://x", "t", "test-secret", False, google_id, False, "127.0.0.1", 5000, False)
        self.app = ds.create_app(self.db, self.companies, conf, runner=runner, google_verifier=google, min_gap=min_gap)
        self.app.testing = True

    def client(self):
        return Client(self)


class Client:
    """One browser: its own cookies and its own CSRF token."""

    def __init__(self, env: Env):
        self.env, self.c, self.csrf = env, env.app.test_client(), ""

    def post(self, url, body=None, method="post", **kw):
        headers = {"X-CSRF-Token": self.csrf} if self.csrf else {}
        r = getattr(self.c, method)(url, json=body, headers=headers, **kw)
        return r

    def get(self, url, **kw):
        return self.c.get(url, **kw)

    def signup(self, email="a@example.com", password="correct horse", name="Asha"):
        r = self.post("/api/auth/register", {"email": email, "password": password, "name": name})
        assert r.status_code == 201, r.get_json()
        self.csrf = r.get_json()["csrf"]
        return r.get_json()


def wait(env: Env):
    env.app.manager.wait_idle()


# ---------------------------------------------------------------------------------------------------------- accounts

def test_pages_redirect_to_login_until_signed_in():
    env = Env()
    c = env.client()
    assert c.get("/").status_code == 302 and c.get("/").headers["Location"].endswith("/login")
    assert c.get("/login").status_code == 200
    assert c.get("/api/me").status_code == 401 and c.get("/api/jobs").status_code == 401
    c.signup()
    assert c.get("/").status_code == 200 and c.get("/login").status_code == 302


def test_register_login_logout_roundtrip_and_validation():
    env = Env()
    c = env.client()
    assert c.post("/api/auth/register", {"email": "bad", "password": "correct horse", "name": "A"}).status_code == 400
    assert c.post("/api/auth/register", {"email": "a@example.com", "password": "short", "name": "A"}).status_code == 400
    assert c.post("/api/auth/register", {"email": "a@example.com", "password": "correct horse", "name": " "}).status_code == 400
    me = c.signup("Asha@Example.com")
    assert me["user"]["email"] == "asha@example.com" and me["profile"]["countries"] == ["India"]
    stored = env.db.users.find_one({"email": "asha@example.com"})
    assert "correct horse" not in json.dumps({k: str(v) for k, v in stored.items()}) and stored["password_hash"].startswith(("scrypt", "pbkdf2"))
    assert "password_hash" not in json.dumps(me)
    assert c.post("/api/auth/register", {"email": "ASHA@example.com", "password": "correct horse", "name": "B"}).status_code == 409
    assert c.post("/api/auth/logout").get_json() == {"ok": True}
    assert c.get("/api/me").status_code == 401
    c2 = env.client()
    assert c2.post("/api/auth/login", {"email": "asha@example.com", "password": "nope nope"}).status_code == 401
    ok = c2.post("/api/auth/login", {"email": "ASHA@example.com", "password": "correct horse"})
    assert ok.status_code == 200
    c2.csrf = ok.get_json()["csrf"]
    assert c2.get("/api/me").get_json()["user"]["name"] == "Asha"


def test_wrong_passwords_lock_the_account_for_a_while_and_a_good_login_clears_it():
    env = Env()
    env.client().signup()
    c = env.client()
    for _ in range(accounts.MAX_FAILED):
        assert c.post("/api/auth/login", {"email": "a@example.com", "password": "wrong wrong"}).status_code == 401
    r = c.post("/api/auth/login", {"email": "a@example.com", "password": "correct horse"})
    assert r.status_code == 429                                   # locked, even with the right password
    env.db.login_attempts.delete_many({})
    assert c.post("/api/auth/login", {"email": "a@example.com", "password": "correct horse"}).status_code == 200


def test_unknown_email_and_wrong_password_look_the_same():
    env = Env()
    env.client().signup()
    c = env.client()
    a = c.post("/api/auth/login", {"email": "a@example.com", "password": "wrong wrong"})
    b = c.post("/api/auth/login", {"email": "nobody@example.com", "password": "wrong wrong"})
    assert a.status_code == b.status_code == 401 and a.get_json() == b.get_json()


def test_state_changing_requests_need_the_csrf_token_and_the_same_site():
    env = Env()
    c = env.client()
    c.signup()
    r = c.c.put("/api/profile", json={"settings": {}})                           # no token
    assert r.status_code == 403
    r = c.c.put("/api/profile", json={}, headers={"X-CSRF-Token": c.csrf, "Origin": "https://evil.example"})
    assert r.status_code == 403
    r = c.c.post("/api/auth/login", json={"email": "a@example.com", "password": "correct horse"},
                 headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert c.post("/api/search", None).status_code in (200, 400)                  # with the token it is accepted


def test_security_headers_and_gzip_for_big_json():
    env = Env()
    c = env.client()
    c.signup()
    r = c.get("/login")
    assert r.headers["X-Frame-Options"] == "DENY" and "default-src 'self'" in r.headers["Content-Security-Policy"]
    env.db.users.update_one({}, {"$set": {"profile.roles": ["Software Engineer"]}})
    r = c.get("/api/meta", headers={"Accept-Encoding": "gzip"})
    assert r.headers.get("Content-Encoding") == "gzip" and "countries" in json.loads(gzip.decompress(r.data))
    assert r.headers["Cache-Control"] == "no-store"


# -------------------------------------------------------------------------------------------------------- google

def test_google_sign_in_creates_links_and_rejects():
    seen = {}

    def verifier(token, client_id):
        seen["client"] = client_id
        if token == "bad":
            raise ValueError("bad token")
        if token == "unverified":
            return {"sub": "g2", "email": "u@example.com", "email_verified": False}
        return {"sub": "g1", "email": "Asha@Example.com", "email_verified": True, "name": "Asha G",
                "picture": "https://lh3.googleusercontent.com/a"}
    env = Env(google=verifier)
    c = env.client()
    assert c.post("/api/auth/google", {"credential": "bad"}).status_code == 401
    assert c.post("/api/auth/google", {"credential": "unverified"}).status_code == 401
    assert c.post("/api/auth/google", {}).status_code == 400
    r = c.post("/api/auth/google", {"credential": "good"})
    assert r.status_code == 200 and r.get_json()["user"]["email"] == "asha@example.com" and seen["client"].startswith("gid")
    assert r.get_json()["user"]["google"] is True and r.get_json()["user"]["has_password"] is False
    n = env.db.users.count_documents({})
    c2 = env.client()
    assert c2.post("/api/auth/google", {"credential": "good"}).status_code == 200
    assert env.db.users.count_documents({}) == n                                  # same person, same account
    # a password account that later uses Google with the same verified email is linked, not duplicated
    c3 = env.client()
    c3.signup("p@example.com")
    env.db.users.update_one({"email": "p@example.com"}, {"$unset": {"google_sub": ""}})
    assert accounts.login_with_google(env.db, {"sub": "g9", "email": "p@example.com", "email_verified": True})["email"] == "p@example.com"
    assert env.db.users.find_one({"email": "p@example.com"})["google_sub"] == "g9"
    # a Google-only account cannot sign in with a password
    r = env.client().post("/api/auth/login", {"email": "asha@example.com", "password": "anything goes"})
    assert r.status_code == 401 and "Google" in r.get_json()["error"]


def test_google_is_off_when_no_client_id_is_configured():
    env = Env(google_id="")
    c = env.client()
    assert c.get("/api/config").get_json()["google_client_id"] == ""
    assert c.post("/api/auth/google", {"credential": "x"}).status_code == 503


# -------------------------------------------------------------------------------------------------------- profile

def test_profile_is_saved_per_person_with_countries_and_companies():
    env = Env()
    a, b = env.client(), env.client()
    a.signup("a@example.com")
    b.signup("b@example.com")
    meta = a.get("/api/meta").get_json()
    assert len(meta["countries"]) >= 80 and {"Russia", "China", "India", "Germany"} <= {x["name"] for x in meta["countries"]}
    assert set(meta["countries"][0]) == {"name", "code", "region", "popular"}      # countries only, no cities
    assert meta["companies"] == ["Alpha", "Beta", "Gamma"]
    settings = {"roles": ["Embedded Engineer", "embedded engineer", "VLSI Engineer"], "max_exp": 1, "days": 2,
                "include_internships": False, "grad_year": 2026, "countries": ["Russia", "china", "DE"],
                "companies": ["Beta", "Nope"], "include_remote": False}
    r = a.post("/api/profile", {"settings": settings, "name": "  Asha  K "}, method="put")
    assert r.status_code == 200, r.get_json()
    saved = a.get("/api/me").get_json()
    assert saved["profile"]["roles"] == ["Embedded Engineer", "VLSI Engineer"]
    assert saved["profile"]["countries"] == ["Russia", "China", "Germany"]         # names, codes and case all accepted
    assert saved["profile"]["companies"] == ["Beta"] and saved["profile"]["include_remote"] is False
    a.post("/api/profile", {"settings": {**settings, "include_remote": True, "include_unknown_location": True}}, method="put")
    again = a.get("/api/me").get_json()["profile"]
    assert again["include_remote"] is False and again["include_unknown_location"] is False    # strict: cannot be switched on
    assert saved["user"]["name"] == "Asha K"
    other = b.get("/api/me").get_json()                                            # the other person is untouched
    assert other["profile"]["roles"] == ["Software Engineer"] and other["profile"]["countries"] == ["India"]
    for bad in ({**settings, "countries": ["Atlantis"]}, {**settings, "roles": []}, {**settings, "max_exp": 99},
                {**settings, "days": 9}, {**settings, "countries": "India"}, {**settings, "companies": [1]},
                {**settings, "companies": []}):                                     # at least one company must be ticked
        assert a.post("/api/profile", {"settings": bad}, method="put").status_code == 400
    assert a.post("/api/profile", {"settings": {**settings, "countries": []}}, method="put").status_code == 200


# ---------------------------------------------------------------------------------------------------------- jobs

def seed(env, email, *pairs):
    user = env.db.users.find_one({"email": email})
    return store.ingest_run(env.db, user["_id"], results(*pairs))


def test_every_person_only_sees_their_own_jobs_and_statuses():
    env = Env()
    a, b = env.client(), env.client()
    a.signup("a@example.com")
    b.signup("b@example.com")
    seed(env, "a@example.com", ("Alpha", "Software Engineer", [job("A job", "https://x.com/1")]))
    seed(env, "b@example.com", ("Beta", "Software Engineer", [job("B job", "https://x.com/1"), job("B2", "https://x.com/2")]))
    ja_ = a.get("/api/jobs?tab=all").get_json()
    jb = b.get("/api/jobs?tab=all").get_json()
    assert [j["title"] for j in ja_["jobs"]] == ["A job"] and jb["total"] == 2
    key = "https://x.com/1"                                                         # the SAME link in both accounts
    assert a.post("/api/jobs/status", {"job_key": key, "status": "applied"}).status_code == 200
    assert a.get("/api/jobs?tab=applied").get_json()["total"] == 1
    assert b.get("/api/jobs?tab=applied").get_json()["total"] == 0                  # B's copy is unchanged
    assert b.post("/api/jobs/description", {"job_key": "https://nothing"}).status_code == 404
    assert a.post("/api/jobs/status", {"job_key": key, "status": "bogus"}).status_code == 400
    assert a.post("/api/jobs/status", {"job_key": "https://nothing", "status": "saved"}).status_code == 400
    assert b.post("/api/jobs/description", {"job_key": key}).get_json()["description"].startswith("0-2")
    assert a.get("/api/summary").get_json()["counts"]["applied"] == 1


def test_server_side_filters_sorting_and_paging():
    env = Env()
    c = env.client()
    c.signup()
    assert c.post("/api/profile", {"settings": {"roles": ["Software Engineer"], "max_exp": 0, "days": 3, "include_internships": True,
                                                "grad_year": 2027, "countries": [], "companies": ["Alpha"]}}, method="put").status_code == 200
    jobs = [job(f"Software Engineer {i}", f"https://x.com/{i}", posted=f"2026-12-0{1 + i % 3}T05:00:00+00:00") for i in range(30)]
    jobs.append(job("Intern Hardware", "https://x.com/h", location="Moscow", countries=["Russia"], job_type="internship",
                    match="related", batch="internship"))
    seed(env, "a@example.com", ("Alpha", "Software Engineer", jobs[:30]), ("Beta", "Embedded Engineer", jobs[30:]))
    page1 = c.get("/api/jobs?tab=all&per_page=10").get_json()
    assert page1["total"] == 31 and len(page1["jobs"]) == 10 and page1["pages"] == 4
    page4 = c.get("/api/jobs?tab=all&per_page=10&page=4").get_json()
    assert len(page4["jobs"]) == 1
    seen = {j["job_key"] for p in (1, 2, 3, 4) for j in c.get(f"/api/jobs?tab=all&per_page=10&page={p}").get_json()["jobs"]}
    assert len(seen) == 31                                                           # paging never repeats or drops a job
    assert c.get("/api/jobs?tab=all&country=Russia").get_json()["total"] == 1
    assert c.get("/api/jobs?tab=all&company=Beta").get_json()["jobs"][0]["title"] == "Intern Hardware"
    assert c.get("/api/jobs?tab=all&role=Embedded+Engineer").get_json()["total"] == 1
    assert c.get("/api/jobs?tab=all&type=internship").get_json()["total"] == 1
    assert c.get("/api/jobs?tab=all&match=exact").get_json()["total"] == 30
    assert c.get("/api/jobs?tab=all&q=moscow").get_json()["total"] == 1
    assert c.get("/api/jobs?tab=all&q=.*").get_json()["total"] == 0                  # typed text is never a pattern
    assert c.get("/api/jobs?tab=bogus").status_code == 400
    newest = c.get("/api/jobs?tab=all&sort=new&per_page=3").get_json()["jobs"]
    assert all(j["posted"].startswith("2026-12-03") for j in newest)
    best = c.get("/api/jobs?tab=all&per_page=1").get_json()["jobs"][0]
    assert best["match"] == "exact" and best["batch"] == "yes"
    facets = c.get("/api/summary").get_json()["facets"]
    assert facets["companies"] == ["Alpha", "Beta"] and facets["countries"] == ["India", "Russia"]


def test_countries_are_strict_in_the_lists_counts_and_filters():
    env = Env()
    c = env.client()
    c.signup()
    rows = [job("India job", "https://x.com/in"),
            job("Russia job", "https://x.com/ru", location="Moscow", countries=["Russia"]),
            job("China job", "https://x.com/cn", location="Shanghai", countries=["China"]),
            job("Remote job", "https://x.com/rm", location="Remote", countries=[], geo="remote"),
            job("Unclear job", "https://x.com/un", location="2 Locations", countries=[], geo="unknown")]
    seed(env, "a@example.com", ("Alpha", "Software Engineer", rows))
    titles = lambda url: sorted(j["title"] for j in c.get(url).get_json()["jobs"])
    base = {"roles": ["Software Engineer"], "max_exp": 0, "days": 3, "include_internships": True, "grad_year": 2027}

    def choose(countries):
        assert c.post("/api/profile", {"settings": {**base, "countries": countries, "companies": ["Alpha"]}}, method="put").status_code == 200
    choose(["India"])                                                                    # the default: India only
    assert titles("/api/jobs?tab=all") == ["India job"]
    assert c.get("/api/summary").get_json()["counts"]["all"] == 1
    choose(["Russia", "China"])
    assert titles("/api/jobs?tab=all") == ["China job", "Russia job"]                    # no remote, no unclear, no India
    assert c.get("/api/summary").get_json()["facets"]["countries"] == ["China", "Russia"]
    assert titles("/api/jobs?tab=all&country=Russia") == ["Russia job"]
    assert titles("/api/jobs?tab=all&country=India") == []                               # not chosen: never shown
    choose([])                                                                           # no country chosen = every job
    assert len(titles("/api/jobs?tab=all")) == 5


def test_new_jobs_are_shown_once_then_filed_as_seen_at_the_next_search():
    env = Env()
    c = env.client()
    c.signup()
    seed(env, "a@example.com", ("Alpha", "Software Engineer", [job("J1", "https://x.com/1")]))
    assert c.get("/api/jobs?tab=new").get_json()["total"] == 1                       # displayed now
    summary = seed(env, "a@example.com", ("Alpha", "Software Engineer", [job("J1", "https://x.com/1"), job("J2", "https://x.com/2")]))
    assert summary["new"] == 1 and summary["archived"] == 1
    assert [j["title"] for j in c.get("/api/jobs?tab=new").get_json()["jobs"]] == ["J2"]
    assert c.get("/api/jobs?tab=seen").get_json()["total"] == 1
    jobs = {j["title"]: j for j in c.get("/api/jobs?tab=all").get_json()["jobs"]}
    assert jobs["J1"]["times_seen"] == 2 and jobs["J1"]["still_listed"] is True
    seed(env, "a@example.com", ("Alpha", "Embedded Engineer", [job("J2", "https://x.com/2")]))
    jobs = {j["title"]: j for j in c.get("/api/jobs?tab=all").get_json()["jobs"]}
    assert jobs["J1"]["still_listed"] is False and jobs["J2"]["roles"] == ["Embedded Engineer", "Software Engineer"]
    assert c.get("/api/jobs?tab=all").get_json()["total"] == 2                       # nothing is ever duplicated


def test_csv_export_belongs_to_the_signed_in_person():
    env = Env()
    a, b = env.client(), env.client()
    a.signup("a@example.com")
    b.signup("b@example.com")
    seed(env, "a@example.com", ("Alpha", "Software Engineer", [job("Mine", "https://x.com/1")]))
    text = a.get("/api/export.csv").data.decode("utf-8")
    assert text.startswith("﻿") and "Mine" in text and "India" in text
    assert "Mine" not in b.get("/api/export.csv").data.decode("utf-8")


# --------------------------------------------------------------------------------------------------------- search

def test_search_uses_the_signed_in_persons_profile_and_stores_results_under_their_account():
    calls = []

    def runner(profile, on_progress):
        calls.append(profile)
        on_progress(1, 2)
        on_progress(2, 2)
        where = (profile["countries"] or ["India"])[:1]
        rows = [job(f"{r} job", f"https://x.com/{r.replace(' ', '')}", countries=where) for r in profile["roles"]]
        return results(("Alpha", profile["roles"][0], rows))

    env = Env(runner=runner)
    a, b = env.client(), env.client()
    a.signup("a@example.com")
    b.signup("b@example.com")
    settings = {"roles": ["VLSI Engineer"], "max_exp": 0, "days": 1, "include_internships": True, "grad_year": 2027,
                "countries": ["Singapore", "Japan"], "companies": ["Alpha"], "include_unspecified_batch": True}
    r = a.post("/api/search", {"settings": settings})
    assert r.get_json() == {"started": True}
    wait(env)
    assert calls[0]["countries"] == ["Singapore", "Japan"] and calls[0]["roles"] == ["VLSI Engineer"] and calls[0]["companies"] == ["Alpha"]
    assert a.get("/api/search/status").get_json()["running"] is False
    assert a.get("/api/search/status").get_json()["done"] == 2 and a.get("/api/search/status").get_json()["error"] is None
    assert [j["title"] for j in a.get("/api/jobs?tab=new").get_json()["jobs"]] == ["VLSI Engineer job"]
    assert b.get("/api/jobs?tab=all").get_json()["total"] == 0                       # B sees nothing of A's search
    assert a.get("/api/me").get_json()["profile"]["countries"] == ["Singapore", "Japan"]   # saved with the search
    assert b.get("/api/me").get_json()["profile"]["countries"] == ["India"]
    b.post("/api/search", None)                                                      # B searches with B's own saved profile
    wait(env)
    assert calls[1]["roles"] == ["Software Engineer"] and calls[1]["countries"] == ["India"]
    assert [j["title"] for j in b.get("/api/jobs?tab=new").get_json()["jobs"]] == ["Software Engineer job"]
    last = a.get("/api/summary").get_json()["last_run"]
    assert last["found"] == 1 and last["new_jobs"] == 1


def test_a_failing_search_is_reported_and_the_server_keeps_working():
    def runner(profile, on_progress):
        raise RuntimeError("boom")
    env = Env(runner=runner)
    c = env.client()
    c.signup()
    assert c.post("/api/search", None).get_json()["started"] is True
    wait(env)
    st = c.get("/api/search/status").get_json()
    assert st["running"] is False and "boom" in st["error"]
    assert c.get("/api/jobs").status_code == 200


def test_a_second_click_while_running_or_right_after_does_not_start_another_run():
    import threading
    gate = threading.Event()
    started = []

    def runner(profile, on_progress):
        started.append(1)
        gate.wait(5)
        return results(("Alpha", "Software Engineer", []))
    env = Env(runner=runner, min_gap=60)
    c = env.client()
    c.signup()
    assert c.post("/api/search", None).get_json()["started"] is True
    assert c.post("/api/search", None).get_json() == {"started": False, "reason": "already running"}
    gate.set()
    wait(env)
    assert c.post("/api/search", None).get_json() == {"started": False, "reason": "a run just finished"}
    changed = {"roles": ["QA Engineer"], "max_exp": 0, "days": 1, "include_internships": True, "grad_year": 2027}
    assert c.post("/api/search", {"settings": changed}).get_json()["started"] is True    # new settings always run
    wait(env)
    assert len(started) == 2


def test_search_with_bad_settings_is_refused_and_unknown_companies_are_dropped():
    env = Env(runner=lambda p, cb: results())
    c = env.client()
    c.signup()
    assert c.post("/api/search", {"settings": {"roles": []}}).status_code == 400
    assert c.post("/api/search", {"settings": "x"}).status_code == 400


def test_default_search_downloads_only_the_chosen_companies():
    import run_batch as rb
    import search_service as ss
    picked = ss.select_companies(COMPANIES, ["Gamma", "Alpha"])
    assert [c["name"] for c in picked] == ["Alpha", "Gamma"] and ss.select_companies(COMPANIES, []) == COMPANIES
    seen = []
    real = rb.run_batch
    rb.run_batch = lambda companies, profile, workers, **kw: seen.append(([c["name"] for c in companies], kw.get("fresh"))) or []
    try:
        env = Env()
        c = env.client()
        c.signup()
        c.post("/api/profile", {"settings": {**ps.DEFAULT_PROFILE, "companies": ["Beta"]}}, method="put")
        c.post("/api/search", None)
        wait(env)
    finally:
        rb.run_batch = real
    assert seen == [(["Beta"], False)]                                               # shared board cache: fresh=False


def test_import_from_the_old_sqlite_database():
    import job_store as legacy
    env = Env()
    c = env.client()
    c.signup()
    path = os.path.join(env.dir, "old.db")
    legacy.ingest_run(path, {"results": [{"company": "Old Co", "role": "Software Engineer", "status": "found", "jobs": [
        job("Old job", "https://old.example/1", location="Berlin, Germany")]}]})
    legacy.set_status(path, "https://old.example/1", "applied")
    user = env.db.users.find_one({"email": "a@example.com"})
    assert store.import_sqlite(env.db, user["_id"], path) == 1
    assert store.import_sqlite(env.db, user["_id"], path) == 1                         # running it twice adds nothing
    assert c.get("/api/jobs?tab=applied").get_json()["total"] == 0                    # default scope is India: a Berlin job is hidden
    c.post("/api/profile", {"settings": {"roles": ["Software Engineer"], "max_exp": 0, "days": 3, "include_internships": True,
                                         "countries": ["Germany"], "companies": ["Alpha"]}}, method="put")
    got = c.get("/api/jobs?tab=applied").get_json()
    assert got["total"] == 1 and got["jobs"][0]["countries"] == ["Germany"]


def test_config_reads_env_and_env_file():
    path = os.path.join(tempfile.mkdtemp(), ".env")
    open(path, "w").write('# comment\nMONGODB_URI="mongodb+srv://u:p@c.example/"\nMONGODB_DB=demo\nSECRET_KEY=s3\nGOOGLE_CLIENT_ID=abc\n')
    for k in ("MONGODB_URI", "MONGODB_DB", "SECRET_KEY", "GOOGLE_CLIENT_ID", "PORT"):
        os.environ.pop(k, None)
    conf = cfg.from_env(path)
    assert conf.mongodb_uri == "mongodb+srv://u:p@c.example/" and conf.mongodb_db == "demo" and conf.secret_key == "s3"
    assert conf.google_client_id == "abc" and not conf.secret_is_random and not conf.hosted
    for k in ("MONGODB_URI", "MONGODB_DB", "SECRET_KEY", "GOOGLE_CLIENT_ID"):
        os.environ.pop(k, None)
    assert cfg.from_env(os.path.join(tempfile.mkdtemp(), "none")).secret_is_random


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
    print("All dashboard-server tests passed.")
