"""Offline tests for job_agent.py  -  run:  python test_job_agent.py"""
from typing import Any
from datetime import datetime, timedelta, timezone

import job_agent as _ja
ja: Any = _ja

NOW = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)


def mk(title, desc="", hours_ago: int | None = 10, job_type="full-time"):
    posted = None if hours_ago is None else NOW - timedelta(hours=hours_ago)
    return ja.Job(title=title, company="x", location="", url="u", source="test",
                  posted=posted, date_kind="published" if posted else "unknown",
                  description=desc, job_type=job_type)


def test_title_matching():
    q = "Software Engineer"
    assert ja.match_title("Software Engineer", q) == "exact"
    assert ja.match_title("Software Engineer, Backend", q) == "exact"
    assert ja.match_title("Full Stack Developer", q) == "related"
    assert ja.match_title("Software Developer", q) == "related"
    assert ja.match_title("SDE 1", q) == "related"
    assert ja.match_title("Senior Software Engineer", q) == ""
    assert ja.match_title("Marketing Manager", q) == ""
    assert ja.match_title("Staff Software Engineer", q) == ""
    # word boundary: "sde" must not match inside another word
    assert ja.match_title("Wisdeman Analyst", q) == ""


def test_families_do_not_leak_into_each_other():
    for title in ("Hardware Engineer", "Firmware Engineer", "IoT Engineer", "Embedded Engineer"):
        assert ja.match_title(title, "Software Engineer") == "", title
    assert ja.match_title("Embedded Software Engineer", "Software Engineer") == "exact"
    assert ja.match_title("Embedded Software Engineer", "Embedded Engineer") == "related"
    assert ja.match_title("Full Stack Developer", "Embedded Engineer") == ""


def test_embedded_family():
    assert ja.match_title("Firmware Engineer", "Embedded Engineer") == "related"
    assert ja.match_title("IoT Engineer", "Embedded Engineer") == "related"


def test_experience():
    f = lambda t, d: ja.classify_experience(t, d, 2)
    assert f("Software Engineer", "3+ years of experience required") == "reject"
    assert f("Software Engineer", "5 years experience in Python") == "reject"
    assert f("Software Engineer", "0-2 years of experience") == "fit"
    assert f("Software Engineer", "1 year of experience preferred") == "fit"
    assert f("Software Engineer", "We love building things") == "unspecified"
    assert f("Software Engineer - New Grad", "") == "fit"
    assert f("Software Engineer Intern", "") == "fit"
    assert f("Senior Software Engineer", "") == "reject"
    # company blurb must not trigger rejection
    assert f("Software Engineer", "We have been in business for 20 years.") == "unspecified"


def test_freshness_and_ranking():
    jobs = [
        mk("Software Engineer", hours_ago=100),               # too old -> dropped
        mk("Software Engineer", hours_ago=20),                # exact, fresh
        mk("Full Stack Developer", hours_ago=5),              # related, fresher
        mk("Software Developer", hours_ago=None),             # related, date unknown -> kept
        mk("Software Engineer Intern", hours_ago=30),         # internship
    ]
    out = ja.filter_jobs(jobs, "Software Engineer", 2, 3, now=NOW)
    titles = [j.title for j in out]
    assert len(out) == 4
    assert out[0].match == "exact"                            # exact before related
    assert titles[-1] == "Software Developer"                 # unknown date last in its group
    assert any(j.job_type == "internship" for j in out)


def test_no_internships_flag():
    jobs = [mk("Software Engineer Intern", hours_ago=5), mk("Software Engineer", hours_ago=5)]
    out = ja.filter_jobs(jobs, "Software Engineer", 2, 3, include_internships=False, now=NOW)
    assert [j.title for j in out] == ["Software Engineer"]


def test_experience_long_phrasing():
    f = lambda d: ja.classify_experience("Software Engineer", d, 2)
    assert f("4+ years of professional software development experience required") == "reject"
    assert f("Minimum of 4 years of hands-on experience with C++") == "reject"
    assert f("Experience: 5+ years in distributed systems") == "reject"
    assert f("Bachelor's degree and 4+ years of work experience") == "reject"


