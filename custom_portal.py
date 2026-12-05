"""
custom_portal.py
Readers for careers pages that are NOT Workday / Greenhouse / Lever / Ashby.

Known portals with a public job feed (exact, fast):
    oracle         Oracle Cloud HCM   (...oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1)
    smartrecruiters jobs.smartrecruiters.com/<company>
    workable       apply.workable.com/<company>
Any other careers page ("custom"): the page is read and jobs are found in this order
    1. schema.org JobPosting data (what Google for Jobs uses; many company sites publish it)
    2. job data embedded in the page (Next.js / JSON blocks)
    3. a repeated list of job links (/jobs/123-title ...), accepted only when there are at least 3 of one kind
A page that builds its job list only with JavaScript shows nothing here (reported as "0 jobs", never as an error).

Every reader takes the careers link and returns a list of job_agent.Job, or raises PortalNotFound / PortalError,
exactly like the Greenhouse/Lever readers, so the rest of the agent (filters, countries, dashboard) is unchanged.
"""
import gzip
import html
import json
import re
import time
import urllib.error
import urllib.request
from datetime import timezone
from urllib.parse import parse_qs, urljoin, urlparse

import job_agent as ja

MAX_PAGE_BYTES = 2_000_000
MAX_JOBS = 1500
REQUIRE_HTTPS = True          # tests switch this off to use a local server


# ----------------------------------------------------------------------------- quality gate
ROLE_WORDS = re.compile(
    r"(?i)\b(?:engineer\w*|developer\w*|manager\w*|analyst\w*|designer\w*|intern(?:ship)?s?|specialist\w*|lead|leader|director\w*|"
    r"associate\w*|scientist\w*|consultant\w*|executive\w*|officer\w*|architect\w*|head|sales|support|administrator\w*|"
    r"coordinator\w*|technician\w*|researcher\w*|representative\w*|advisor\w*|programmer\w*|tester\w*|qa|sde|sdet|devops|"
    r"trainee\w*|apprentice\w*|product|marketing|recruiter\w*|writer\w*|assistant\w*|supervisor\w*|operator\w*|"
    r"professional\w*|strategist\w*|planner\w*|accountant\w*|auditor\w*|counsel|attorney|nurse\w*|teacher\w*|"
    r"vp|president|partner|expert|owner|agent|buyer|clerk|trader|quant\w*|mechanic\w*|electrician\w*|pilot|chef|cook)\b")


def plausible_jobs(jobs, minimum: int = 2, share: float = 0.4) -> bool:
    """A list is only believed to be job postings when most titles contain a role word (engineer, manager, analyst ...).
    This keeps menus ("Our story", "Press"), product lists and blog links out of the company list."""
    titles = [j.title for j in jobs]
    if len(titles) < minimum:
        return False
    return sum(1 for t in titles if ROLE_WORDS.search(t)) >= share * len(titles)


# ----------------------------------------------------------------------------- helpers
def _text(url: str) -> tuple[str, str]:
    """(final url, page text). Never loops forever: size and time are capped."""
    req = urllib.request.Request(url, headers={"User-Agent": ja.USER_AGENT, "Accept": "text/html,*/*",
                                               "Accept-Encoding": "gzip"})
    try:
        with urllib.request.urlopen(req, timeout=ja.TIMEOUT) as resp:
            raw, deadline = b"", time.time() + 2 * ja.TIMEOUT
            while len(raw) < MAX_PAGE_BYTES and time.time() < deadline:
                chunk = resp.read(65536)
                if not chunk:
                    break
                raw += chunk
            if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                try:
                    raw = gzip.decompress(raw)
                except OSError:
                    pass
            charset = resp.headers.get_content_charset() or "utf-8"
            return resp.geturl(), raw.decode(charset, errors="replace")
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            raise ja.PortalNotFound(url) from e
        raise ja.PortalError(f"HTTP {e.code} from {url}") from e
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise ja.PortalError(f"{type(e).__name__}: {e}") from e


def _company(url: str) -> str:
    host = urlparse(url).netloc.lower().split(":")[0]
    parts = [p for p in host.split(".") if p not in ("www", "careers", "jobs", "career", "apply")]
    return (parts[0] if parts else host) or host