NVIDIA_JD = (
    "NVIDIA has been transforming computer graphics for more than 25 years. "
    "What You'll Be Doing: Build workflow definitions. "
    "What We Need To See: BS/MS in Computer Science, or equivalent experience. "
    "4+ years developing production software, or equivalent demonstrated scope. "
    "Strong programming in Go, Python, C++. "
    "Ways To Stand Out From The Crowd: 1 year of Rust. Applications accepted until October 12.")


def test_real_nvidia_posting_is_rejected():
    assert ja.min_years_required(NVIDIA_JD) == 4
    assert ja.classify_experience("Software Engineer, Workflow Systems", NVIDIA_JD, 2) == "reject"
    assert ja.classify_experience("Software Engineer, Workflow Systems", NVIDIA_JD, 4) != "reject"


def test_company_history_is_not_a_requirement():
    jd = "We have grown for more than 25 years and offer a 4 year vesting plan after the first year."
    assert ja.classify_experience("Software Engineer", jd, 2) == "unspecified"
    jd2 = "Over 5 years of experience building services is required."
    assert ja.classify_experience("Software Engineer", jd2, 2) == "reject"


def test_workday_detail_failure_is_reported():
    ja.REQUEST_DELAY = 0

    def fake_post(url, payload):
        if payload["offset"] > 0:
            return {"jobPostings": []}
        return {"jobPostings": [{"title": "Software Engineer", "externalPath": "/job/A/X_R1",
                                 "postedOn": "Posted Today", "locationsText": "A"}]}

    def failing_get(url):
        raise ja.PortalError("HTTP 403 from " + url)

    ja.http_post_json, ja.http_get_json = fake_post, failing_get
    jobs = ja.fetch_workday("x.wd1.myworkdayjobs.com", "x", "Site", "Software Engineer", 3)
    assert len(jobs) == 1 and "HTTP 403" in jobs[0].note and jobs[0].description == ""

    ja.http_get_json = lambda url: {"jobPostingInfo": {"title": "x"}}
    jobs = ja.fetch_workday("x.wd1.myworkdayjobs.com", "x", "Site", "Software Engineer", 3)
    assert "no jobDescription" in jobs[0].note


def test_internal_is_not_internship():
    assert not ja.is_intern("Software Engineer, Internal Identity")
    assert not ja.is_intern("International Software Engineer")
    assert ja.is_intern("Software Engineer Intern")
    assert ja.is_intern("Summer Internship 2027")
    out = ja.filter_jobs([mk("Software Engineer, Internal Tools", hours_ago=5)],
                         "Software Engineer", 2, 3, now=NOW)
    assert out[0].job_type == "full-time"


def test_experience_rejects_in_filter():
    jobs = [mk("Software Engineer", desc="Requires 4+ years of experience", hours_ago=2)]
    assert ja.filter_jobs(jobs, "Software Engineer", 2, 3, now=NOW) == []


def test_detect_from_url():
    d = ja.detect_from_url("https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/jobs")
    assert d == {"ats": "workday", "host": "nvidia.wd5.myworkdayjobs.com",
                 "tenant": "nvidia", "site": "NVIDIAExternalCareerSite"}
    d = ja.detect_from_url("https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite")
    assert d is not None and d["site"] == "NVIDIAExternalCareerSite"
    assert ja.detect_from_url("https://boards.greenhouse.io/stripe") == {"ats": "greenhouse", "slug": "stripe"}
    assert ja.detect_from_url("https://jobs.lever.co/spotify/abc") == {"ats": "lever", "slug": "spotify"}
    assert ja.detect_from_url("https://example.com/careers") is None


def test_parse_workday_posted():
    assert ja.parse_workday_posted("Posted Today") == 0
    assert ja.parse_workday_posted("Posted Yesterday") == 1
    assert ja.parse_workday_posted("Posted 3 Days Ago") == 3
    assert ja.parse_workday_posted("Posted 30+ Days Ago") == 30
    assert ja.parse_workday_posted("") is None


def test_workday_fetch_with_mock():
    ja.REQUEST_DELAY = 0
    sent = []

    def fake_post(url, payload):
        sent.append(payload["searchText"])
        if payload["offset"] > 0:
            return {"jobPostings": []}
        return {"jobPostings": [
            {"title": "Software Engineer", "externalPath": "/job/Pune/SE_R1", "postedOn": "Posted Today", "locationsText": "Pune"},
            {"title": "Software Engineer", "externalPath": "/job/Pune/SE_R2", "postedOn": "Posted 10 Days Ago", "locationsText": "Pune"},
            {"title": "Senior Software Engineer", "externalPath": "/job/Pune/SE_R3", "postedOn": "Posted Today", "locationsText": "Pune"},
            {"title": "Software Developer", "externalPath": "/job/Pune/SD_R4", "postedOn": "Posted 2 Days Ago", "locationsText": "Pune"},
        ]}

    def fake_get(url):
        return {"jobPostingInfo": {"jobDescription": "<p>0-2 years of experience</p>"}}

    ja.http_post_json, ja.http_get_json = fake_post, fake_get
    jobs = ja.fetch_workday("x.wd1.myworkdayjobs.com", "x", "Site", "Software Engineer", 3)
    titles = sorted(j.title for j in jobs)
    assert titles == ["Software Developer", "Software Engineer"]      # old + senior dropped
    assert all(j.description.startswith("0-2 years") for j in jobs)
    assert all(j.url.startswith("https://x.wd1.myworkdayjobs.com/Site/job/") for j in jobs)
    assert all(j.apply_url == j.url + "/apply" for j in jobs)                          # Workday: the /apply page
    assert jobs.seen == 4                                             # all postings counted, not just matches
    assert len(sent) > 1                                              # related terms searched too
    final = ja.filter_jobs(jobs, "Software Engineer", 2, 3)
    assert len(final) == 2 and all(j.experience == "fit" for j in final)


def test_ashby_adapter_and_url_detection():
    assert ja.detect_from_url("https://jobs.ashbyhq.com/openai") == {"ats": "ashby", "slug": "openai"}
    deep = ja.detect_from_url("https://jobs.ashbyhq.com/openai/abc-123")
    assert deep is not None and deep["slug"] == "openai"
    payload = {"apiVersion": "1", "jobs": [
        {"title": "Software Engineer", "location": "Bengaluru", "isListed": True, "employmentType": "FullTime",
         "publishedAt": (NOW - timedelta(hours=5)).isoformat(), "jobUrl": "https://jobs.ashbyhq.com/x/1",
         "descriptionPlain": "0-2 years of experience"},
        {"title": "Software Engineer Intern", "location": "Remote", "isListed": True, "employmentType": "Intern",
         "publishedAt": (NOW - timedelta(hours=5)).isoformat(), "jobUrl": "https://jobs.ashbyhq.com/x/2",
         "descriptionHtml": "<p>Summer role</p>"},
        {"title": "Hidden Role", "isListed": False, "jobUrl": "https://jobs.ashbyhq.com/x/3"},
    ]}
    ja.http_get_json = lambda url: payload
    jobs = ja.fetch_ashby("x")
    assert [j.title for j in jobs] == ["Software Engineer", "Software Engineer Intern"]      # unlisted skipped
    assert jobs[1].job_type == "internship" and jobs[1].description == "Summer role"
    assert jobs[0].source == "ashby" and jobs[0].posted is not None
    out = ja.filter_jobs(jobs, "Software Engineer", 2, 3, now=NOW)
    assert len(out) == 2 and "ashby" in ja.ADAPTERS


STRIPE_JD = ("Who you are We are looking for someone who meets the minimum requirements to be considered for the role. "
             "If you meet these requirements, you are encouraged to apply. The preferred qualifications are a bonus, "
             "not a requirement. Minimum requirements 4+ years of experience in building, shipping, and maintaining "
             "backend software in a production environment Proficiency in Java or Ruby "
             "Preferred qualifications 2 years of Rust")