def _job(title, company, location, url, source, posted=None, description="", job_type="full-time") -> "ja.Job":
    return ja.Job(title=" ".join(str(title).split())[:200], company=company, location=" ".join(str(location or "").split())[:200],
                  url=url, source=source, posted=posted, date_kind="published" if posted else "unknown",
                  description=description or "", job_type=job_type, apply_url=url)


def _date(value):
    d = ja.parse_iso(value) if isinstance(value, str) else None
    return d.astimezone(timezone.utc) if d else None


# ----------------------------------------------------------------------------- Oracle Cloud HCM
def fetch_oracle(url: str) -> list:
    u = urlparse(url)
    m = re.search(r"/sites/([A-Za-z0-9_]+)", u.path)
    site = m.group(1) if m else "CX_1"
    host, jobs, offset = u.netloc, [], 0
    while offset < MAX_JOBS:
        api = (f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
               f"&expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber={site},limit=100,offset={offset}")
        data = ja.http_get_json(api)
        items = (data.get("items") or [{}])[0] if isinstance(data, dict) else {}
        batch = items.get("requisitionList") or []
        for r in batch:
            jid = r.get("Id")
            jobs.append(_job(r.get("Title", ""), _company(url), r.get("PrimaryLocation", ""),
                             f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{jid}", "oracle",
                             _date(r.get("PostedDate"))))
        if len(batch) < 100:
            break
        offset += 100
    return jobs


# ----------------------------------------------------------------------------- SmartRecruiters
def fetch_smartrecruiters(url: str) -> list:
    parts = [p for p in urlparse(url).path.split("/") if p]
    if not parts:
        raise ja.PortalNotFound(url)
    cid, jobs, offset = parts[0], [], 0
    while offset < MAX_JOBS:
        data = ja.http_get_json(f"https://api.smartrecruiters.com/v1/companies/{cid}/postings?limit=100&offset={offset}")
        batch = data.get("content") or []
        for p in batch:
            loc = p.get("location") or {}
            where = ", ".join(x for x in (loc.get("city"), loc.get("region"), str(loc.get("country", "")).upper()) if x)
            jobs.append(_job(p.get("name", ""), cid, where, f"https://jobs.smartrecruiters.com/{cid}/{p.get('id')}",
                             "smartrecruiters", _date(p.get("releasedDate"))))
        if len(batch) < 100:
            break
        offset += 100
    return jobs


# ----------------------------------------------------------------------------- Workable
def fetch_workable(url: str) -> list:
    parts = [p for p in urlparse(url).path.split("/") if p]
    if not parts:
        raise ja.PortalNotFound(url)
    slug, jobs, token = parts[0], [], None
    for _ in range(30):
        payload = {"query": "", "location": [], "department": [], "worktype": [], "remote": []}
        if token:
            payload["token"] = token
        data = ja.http_post_json(f"https://apply.workable.com/api/v3/accounts/{slug}/jobs", payload)
        for r in data.get("results") or []:
            loc = r.get("location") or {}
            where = ", ".join(x for x in (loc.get("city"), loc.get("region"), loc.get("country")) if x)
            jobs.append(_job(r.get("title", ""), slug, where, f"https://apply.workable.com/{slug}/j/{r.get('shortcode')}/",
                             "workable", _date(r.get("published"))))
        token = data.get("nextPage")
        if not token or len(jobs) >= MAX_JOBS:
            break
    return jobs


# ----------------------------------------------------------------------------- any other careers page
SCRIPT_JSON_RE = re.compile(r'(?is)<script\b[^>]*type=["\']application/(?:ld\+)?json["\'][^>]*>(.*?)</script>')
NEXT_RE = re.compile(r'(?is)<script\b[^>]*id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>')
ANCHOR_RE = re.compile(r'(?is)<a\b[^>]*?href=["\']([^"\'#][^"\']*)["\'][^>]*>(.*?)</a>')
JOBISH_PATH = re.compile(r"(?i)/(?:jobs?|job-details?|careers?|openings?|positions?|vacanc(?:y|ies)|requisitions?|"
                         r"job-opening|apply|opportunit(?:y|ies)|current-openings)/[^/?#]{4,}")
JOBISH_QUERY = re.compile(r"(?i)(?:job_?id|req_?id|jobid|position_?id|opening_?id|jid|id)=")
NOT_A_JOB = re.compile(r"(?i)^(?:apply(?: now)?|view(?: all)?(?: jobs?| openings?)?|learn more|read more|careers?|jobs?|"
                       r"search(?: jobs)?|sign ?in|log ?in|register|home|contact|about|submit|next|previous|more|back|"
                       r"see all|all jobs|open positions|current openings|join us|join our team|share|filter)\W*$")