FIGMA_JD = ("We would love to hear from you if you have: Current enrollment as a 4th or 5th year senior PhD student "
            "pursuing a PhD in Computer Graphics, Media Processing, or a related field. This is a 12 or 16-week internship.")
NVIDIA_PERF_JD = ("NVIDIA has been transforming computer graphics for more than 25 years. What we need to see: BS or MS "
                  "degree in Computer Engineering, or related degree (or equivalent experience). 2+ years of relevant "
                  "computer architecture or SW development experience.")
NVIDIA_FAE_JD = ("What we need to see: BS or MS in Electrical Engineering or Computer Science or equivalent experience "
                 "2+ years of work-related experience in a high-tech electronics industry in an embedded design role")


def test_real_postings_from_the_first_dashboard_run():
    f = lambda title, jd: ja.classify_experience(title, jd, 2)
    assert ja.min_years_required(STRIPE_JD) == 4                          # 'preferred qualifications are a bonus' no longer hides it
    assert f("Software Engineer, Storage Integrations", STRIPE_JD) == "reject"
    assert f("PhD Intern, Software Engineer - Graphics (2027)", FIGMA_JD) == "reject"
    assert f("System Software Engineer - Performance", NVIDIA_PERF_JD) == "fit"
    assert f("Field Applications Engineer, Embedded Systems - NALA", NVIDIA_FAE_JD) == "fit"
    assert ja.min_years_required(NVIDIA_PERF_JD) == 2 and ja.min_years_required(NVIDIA_FAE_JD) == 2


def test_phd_rule_is_not_too_greedy():
    assert not ja.requires_phd("Software Engineer", "0-2 years of experience. PhD preferred.")
    assert ja.requires_phd("Research Intern (Ph.D.)", "")
    assert ja.requires_phd("Intern", "Open to a PhD student in machine learning")
    assert ja.classify_experience("Software Engineer", "0-2 years of experience. PhD preferred.", 2) == "fit"


def test_preferred_years_are_ignored_but_required_years_use_the_largest():
    assert ja.min_years_required("Minimum requirements 1 year of Python and 3 years of backend experience") == 3
    assert ja.min_years_required("Basic qualifications 1+ years of Java. Preferred qualifications 5+ years of Go") == 1
    assert ja.min_years_required("Ways to stand out: 4 years of Rust") is None


def test_exact_means_the_whole_role_phrase_is_in_the_title():
    assert ja.match_title("Embedded Engineer II", "Embedded Engineer") == "exact"
    assert ja.match_title("Field Applications Engineer, Embedded Systems - NALA", "Embedded Engineer") == "related"
    assert ja.match_title("Software Engineer, Storage Integrations", "Software Engineer") == "exact"


def test_kept_jobs_record_the_years_they_ask_for():
    j = mk("Software Engineer", desc=NVIDIA_PERF_JD, hours_ago=5)
    out = ja.filter_jobs([j], "Software Engineer", 2, 3, now=NOW)
    assert out[0].min_years == 2
    j2 = mk("Software Engineer", desc="We love building things", hours_ago=5)
    assert ja.filter_jobs([j2], "Software Engineer", 2, 3, now=NOW)[0].min_years is None


def test_filter_does_not_modify_shared_jobs():
    shared = mk("Software Engineer", desc="0-2 years of experience", hours_ago=5)
    ja.filter_jobs([shared], "Software Engineer", 2, 3, now=NOW)
    assert shared.match == "" and shared.experience == "" and shared.min_years is None   # the original is untouched
    first = ja.filter_jobs([shared], "Software Engineer", 2, 3, now=NOW)[0]
    second = ja.filter_jobs([shared], "Embedded Engineer", 2, 3, now=NOW)
    assert first.match == "exact" and second == []                                       # roles cannot overwrite each other


def test_board_is_downloaded_once_for_several_roles():
    calls = []

    def fresh(title):                    # dated relative to the REAL clock, because search_url uses the real clock
        return ja.Job(title=title, company="acme", location="", url="u", source="test",
                      posted=datetime.now(timezone.utc) - timedelta(hours=5), date_kind="published",
                      description="0-2 years of experience")

    def fake_board(slug):
        calls.append(slug)
        return [fresh("Software Engineer"), fresh("Embedded Engineer")]

    saved = dict(ja.ADAPTERS)
    ja.ADAPTERS.clear()
    ja.ADAPTERS["greenhouse"] = fake_board
    try:
        ja.clear_board_cache()
        a = ja.search_url("https://boards.greenhouse.io/acme", "Software Engineer", 2, 3)
        b = ja.search_url("https://boards.greenhouse.io/acme", "Embedded Engineer", 2, 3)
        assert calls == ["acme"]                                                          # one download for two roles
        assert [j.title for j in a["jobs"]] == ["Software Engineer"] and [j.title for j in b["jobs"]] == ["Embedded Engineer"]
        ja.clear_board_cache()
        ja.search_url("https://boards.greenhouse.io/acme", "Software Engineer", 2, 3)
        assert calls == ["acme", "acme"]                                                  # a new batch downloads again
    finally:
        ja.ADAPTERS.clear()
        ja.ADAPTERS.update(saved)
        ja.clear_board_cache()


def test_failed_board_is_remembered_within_a_batch():
    calls = []

    def broken(slug):
        calls.append(slug)
        raise ja.PortalError("HTTP 500")

    saved = dict(ja.ADAPTERS)
    ja.ADAPTERS.clear()
    ja.ADAPTERS["lever"] = broken
    try:
        ja.clear_board_cache()
        for role in ("Software Engineer", "Embedded Engineer"):
            res = ja.search_url("https://jobs.lever.co/acme", role, 2, 3)
            assert res["status"] == "unreachable" and "HTTP 500" in res["reason"]
        assert calls == ["acme"]
    finally:
        ja.ADAPTERS.clear()
        ja.ADAPTERS.update(saved)
        ja.clear_board_cache()


BATCH_CASES = [
    ("We are hiring 2027 graduates for this role.", False, "yes"),
    ("Eligibility: B.Tech / BE 2025, 2026 and 2027 batch.", False, "yes"),
    ("Open to 2025-2027 pass-outs.", False, "yes"),
    ("Open to 2025 to 2027 graduates", False, "yes"),
    ("Batch 2026-27 freshers welcome", False, "yes"),
    ("2026 batch freshers only.", False, "no"),
    ("Graduates of 2024 or 2025 may apply.", False, "no"),
    ("Class of 2027 candidates.", False, "yes"),
    ("Class of 2026 candidates.", False, "no"),
    ("Expected graduation date between December 2026 and June 2027.", False, "yes"),
    ("Expected graduation between December 2025 and June 2026.", False, "no"),
    ("Graduating in 2027 or later", False, "yes"),
    ("Graduating in 2026 or later", False, "yes"),
    ("Graduating in 2028", False, "no"),
    ("Open to final year students.", False, "yes"),
    ("Open to pre-final year students only.", False, "no"),
    ("Currently pursuing a Bachelor's degree. Summer internship.", True, "internship"),
    ("Fresh graduates welcome. Strong Python skills.", False, "unspecified"),
    ("Founded in 2015, we have grown since 2020. Copyright 2027.", False, "unspecified"),
    ("Since 2019 our graduate programme has welcomed hundreds of freshers.", False, "unspecified"),
    ("2026 batch only. Since 2019 our graduate programme has grown.", False, "no"),
    ("We hired the class of 2019 graduates and now hire 2027 graduates.", False, "yes"),
    ("", False, "unverified"),
]


def test_graduation_year_rule_on_realistic_phrasings():
    for text, intern, want in BATCH_CASES:
        got = ja.batch_eligibility("Software Engineer", text, 2027, intern)
        assert got.status == want, (text, got)
    r = ja.batch_eligibility("Software Engineer", "Apply now. We welcome 2025, 2026 and 2027 graduates. Great benefits.", 2027)
    assert r.status == "yes" and "2025, 2026 and 2027 graduates" in r.note                # the deciding sentence is kept
    assert ja.batch_eligibility("Software Engineer - New Grad 2027", "Join us.", 2027).status == "yes"
    assert ja.batch_eligibility("Engineer", "2026 batch only", 2026).status == "yes"      # works for any graduation year
    assert ja.batch_eligibility("Engineer", "2026 batch only", 2027).status == "no"