def _walk(node, out: list, depth: int = 0) -> None:
    if depth > 8 or len(out) >= MAX_JOBS:
        return
    if isinstance(node, dict):
        if str(node.get("@type", "")).lower() == "jobposting" or (
                node.get("title") and node.get("datePosted")):
            out.append(node)
        for v in node.values():
            _walk(v, out, depth + 1)
    elif isinstance(node, list):
        for v in node:
            _walk(v, out, depth + 1)


def _jsonld_location(j: dict) -> str:
    loc = j.get("jobLocation")
    locs = loc if isinstance(loc, list) else [loc] if loc else []
    names = []
    for l in locs:
        a = (l or {}).get("address") if isinstance(l, dict) else None
        if isinstance(a, dict):
            c = a.get("addressCountry")
            c = c.get("name") if isinstance(c, dict) else c
            names.append(", ".join(str(x) for x in (a.get("addressLocality"), a.get("addressRegion"), c) if x))
        elif isinstance(a, str):
            names.append(a)
    if j.get("jobLocationType") == "TELECOMMUTE":
        names.append("Remote")
    return " | ".join(n for n in names if n)


def _from_json_blocks(page: str, base: str) -> list:
    jobs, seen = [], set()
    for block in SCRIPT_JSON_RE.findall(page) + NEXT_RE.findall(page):
        try:
            data = json.loads(html.unescape(block.strip()))
        except ValueError:
            continue
        found: list = []
        _walk(data, found)
        for j in found:
            title = j.get("title") or j.get("name")
            if not title or str(title).strip() == "":
                continue
            link = j.get("url") or j.get("sameAs")
            link = urljoin(base, str(link)) if link and str(link).startswith(("/", "http")) else base
            key = (str(title).lower(), link)
            if key in seen:
                continue
            seen.add(key)
            desc = ja.html_to_text(j.get("description", "")) if j.get("description") else ""
            org = j.get("hiringOrganization")
            jobs.append(_job(title, (org.get("name") if isinstance(org, dict) else None) or _company(base),
                             _jsonld_location(j), link, "custom", _date(j.get("datePosted")), desc,
                             "internship" if "intern" in str(j.get("employmentType", "")).lower() else "full-time"))
    return jobs


def _from_links(page: str, base: str) -> list:
    cands = []
    for href, inner in ANCHOR_RE.findall(page):
        title = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", inner)).split())
        if not 6 <= len(title) <= 120 or NOT_A_JOB.match(title) or title.lower().startswith(("http", "www.")):
            continue
        full = urljoin(base, html.unescape(href))
        p = urlparse(full)
        if p.scheme not in ("http", "https") or p.path.rstrip("/") == urlparse(base).path.rstrip("/"):
            continue
        if not (JOBISH_PATH.search(p.path) or JOBISH_QUERY.search(p.query)):
            continue
        segs = [s for s in p.path.split("/") if s]
        group = (p.netloc, "/".join(segs[:-1][:3]) or (segs[0] if segs else ""), bool(p.query))
        cands.append((group, title, full))
    groups: dict = {}
    for g, t, u in cands:
        groups.setdefault(g, {})[u] = t
    if not groups:
        return []
    best = max(groups.values(), key=len)
    if len(best) < 3:                                           # one or two links is navigation, not a job list
        return []
    jobs = [_job(t, _company(base), "", u, "custom") for u, t in list(best.items())[:MAX_JOBS]]
    return jobs if plausible_jobs(jobs, 3, 0.5) else []


def fetch_custom(url: str) -> list:
    final, page = _text(url)
    found = sniff(page, final)
    if found:                                                   # the page runs on a portal with an exact feed: use that
        try:
            exact = ADAPTERS[found[0]](found[1])
            if exact:
                out = ja.JobList(exact)
                out.seen = len(exact)
                return out
        except (ja.PortalError, ja.PortalNotFound):
            pass
    jobs = _from_json_blocks(page, final) or _from_links(page, final)
    out = ja.JobList(jobs)
    out.seen = len(jobs)
    return out



# ----------------------------------------------------------------------------- big employers and more portals
# Amazon, Phenom (Cisco, Dell, Honeywell ... many large companies), Eightfold, Recruitee, BambooHR, Personio,
# Pinpoint and Breezy all publish a job feed that needs no browser.
def _qs(url: str) -> dict:
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items() if v}


def _where(*parts) -> str:
    return ", ".join(dict.fromkeys(str(p).strip() for p in parts if p and str(p).strip()))


def _amazon_date(value):
    from datetime import datetime
    try:
        return datetime.strptime(str(value), "%B %d, %Y").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def fetch_amazon(url: str) -> list:
    q = _qs(url)
    country = q.get("country") or "IND"
    loc = q.get("loc_query") or ("India" if country == "IND" else "")
    jobs, offset = [], 0
    while offset < 2000:
        from urllib.parse import urlencode
        api = "https://www.amazon.jobs/en/search.json?" + urlencode({
            "base_query": q.get("base_query", ""), "loc_query": loc, "country": country, "result_limit": 100, "offset": offset,
            "sort": "recent"})
        data = ja.http_get_json(api)
        batch = data.get("jobs") or []
        for r in batch:
            jobs.append(_job(r.get("title", ""), "amazon", r.get("normalized_location") or r.get("location") or "",
                             "https://www.amazon.jobs" + (r.get("job_path") or ""), "amazon", _amazon_date(r.get("posted_date")),
                             ja.html_to_text("\n".join(str(r.get(k) or "") for k in
                                                       ("description", "basic_qualifications", "preferred_qualifications")))))
        if len(batch) < 100:
            break
        offset += 100
    return jobs


def fetch_phenom(url: str) -> list:
    u = urlparse(url)
    host, jobs, offset = u.netloc, [], 0
    m = re.search(r"/([a-z]{2,6})/([a-z]{2})(?:/|$)", u.path)
    country, lang = (m.group(1), m.group(2)) if m else ("us", "en")
    while offset < MAX_JOBS:
        body = {"lang": f"{lang}_{country}", "deviceType": "desktop", "country": country, "pageName": "search-results",
                "ddoKey": "refineSearch", "sortBy": "", "subsearch": "", "from": offset, "jobs": True, "counts": True,
                "all_fields": ["category", "country", "state", "city", "type"], "size": 50, "clearAll": False,
                "jdsource": "facets", "isSliderEnable": False, "pageId": "page11", "siteType": "external",
                "keywords": "", "global": True, "selected_fields": {}, "sort": {"order": "desc", "field": "postedDate"},
                "locationData": {}}
        data = ja.http_post_json(f"https://{host}/widgets", body)
        block = ((data or {}).get("refineSearch") or {}) if isinstance(data, dict) else {}
        batch = (block.get("data") or {}).get("jobs") or []
        for r in batch:
            link = r.get("applyUrl") or r.get("jobUrl") or f"https://{host}/{country}/{lang}/job/{r.get('jobSeqNo') or r.get('jobId')}"
            jobs.append(_job(r.get("title", ""), _company(url), r.get("location") or _where(r.get("city"), r.get("state"), r.get("country")),
                             link.replace("/apply", "") if "/apply" in link else link, "phenom",
                             _date(r.get("postedDate") or r.get("dateCreated")), r.get("descriptionTeaser") or ""))
        total = int(block.get("totalHits") or 0)
        offset += len(batch)
        if not batch or offset >= total:
            break
    return jobs


def fetch_eightfold(url: str) -> list:
    u = urlparse(url)
    q = _qs(url)
    host = u.netloc
    domain = q.get("domain") or ((host.split(".")[0] + ".com") if host.endswith(".eightfold.ai") else ".".join(host.split(".")[-2:]))
    jobs, start = [], 0
    while start < MAX_JOBS:
        data = ja.http_get_json(f"https://{host}/api/apply/v2/jobs?domain={domain}&start={start}&num=100&sort_by=timestamp")
        batch = data.get("positions") or []
        for r in batch:
            jobs.append(_job(r.get("name", ""), _company(url), _where(*(r.get("locations") or [r.get("location")])),
                             r.get("canonicalPositionUrl") or f"https://{host}/careers/job/{r.get('id')}", "eightfold",
                             _date(r.get("t_create")) if isinstance(r.get("t_create"), str) else None))
        start += len(batch)
        if not batch or start >= int(data.get("count") or 0):
            break
    return jobs


def _sub(url: str) -> str:
    return urlparse(url).netloc.split(".")[0]