def test_filter_keeps_only_jobs_open_to_the_graduation_year():
    def job(title, desc, kind="full-time"):
        return mk(title, desc=desc, hours_ago=5, job_type=kind)

    jobs = [job("Software Engineer", "0-2 years. 2027 batch graduates welcome."),         # names 2027
            job("Software Engineer", "0-2 years. 2026 batch only."),                       # other batch
            job("Software Engineer", "0-2 years of experience."),                          # never says which batch
            job("Software Engineer Intern", "Currently pursuing a degree.", "internship"),
            job("Software Engineer", "")]                                                  # description could not be read
    out = ja.filter_jobs(jobs, "Software Engineer", 2, 3, now=NOW, grad_year=2027)
    assert [(j.batch, j.title) for j in out] == [("yes", "Software Engineer"), ("internship", "Software Engineer Intern"),
                                                  ("unverified", "Software Engineer")]
    assert "2027 batch" in out[0].batch_note
    lenient = ja.filter_jobs(jobs, "Software Engineer", 2, 3, now=NOW, grad_year=2027, include_unspecified=True)
    assert [j.batch for j in lenient] == ["yes", "internship", "unverified", "unspecified"]   # best matches first
    assert len(ja.filter_jobs(jobs, "Software Engineer", 2, 3, now=NOW)) == 5                 # no year chosen: nothing filtered
    assert {j.batch for j in ja.filter_jobs(jobs, "Software Engineer", 2, 3, now=NOW)} == {""}
    assert [j.batch for j in ja.filter_jobs(jobs, "Software Engineer", 2, 3, now=NOW, grad_year=2026)][0] == "yes"


def test_apply_links_for_every_portal():
    assert ja.greenhouse_apply_url("https://boards.greenhouse.io/figma/jobs/1?gh_jid=1") == "https://boards.greenhouse.io/figma/jobs/1?gh_jid=1#app"
    assert ja.greenhouse_apply_url("https://job-boards.greenhouse.io/x/jobs/1#old") == "https://job-boards.greenhouse.io/x/jobs/1#app"
    assert ja.greenhouse_apply_url("https://stripe.com/jobs/search?gh_jid=9") == "https://stripe.com/jobs/search?gh_jid=9"   # company-hosted
    ja.http_get_json = lambda url: {"jobs": [{"title": "SE", "absolute_url": "https://boards.greenhouse.io/x/jobs/1",
                                              "first_published": "2026-10-16T05:00:00Z", "location": {"name": "Pune"}, "content": "<p>hi</p>"}]}
    assert ja.fetch_greenhouse("x")[0].apply_url == "https://boards.greenhouse.io/x/jobs/1#app"
    ja.http_get_json = lambda url: [{"text": "SE", "hostedUrl": "https://jobs.lever.co/x/1", "applyUrl": "https://jobs.lever.co/x/1/apply",
                                     "createdAt": 1700000000000, "descriptionPlain": "d", "categories": {}},
                                    {"text": "SE2", "hostedUrl": "https://jobs.lever.co/x/2", "createdAt": 1700000000000,
                                     "descriptionPlain": "d", "categories": {}}]
    lever = ja.fetch_lever("x")
    assert [j.apply_url for j in lever] == ["https://jobs.lever.co/x/1/apply", "https://jobs.lever.co/x/2"]
    ja.http_get_json = lambda url: {"jobs": [{"title": "A", "jobUrl": "https://jobs.ashbyhq.com/x/1", "applyUrl": "https://jobs.ashbyhq.com/x/1/application"},
                                             {"title": "B", "jobUrl": "https://jobs.ashbyhq.com/x/2"}]}
    assert [j.apply_url for j in ja.fetch_ashby("x")] == ["https://jobs.ashbyhq.com/x/1/application", "https://jobs.ashbyhq.com/x/2"]
    j = mk("Software Engineer", desc="0-2 years", hours_ago=5)
    assert j.apply_url == "" and ja.filter_jobs([j], "Software Engineer", 2, 3, now=NOW)[0].apply_url == j.url   # falls back to the job page