def fetch_recruitee(url: str) -> list:
    data = ja.http_get_json(f"https://{_sub(url)}.recruitee.com/api/offers/")
    return [_job(r.get("title", ""), _sub(url), r.get("location") or _where(r.get("city"), r.get("country")),
                 r.get("careers_url") or url, "recruitee", _date(r.get("created_at")), ja.html_to_text(r.get("description") or ""))
            for r in (data.get("offers") or [])]


def fetch_bamboohr(url: str) -> list:
    sub = _sub(url)
    data = ja.http_get_json(f"https://{sub}.bamboohr.com/careers/list")
    out = []
    for r in data.get("result") or []:
        loc = r.get("location") or {}
        out.append(_job(r.get("jobOpeningName", ""), sub, _where(loc.get("city"), loc.get("state")),
                        f"https://{sub}.bamboohr.com/careers/{r.get('id')}", "bamboohr"))
    return out


def fetch_pinpoint(url: str) -> list:
    data = ja.http_get_json(f"https://{_sub(url)}.pinpointhq.com/postings.json")
    return [_job(r.get("title", ""), _sub(url), (r.get("location") or {}).get("name", "") if isinstance(r.get("location"), dict) else "",
                 r.get("url") or url, "pinpoint", _date(r.get("created_at") or r.get("published_at")))
            for r in (data.get("data") or [])]


def fetch_breezy(url: str) -> list:
    data = ja.http_get_json(f"https://{_sub(url)}.breezy.hr/json")
    return [_job(r.get("name", ""), _sub(url), (r.get("location") or {}).get("name", "") if isinstance(r.get("location"), dict) else "",
                 r.get("url") or url, "breezy", _date(r.get("published_date"))) for r in (data if isinstance(data, list) else [])]


def fetch_personio(url: str) -> list:
    import xml.etree.ElementTree as ET
    host = urlparse(url).netloc
    _, xml_text = _text(f"https://{host}/xml")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise ja.PortalError("Personio feed is not readable") from e
    out = []
    for p in root.iter("position"):
        pid = (p.findtext("id") or "").strip()
        out.append(_job(p.findtext("name") or "", host.split(".")[0], p.findtext("office") or "",
                        f"https://{host}/job/{pid}", "personio", _date((p.findtext("createdAt") or "")[:10] + "T00:00:00+00:00")
                        if p.findtext("createdAt") else None))
    return out


VENDOR_HOSTS = [  # (regex on host, reader name)
    (r"(?:^|\.)amazon\.jobs$", "amazon"), (r"\.eightfold\.ai$", "eightfold"), (r"\.recruitee\.com$", "recruitee"),
    (r"\.bamboohr\.com$", "bamboohr"), (r"\.jobs\.personio\.(?:de|com)$", "personio"),
    (r"\.pinpointhq\.com$", "pinpoint"), (r"\.breezy\.hr$", "breezy")]
EMBEDDED_RE = re.compile(r"(?i)https?://[a-z0-9-]+\.(?:recruitee\.com|bamboohr\.com|pinpointhq\.com|breezy\.hr|eightfold\.ai)[^\s\"'<>]*|"
                         r"https?://[a-z0-9-]+\.jobs\.personio\.(?:de|com)[^\s\"'<>]*|https?://jobs\.smartrecruiters\.com/[A-Za-z0-9_-]+|"
                         r"https?://apply\.workable\.com/[A-Za-z0-9_-]+|https?://[a-z0-9.-]+\.oraclecloud\.com/hcmUI/CandidateExperience/[^\s\"'<>]*")


def sniff(page: str, final: str):
    """Which exact reader a normal-looking careers page really runs on. Returns (reader name, link) or None."""
    low = page[:600_000]
    m = EMBEDDED_RE.search(low)
    if m:
        d = detect(m.group(0).rstrip(".,;)"))
        if d["ats"] != "custom":
            return d["ats"], d["slug"]
    if re.search(r"(?i)phenompeople|phapp\.|ph-widget|\"ddoKey\"", low):
        return "phenom", final
    return None


# ----------------------------------------------------------------------------- JavaScript sites: a saved "feed"
# Sites that build their job list with JavaScript load it from a JSON address (an API). probe_custom.py --browser opens
# the page once in a real browser, finds that address, checks it can be called WITHOUT a browser, and saves it as
#     https://company.example/careers#feed={"method":"GET","url":"https://api...","body":null}
# (the part after # is never sent to the site). Searching then just calls that address: fast, no browser needed.
TITLE_KEYS = ("title", "jobTitle", "job_title", "jobName", "postingTitle", "positionTitle", "designation", "position", "name", "text")
LINK_KEYS = ("absolute_url", "applyUrl", "apply_url", "jobUrl", "job_url", "hostedUrl", "canonical_url", "externalPath",
             "detailUrl", "url", "link", "href", "applyLink")
WHERE_KEYS = ("location", "locations", "jobLocation", "primary_location", "primaryLocation", "city", "office", "offices",
              "country", "locationName", "location_name", "workLocation")
DATE_KEYS = ("datePosted", "postedDate", "posted_date", "postedOn", "posted_on", "publishedAt", "published_at", "published",
             "created_at", "createdAt", "createdDate", "updated_at", "updatedAt", "postingDate", "openDate")
ID_KEYS = ("id", "jobId", "job_id", "requisitionId", "reqId", "shortcode", "slug")


def _flat(value, depth: int = 0) -> str:
    """Readable text out of a value that may be a string, a list or a nested object (a location, an address ...)."""
    if depth > 3 or value is None:
        return ""
    if isinstance(value, (str, int, float)):
        return str(value)
    if isinstance(value, list):
        return " | ".join(x for x in (_flat(v, depth + 1) for v in value[:6]) if x)
    if isinstance(value, dict):
        for k in ("name", "label", "text", "displayName", "city", "title"):
            if value.get(k):
                parts = [_flat(value.get(x), depth + 1) for x in ("city", "name", "label", "text", "region", "state", "country") if value.get(x)]
                return ", ".join(dict.fromkeys(p for p in parts if p))
        return ", ".join(x for x in (_flat(v, depth + 1) for v in list(value.values())[:5]) if x)
    return ""


def _pick(d: dict, keys) -> object:
    for k in keys:
        if d.get(k) not in (None, "", [], {}):
            return d[k]
    return None


def jobs_from_json(data, base: str) -> list:
    """Find the list of job-like objects anywhere inside any JSON and turn it into Jobs (the longest believable list wins)."""
    best: list = []

    def visit(node, depth=0):
        nonlocal best
        if depth > 7:
            return
        if isinstance(node, list):
            dicts = [x for x in node if isinstance(x, dict)]
            if len(dicts) >= 2 and len(dicts) >= 0.8 * len(node):
                titled = [x for x in dicts if isinstance(_pick(x, TITLE_KEYS), str) and 6 <= len(_pick(x, TITLE_KEYS)) <= 160]
                signals = [x for x in titled if _pick(x, LINK_KEYS) or _pick(x, ID_KEYS) or _pick(x, WHERE_KEYS) or _pick(x, DATE_KEYS)]
                if len(signals) >= 2 and len(signals) >= 0.7 * len(dicts) and len(signals) > len(best):
                    best = signals
            for v in node[:2000]:
                visit(v, depth + 1)
        elif isinstance(node, dict):
            for v in node.values():
                visit(v, depth + 1)

    visit(data)
    jobs = []
    for x in best[:MAX_JOBS]:
        link = _pick(x, LINK_KEYS)
        link = urljoin(base, link) if isinstance(link, str) and link.startswith(("/", "http")) else base
        posted = _pick(x, DATE_KEYS)
        jobs.append(_job(_pick(x, TITLE_KEYS), _company(base), _flat(_pick(x, WHERE_KEYS)), link, "feed",
                         _date(posted) if isinstance(posted, str) else None,
                         ja.html_to_text(str(x.get("description") or "")) if isinstance(x.get("description"), str) else ""))
    return jobs if plausible_jobs(jobs, 2, 0.4) else []


def make_feed_url(page_url: str, method: str, api_url: str, body) -> str:
    from urllib.parse import quote
    spec = json.dumps({"method": method, "url": api_url, "body": body}, separators=(",", ":"))
    return page_url.split("#")[0] + "#feed=" + quote(spec, safe="")