def test_new_role_groups_find_their_own_titles():
    pairs = [("VLSI Engineer", "RTL Design Engineer"), ("Design Verification Engineer", "Physical Design Engineer"),
             ("Hardware Engineer", "PCB Design Engineer"), ("RF Engineer", "Wireless Engineer"), ("QA Engineer", "SDET"),
             ("DevOps Engineer", "Site Reliability Engineer"), ("Graduate Engineer Trainee", "Management Trainee"),
             ("Software Engineer", "Java Developer"), ("Network Engineer", "Telecom Engineer"),
             ("Software Development Engineer", "Software Developer")]
    for query, title in pairs:
        assert ja.match_title(title, query) == "related", (query, title)
    assert ja.match_title("Associate Software Engineer", "Software Engineer") == "exact"


def test_new_role_groups_do_not_leak_into_each_other():
    for query, title in [("Software Engineer", "RTL Design Engineer"), ("Software Engineer", "Test Engineer"),
                         ("Software Engineer", "DevOps Engineer"), ("Embedded Engineer", "Network Engineer"),
                         ("VLSI Engineer", "Software Developer"), ("Data Analyst", "VLSI Engineer"),
                         ("Software Development Engineer", "QA Engineer"), ("Software Development Engineer", "Test Engineer"),
                         ("Hardware Engineer", "Software Engineer"), ("RF Engineer", "Backend Developer")]:
        assert ja.match_title(title, query) == "", (query, title)


def test_one_word_roles_only_match_titles_containing_that_word():
    assert ja.match_title("Financial Analyst II", "Analyst") == "exact"
    assert ja.match_title("Data Scientist", "Analyst") == "" and ja.match_title("Machine Learning Engineer", "Analyst") == ""
    assert ja.match_title("Hardware Intern", "Intern") == "exact" and ja.match_title("Internal Tools Engineer", "Intern") == ""
    assert ja.match_title("Senior Analyst", "Analyst") == ""                                  # seniority is still refused


def test_job_descriptions_keep_their_paragraphs_and_bullets():
    html_in = ("&lt;h2&gt;What you&amp;#39;ll do&lt;/h2&gt;&lt;p&gt;Build things &amp;amp; ship them.&lt;/p&gt;"
               "&lt;ul&gt;&lt;li&gt;Write Python&lt;/li&gt;&lt;li&gt;Review code&lt;br/&gt;daily&lt;/li&gt;&lt;/ul&gt;"
               "&lt;p&gt;Fresh&amp;nbsp;grads welcome&lt;/p&gt;&lt;script&gt;alert(1)&lt;/script&gt;")
    text = ja.html_to_text(html_in)                                   # Greenhouse sends it escaped, like this
    assert text == "What you'll do\n\nBuild things & ship them.\n\n\u2022 Write Python\n\u2022 Review code\ndaily\n\nFresh grads welcome"
    assert "alert" not in text and "<" not in text
    assert ja.html_to_text("<p>a</p>\n\n\n\n<p>b</p>") == "a\n\nb"            # never more than one blank line
    assert ja.html_to_text(None) == "" and ja.html_to_text("") == ""


def test_lever_description_includes_the_requirement_lists():
    posting = {"descriptionPlain": "About the role.", "lists": [
        {"text": "What you'll do", "content": "<li>Build APIs</li><li>Write tests</li>"},
        {"text": "Requirements", "content": "<li>4+ years of experience</li><li>Python</li>"}],
        "additionalPlain": "We welcome 2027 graduates."}
    text = ja.lever_full_text(posting)
    assert text == ("About the role.\n\nWhat you'll do\n\u2022 Build APIs\n\u2022 Write tests\n\n"
                    "Requirements\n\u2022 4+ years of experience\n\u2022 Python\n\nWe welcome 2027 graduates.")
    assert ja.min_years_required(text) == 4 and ja.batch_eligibility("Engineer", text, 2027).status == "yes"   # now visible to the rules
    assert ja.lever_full_text({"description": "<p>Only html</p>"}) == "Only html"
    assert ja.lever_full_text({}) == ""


def test_the_rules_give_the_same_verdicts_on_a_formatted_multi_line_description():
    jd = ("<p>NVIDIA has been transforming computer graphics for more than 25 years.</p><h3>What We Need To See</h3>"
          "<ul><li>BS/MS in Computer Science, or equivalent experience.</li><li>4+ years developing production software.</li></ul>"
          "<h3>Ways To Stand Out</h3><ul><li>1 year of Rust.</li></ul><p>We welcome 2025, 2026 and 2027 graduates.</p>")
    text = ja.html_to_text(jd)
    assert "\n" in text and ja.min_years_required(text) == 4
    assert ja.classify_experience("Software Engineer", text, 2) == "reject"
    assert ja.batch_eligibility("Software Engineer", text, 2027).status == "yes"


def test_workday_description_on_demand():
    assert ja.workday_detail_url("https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/US-CA-Santa-Clara/Title_JR1") == \
        "https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/NVIDIAExternalCareerSite/job/US-CA-Santa-Clara/Title_JR1"
    assert ja.workday_detail_url("https://x.wd1.myworkdayjobs.com/en-US/Careers/job/Pune/Dev_R2").endswith("/cxs/x/Careers/job/Pune/Dev_R2")
    for bad in ("https://boards.greenhouse.io/x/jobs/1", "https://x.wd1.myworkdayjobs.com/OnlySite"):
        try:
            ja.workday_detail_url(bad)
            raise AssertionError("should have refused " + bad)
        except ja.PortalError:
            pass
    seen = []
    ja.http_get_json = lambda url: seen.append(url) or {"jobPostingInfo": {"jobDescription": "<p>Hello</p><ul><li>One</li></ul>"}}
    assert ja.fetch_workday_description("https://x.wd1.myworkdayjobs.com/Careers/job/Pune/Dev_R2") == "Hello\n\n\u2022 One"
    assert seen == ["https://x.wd1.myworkdayjobs.com/wday/cxs/x/Careers/job/Pune/Dev_R2"]


def test_experience_is_read_from_the_whole_jd_in_every_wording():
    f = lambda jd, mx=2: ja.classify_experience("Software Engineer", jd, mx)
    for jd in ("Requires three years of experience.", "Minimum five (5) years of relevant experience.",
               "3 to 5 years experience needed", "At least 3+ yrs of experience in Java.", "Experience: 5-8 years",
               "You bring 36 months of experience."):
        assert f(jd) == "reject", jd                                              # words, ranges, months: all above 2 years
    for jd in ("0-2 years of experience", "Up to 2 years of experience preferred", "Up to three years of experience", "1 to 2 years experience", "2 to 4 years experience (a minimum of 2 qualifies)",
               "18 months of experience", "Freshers can apply.", "No prior experience required.", "Open to recent graduates and entry-level candidates.",
               "Zero years of experience is fine."):
        assert f(jd, 3 if "three" in jd else 2) == "fit", jd
    assert f("We build great products. Join our team.") == "unspecified"          # nothing about experience anywhere: still shown
    assert f("Six month internship. Notice period of 3 months. 12 months contract.") == "unspecified"   # durations are not requirements
    assert ja.min_years_required("Experience in Python: five years") == 5 and ja.min_years_required("up to 2 years of experience") == 0
    assert f("Responsibilities: build APIs. ... Minimum requirements: 4 years of experience. ... Preferred: 1 year of Rust.") == "reject"
    assert ja.classify_experience("Graduate Trainee", "3+ years of experience", 2) == "fit"           # a fresher title still wins


def test_relative_date_boundary():
    j = mk("Software Engineer", hours_ago=72)
    j.date_kind = "relative"
    j.posted = NOW - timedelta(days=3)
    assert len(ja.filter_jobs([j], "Software Engineer", 2, 3, now=NOW)) == 1
    j.posted = NOW - timedelta(days=4)
    assert ja.filter_jobs([j], "Software Engineer", 2, 3, now=NOW) == []


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
    print("All tests passed.")