def fetch_feed(url: str) -> list:
    from urllib.parse import unquote
    page, _, frag = url.partition("#feed=")
    try:
        spec = json.loads(unquote(frag))
        api = spec["url"]
    except (ValueError, KeyError, TypeError) as e:
        raise ja.PortalError("saved feed address is damaged") from e
    if REQUIRE_HTTPS and not api.startswith("https://"):
        raise ja.PortalError("feed must be https")
    data = ja.http_post_json(api, spec["body"] if spec.get("body") is not None else {}) \
        if str(spec.get("method")).upper() == "POST" else ja.http_get_json(api)
    jobs = ja.JobList(jobs_from_json(data, page))
    jobs.seen = len(jobs)
    return jobs


# ----------------------------------------------------------------------------- real browser (only used by probe_custom.py)
def render(url: str, wait: float = 4.0) -> tuple[str, str, list]:
    """Open the page in a headless browser. Returns (final url, html, [(method, url, post_body, json)...] of JSON calls)."""
    from playwright.sync_api import sync_playwright
    calls: list = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            ctx = browser.new_context(user_agent=ja.USER_AGENT, ignore_https_errors=True)
            page = ctx.new_page()
            page.route("**/*", lambda r: r.abort() if r.request.resource_type in ("image", "media", "font") else r.continue_())

            def on_response(resp):
                try:
                    if len(calls) < 40 and "json" in (resp.headers.get("content-type") or "").lower():
                        req = resp.request
                        body = req.post_data
                        calls.append((req.method, req.url, body, resp.json()))
                except Exception:
                    pass
            page.on("response", on_response)
            try:
                page.goto(url, timeout=25000, wait_until="domcontentloaded")
                page.wait_for_timeout(int(wait * 1000))
                page.mouse.wheel(0, 4000)
                page.wait_for_timeout(1500)
            except Exception:
                pass                                           # a slow page: use whatever has loaded so far
            html_text = page.content()
            return page.url, html_text, calls
        finally:
            browser.close()


def find_feed(page_url: str, calls: list):
    """Pick the recorded JSON call that holds the job list and can be repeated without a browser.
    Returns (feed url, job count) or None."""
    ranked = []
    for method, api, body, data in calls:
        jobs = jobs_from_json(data, page_url)
        if len(jobs) >= 2 and (api.startswith("https://") or not REQUIRE_HTTPS) and method in ("GET", "POST"):
            ranked.append((len(jobs), method, api, body))
    for n, method, api, body in sorted(ranked, key=lambda r: -r[0]):
        try:
            payload = json.loads(body) if (method == "POST" and body) else ({} if method == "POST" else None)
        except ValueError:
            continue                                           # a form body, not JSON: cannot be repeated simply
        feed = make_feed_url(page_url, method, api, payload)
        try:
            again = fetch_feed(feed)                           # the real test: works with plain requests, no browser
        except (ja.PortalError, ja.PortalNotFound):
            continue
        if len(again) >= 2:
            return feed, len(again)
    return None


# ----------------------------------------------------------------------------- wiring
ADAPTERS = {"oracle": fetch_oracle, "smartrecruiters": fetch_smartrecruiters, "workable": fetch_workable,
            "custom": fetch_custom, "feed": fetch_feed, "amazon": fetch_amazon, "phenom": fetch_phenom,
            "eightfold": fetch_eightfold, "recruitee": fetch_recruitee, "bamboohr": fetch_bamboohr,
            "pinpoint": fetch_pinpoint, "breezy": fetch_breezy, "personio": fetch_personio}


def detect(url: str) -> dict:
    """Which reader to use for a careers link that job_agent.detect_from_url did not recognise. Always returns one."""
    u = urlparse(url.strip())
    host = u.netloc.lower()
    if u.fragment.startswith("feed="):
        return {"ats": "feed", "slug": url.strip()}
    if host.endswith(".oraclecloud.com") and "/hcmUI/" in u.path:
        return {"ats": "oracle", "slug": url.strip()}
    if host in ("jobs.smartrecruiters.com", "careers.smartrecruiters.com") and u.path.strip("/"):
        return {"ats": "smartrecruiters", "slug": url.strip()}
    if host == "apply.workable.com" and u.path.strip("/"):
        return {"ats": "workable", "slug": url.strip()}
    for pattern, name in VENDOR_HOSTS:
        if re.search(pattern, host):
            return {"ats": name, "slug": url.strip()}
    return {"ats": "custom", "slug": url.strip()}


def is_special(url: str) -> bool:
    """True for oracle/smartrecruiters/workable links (exact feeds); False for a generic page."""
    return detect(url)["ats"] != "custom"
