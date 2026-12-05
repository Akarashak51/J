"""
job_agent.py  -  STEP 1
Fresher-focused job finder for company career portals.

Supports : Greenhouse, Lever, Workday  (public JSON APIs, standard library only)
Rules    : 1. Title must match (exact or related role family)
           2. Experience must fit a fresher / 0-2 years (unclear = kept, tagged)
           3. Posted within the last N days (default 3); unknown date = kept, tagged

Usage:
  python job_agent.py --company stripe --role "Software Engineer"
  python job_agent.py --url "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite" --role "Software Engineer"
  python job_agent.py --company stripe --company figma --role "Software Engineer" --days 3
  python job_agent.py --company stripe --role "Embedded Engineer" --json
"""

import argparse
import gzip
import html
import json
import os
import pickle
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib
from urllib.parse import urlparse
from dataclasses import dataclass, asdict, field, replace
from functools import lru_cache
from typing import NamedTuple

import geo
from datetime import datetime, timedelta, timezone

__version__ = "0.6.0"

USER_AGENT = "Mozilla/5.0 (JobAgent/0.1; personal fresher job search)"
TIMEOUT = 15
REQUEST_DELAY = 0.3   # seconds between Workday requests (be polite)

# --------------------------------------------------------------------------
# 1. Unified job schema
# --------------------------------------------------------------------------

@dataclass
class Job:
    title: str
    company: str
    location: str
    url: str
    source: str                 # "greenhouse" | "lever" | "workday" | "ashby"
    posted: datetime | None     # timezone-aware UTC, or None if unknown
    date_kind: str              # "published" | "updated" | "relative" | "unknown"
    description: str            # plain text
    job_type: str = "full-time"  # "full-time" | "internship"
    match: str = ""             # "exact" | "related"
    experience: str = ""        # "fit" | "unspecified"
    note: str = ""              # why something could not be read (shown in report)
    min_years: int | None = None  # years of experience the posting asks for, if it says
    apply_url: str = ""         # direct link to the application (falls back to url)
    batch: str = ""             # graduation-year check: "yes" | "internship" | "unverified" | "unspecified"
    batch_note: str = ""        # the sentence from the posting that decided it
    countries: list = field(default_factory=list)   # countries found in the location text, e.g. ["India"]
    geo: str = ""               # "yes" | "remote" | "unknown" (against the countries the user chose)


# --------------------------------------------------------------------------
# 2. Title matching (role families)
# --------------------------------------------------------------------------

ROLE_FAMILIES = {
    "software": [
        "software engineer", "software developer", "sde", "sde 1", "sde i", "software development engineer",
        "full stack developer", "full stack engineer", "fullstack developer",
        "backend developer", "backend engineer", "frontend developer",
        "frontend engineer", "application developer", "associate software engineer",
        "member of technical staff", "programmer analyst", "web developer",
        "java developer", "python developer", "mobile developer", "android developer", "ios developer",
    ],
    "embedded": [
        "embedded engineer", "firmware engineer", "iot engineer", "embedded developer",
    ],
    "chip_design": [
        "vlsi engineer", "rtl design engineer", "design verification engineer", "verification engineer",
        "physical design engineer", "analog design engineer", "digital design engineer", "asic engineer",
        "fpga engineer", "dft engineer", "layout engineer",
    ],
    "hardware": [
        "hardware engineer", "electronics engineer", "pcb design engineer", "board design engineer",
        "validation engineer", "power electronics engineer", "semiconductor engineer",
    ],
    "comms": [
        "rf engineer", "wireless engineer", "network engineer", "telecom engineer",
        "signal processing engineer", "communications engineer",
    ],
    "qa": [
        "qa engineer", "test engineer", "quality engineer", "automation engineer", "sdet",
        "quality assurance engineer",
    ],
    "devops": [
        "devops engineer", "site reliability engineer", "sre", "cloud engineer", "platform engineer",
        "infrastructure engineer",
    ],
    "data": [
        "data analyst", "data scientist", "data engineer", "machine learning engineer",
        "ml engineer", "ai engineer", "business analyst",
    ],
    "trainee": [
        "graduate engineer trainee", "graduate trainee", "management trainee", "trainee engineer",
        "associate engineer", "graduate engineer",
    ],
}

SENIORITY_WORDS = [
    "senior", "sr", "lead", "principal", "staff", "manager", "director",
    "head", "vp", "architect", "distinguished",
]


def _norm(text: str) -> str:
    text = text.lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9+ ]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


_norm_short = lru_cache(maxsize=100_000)(_norm)


def norm(text: str) -> str:
    """Lower-case words only. Short texts (titles, role names) are remembered; long ones (job descriptions) are not,
    otherwise the memory would fill up with thousands of descriptions."""
    return _norm_short(text) if len(text) <= 200 else _norm(text)


@lru_cache(maxsize=4096)
def _phrase_re(phrase: str) -> re.Pattern:
    return re.compile(rf"\b{re.escape(phrase)}\b")


def has_phrase(text: str, phrase: str) -> bool:
    return _phrase_re(phrase).search(text) is not None


def is_intern(text: str) -> bool:
    """Whole-word check, so 'Internal' or 'International' do not count."""
    return re.search(r"\b(intern|interns|internship|internships)\b", text.lower()) is not None


def has_seniority(title_n: str) -> bool:
    return any(has_phrase(title_n, w) for w in SENIORITY_WORDS)


def families_for_query(query_n: str) -> list[str]:
    return list(_families_for_query(query_n))


@lru_cache(maxsize=4096)
def _families_for_query(query_n: str) -> tuple[str, ...]:
    """Families whose aliases overlap with the user's query.
    A one-word query ('Analyst', 'Intern', 'Trainee') is too broad to expand: it matches titles containing that word only."""
    if len(query_n.split()) < 2:
        return ()
    found = []
    for fam, aliases in ROLE_FAMILIES.items():
        if any(has_phrase(query_n, a) or has_phrase(a, query_n) for a in aliases):
            found.append(fam)
    return tuple(found)


@lru_cache(maxsize=300_000)         # the same titles come back for every role and every search
def match_title(title: str, query: str) -> str:
    """Return 'exact', 'related' or '' (no match)."""
    t, q = norm(title), norm(query)
    if not t or not q:
        return ""
    if has_seniority(t) and not has_seniority(q):
        return ""
    if has_phrase(t, q):
        return "exact"                                   # e.g. 'Software Engineer II' for 'Software Engineer'
    if all(has_phrase(t, tok) for tok in q.split()):
        return "related"                                 # words present but not as the role: 'Field Applications Engineer, Embedded Systems'
    for fam in families_for_query(q):
        if any(has_phrase(t, a) for a in ROLE_FAMILIES[fam]):
            return "related"
    return ""


# --------------------------------------------------------------------------
# 3. Experience classifier
# --------------------------------------------------------------------------

FRESHER_KEYWORDS = [
    "fresher", "freshers", "entry level", "new grad", "new graduate",
    "graduate", "trainee", "intern", "internship", "campus", "early career",
    "0 2 years", "0 1 years", "0 to 2 years",
]

NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
_NUM = r"(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
# "3+ years", "2-4 yrs", "five (5) years", "two to three years", "18 months"
YEARS_RE = re.compile(
    rf"\b{_NUM}\s*(?:\(\d{{1,2}}\)\s*)?(?:\+|plus)?\s*(?:(?:-|\u2013|to)\s*{_NUM}\s*\+?\s*)?(years?|yrs?|months?)\b",
    re.IGNORECASE)
UP_TO_RE = re.compile(r"(?:up\s*to|upto|maximum(?:\s+of)?|max\.?|less\s+than|under|below|within)\s*$", re.IGNORECASE)


def _figure_years(m: re.Match, before: str, after: str) -> int | None:
    word = m.group(1).lower()
    value = NUMBER_WORDS.get(word, int(word) if word.isdigit() else None)
    if value is None:
        return None
    if m.group(3).lower().startswith("month"):
        if "experience" not in after[:50].lower():
            return None                       # '6 months internship', 'notice period of 3 months' are not requirements
        value //= 12                          # 6 months = 0 years, 18 months = 1 year
    if UP_TO_RE.search(before):
        return 0                              # "up to 2 years of experience" means 0-2
    return value


# Phrases right before a number that mean "company history / timeline", not a requirement.
NOT_A_REQUIREMENT_BEFORE = re.compile(
    r"(more than|over|for|past|last|within|every|after|next|in the)\s*$", re.IGNORECASE)
NOT_A_REQUIREMENT_AFTER = re.compile(
    r"\s*(vesting|plan|degree|program|contract|term|bond|ago|old|anniversary|warranty|lease)\b",
    re.IGNORECASE)
# Headings that introduce hard requirements, and ones that introduce optional extras.
REQUIRED_MARKER_RE = re.compile(
    r"minimum (?:qualifications|requirements?)|basic qualifications|required qualifications|"
    r"requirements?|what we need to see|what you.?ll need|what you need|must have|who you are",
    re.IGNORECASE)
PREFERRED_MARKER_RE = re.compile(
    r"preferred|nice to have|good to have|bonus|ways to stand out|a plus|desirable", re.IGNORECASE)


def _context(text: str, pos: int) -> str:
    """'required', 'preferred' or 'none': which kind of heading came last before this position."""
    last_req = last_pref = -1
    for m in REQUIRED_MARKER_RE.finditer(text, 0, pos):
        last_req = m.end()
    for m in PREFERRED_MARKER_RE.finditer(text, 0, pos):
        last_pref = m.end()
    if last_req < 0 and last_pref < 0:
        return "none"
    return "required" if last_req > last_pref else "preferred"


def min_years_required(text: str) -> int | None:
    """Years of experience the posting asks for, or None.
    Figures under a 'preferred / bonus' heading are ignored. If there are figures under a 'requirements'
    heading, the largest counts (a fresher must meet all of them). Otherwise the smallest loose figure counts."""
    required, neutral = [], []
    for m in YEARS_RE.finditer(text):
        before = text[max(0, m.start() - 20):m.start()]
        after = text[m.end():m.end() + 60]
        figure = _figure_years(m, before, after)
        if figure is None:
            continue
        if NOT_A_REQUIREMENT_BEFORE.search(before) and "experience" not in after.lower():
            continue                      # e.g. "for more than 25 years"
        if NOT_A_REQUIREMENT_AFTER.match(text, m.end()):
            continue                      # e.g. "4 year vesting plan", "4 year degree"
        context = _context(text, m.start())
        if context == "preferred":
            continue
        (required if context == "required" else neutral).append(figure)
    if required:
        return max(required)
    return min(neutral) if neutral else None


PHD_IN_TITLE_RE = re.compile(r"\bph\.?\s?d\b", re.IGNORECASE)
PHD_REQUIRED_RE = re.compile(
    r"(?:ph\.?\s?d\.?\s+(?:student|candidate)s?|pursuing\s+an?\s+ph\.?\s?d|enrolled\s+in\s+an?\s+ph\.?\s?d)",
    re.IGNORECASE)


def requires_phd(title: str, description: str) -> bool:
    """A PhD-student internship is not open to a new graduate. 'PhD preferred' does not count."""
    return bool(PHD_IN_TITLE_RE.search(title) or PHD_REQUIRED_RE.search(description))


def classify_experience(title: str, description: str, max_exp: int) -> str:
    """Return 'fit', 'unspecified' or 'reject'."""
    title_n, desc_n = norm(title), norm(description)
    if has_seniority(title_n):
        return "reject"
    if requires_phd(title, description):
        return "reject"
    years = min_years_required(f"{title}. {description}")
    if years is not None and years > max_exp:
        # Explicit demand beyond the limit wins, unless the title itself says fresher.
        if not any(has_phrase(title_n, k) for k in FRESHER_KEYWORDS):
            return "reject"
    if any(has_phrase(title_n, k) for k in FRESHER_KEYWORDS):
        return "fit"
    if years is not None and years <= max_exp:
        return "fit"
    if any(has_phrase(desc_n, k) for k in ("fresher", "freshers", "entry level", "new grad", "new graduate", "early career", "recent graduate",
                                                 "recent graduates", "no experience required", "no experience needed",
                                                 "no prior experience", "no previous experience", "zero years", "0 years")):
        return "fit"
    return "unspecified"


# --------------------------------------------------------------------------
# 3b. Graduation year: "is a 2027 graduate allowed to apply?"
# --------------------------------------------------------------------------

class BatchResult(NamedTuple):
    status: str      # "yes" | "no" | "internship" | "unverified" | "unspecified"
    note: str        # the part of the posting that decided it


GRAD_CONTEXT_RE = re.compile(
    r"graduat|batch|pass[- ]?outs?|class of|cohort|new grad|campus|final[- ]year|alumni|"
    r"degree completion|expected to complete", re.IGNORECASE)
YEAR_SHORT_RANGE_RE = re.compile(r"\b(20[2-3]\d)\s*[-\u2013/]\s*([2-3]\d)\b")           # "2026-27" -> "2026-2027"
YEAR_CHAIN_RE = re.compile(
    r"\b20[2-3]\d\b(?:\s*(?:,|/|&|\u2013|\u2014|-|\bto\b|\band\b|\bor\b)\s*\b20[2-3]\d\b)*", re.IGNORECASE)
OPEN_ENDED_RE = re.compile(r"\s*(?:(?:or|and)\s+(?:later|after|beyond)|onwards?|\+)", re.IGNORECASE)
FINAL_YEAR_RE = re.compile(r"(?<!pre-)(?<!pre )(?<!pre)final[- ]year", re.IGNORECASE)
PRE_FINAL_RE = re.compile(r"pre[- ]?final|penultimate|\b(?:3rd|third|2nd|second)[- ]year\b", re.IGNORECASE)


def _expand_years(chain: str) -> set[int]:
    """'2025, 2026 and 2027' -> {2025, 2026, 2027};  '2025-2027' or '2025 to 2027' -> {2025, 2026, 2027}."""
    years: set[int] = set()
    previous: int | None = None
    ranged = False
    for token in re.findall(r"20[2-3]\d|\bto\b|[-\u2013\u2014]", chain, re.IGNORECASE):
        if token.isdigit():
            year = int(token)
            if ranged and previous is not None and 0 <= year - previous <= 12:
                years.update(range(previous, year + 1))
            else:
                years.add(year)
            previous, ranged = year, False
        else:
            ranged = True
    return years


def _snippet(text: str, start: int, end: int, margin: int = 80) -> str:
    left, right = max(0, start - margin), min(len(text), end + margin)
    piece = " ".join(text[left:right].split())
    return ("..." if left > 0 else "") + piece + ("..." if right < len(text) else "")


def batch_eligibility(title: str, description: str, grad_year: int, is_internship: bool = False) -> BatchResult:
    """Can someone graduating in `grad_year` apply?
    yes         the posting names that graduation year (also ranges like 2025-2027, '2027 or later', final-year students)
    no          the posting names only OTHER graduation years (or pre-final-year students only)
    internship  an internship that names no graduation year (internships are open to students)
    unverified  the description could not be read, so nothing can be said
    unspecified a full-time job that names no graduation year"""
    text = YEAR_SHORT_RANGE_RE.sub(lambda m: f"{m.group(1)}-20{m.group(2)}", f"{title}. {description}".strip())
    groups: list[tuple[set[int], int, int]] = []
    for m in YEAR_CHAIN_RE.finditer(text):
        window = text[max(0, m.start() - 80):m.end() + 80]
        if not GRAD_CONTEXT_RE.search(window):
            continue                                      # a year that is not about graduation (founded 2015, (c) 2026 ...)
        years = _expand_years(m.group(0))
        if years and OPEN_ENDED_RE.match(text, m.end()):
            years |= set(range(max(years), 2036))         # "2027 or later"
        groups.append((years, m.start(), m.end()))
    for years, start, end in groups:
        if grad_year in years:
            return BatchResult("yes", _snippet(text, start, end))
    recent = [g for g in groups if max(g[0]) >= 2024]      # "our graduate programme since 2019" is history, not a restriction
    if recent:
        _, start, end = recent[0]
        return BatchResult("no", _snippet(text, start, end))
    final_year = FINAL_YEAR_RE.search(text)
    if final_year:
        return BatchResult("yes", _snippet(text, final_year.start(), final_year.end()))
    pre_final = PRE_FINAL_RE.search(text)
    if pre_final:
        return BatchResult("no", _snippet(text, pre_final.start(), pre_final.end()))
    if is_internship:
        return BatchResult("internship", "")
    if not description.strip():
        return BatchResult("unverified", "")
    return BatchResult("unspecified", "")


# --------------------------------------------------------------------------
# 4. Portal adapters
# --------------------------------------------------------------------------

class JobList(list[Job]):
    """list of Job that also remembers how many postings the portal returned in total."""
    seen: int = 0


class PortalNotFound(Exception):
    """Slug does not exist on this ATS (HTTP 404)."""


class PortalError(Exception):
    """Network failure, timeout, blocked, bad response."""


def _open_json(req: urllib.request.Request, url: str):
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            body = resp.read()
            if resp.headers.get("Content-Encoding", "").lower() == "gzip":
                body = gzip.decompress(body)                    # boards are large JSON: compressed they download ~8x faster
            return json.loads(body.decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise PortalNotFound(url) from e
        raise PortalError(f"HTTP {e.code} from {url}") from e
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as e:
        raise PortalError(f"{type(e).__name__}: {e}") from e


def http_get_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                                          "Accept-Encoding": "gzip"})
    return _open_json(req, url)


def http_post_json(url: str, payload: dict):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"User-Agent": USER_AGENT, "Accept": "application/json",
                 "Accept-Encoding": "gzip", "Content-Type": "application/json"})
    return _open_json(req, url)


def html_to_text(raw: str) -> str:
    """HTML -> readable text that keeps paragraphs, headings and bullet points (for showing a job description)."""
    text = html.unescape(raw or "")                                   # Greenhouse sends the HTML escaped
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    text = re.sub(r"(?i)<\s*br\s*/?\s*>", "\n", text)
    text = re.sub(r"(?i)</\s*(?:p|div|h[1-6]|ul|ol|tr|table|section|article)\s*>", "\n\n", text)
    text = re.sub(r"(?i)<\s*li\b[^>]*>", "\n\u2022 ", text)
    text = re.sub(r"(?i)</\s*li\s*>", "", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text).replace("\xa0", " ")
    lines, blank = [], 0
    for line in (re.sub(r"[ \t]+", " ", ln).strip() for ln in text.split("\n")):
        if line:
            lines.append(line)
            blank = 0
        else:
            blank += 1
            if blank == 1 and lines:
                lines.append("")                                       # at most one blank line in a row
    return "\n".join(lines).strip()


def lever_full_text(j: dict) -> str:
    """Lever keeps 'What you'll do' / 'Requirements' in separate lists; include them, they are the part you tailor to."""
    parts = [j.get("descriptionPlain") or html_to_text(j.get("description", ""))]
    for section in j.get("lists") or []:
        heading = (section.get("text") or "").strip()
        body = html_to_text(section.get("content", ""))
        if heading or body:
            parts.append((heading + "\n" if heading else "") + body)
    parts.append(j.get("additionalPlain") or html_to_text(j.get("additional", "")))
    return "\n\n".join(x.strip() for x in parts if x and x.strip())


def strip_html(raw: str) -> str:
    text = html.unescape(raw or "")
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def greenhouse_apply_url(url: str) -> str:
    """On Greenhouse-hosted pages '#app' jumps to the application form; company-hosted pages keep their own link."""
    host = urlparse(url).netloc.lower()
    return url.split("#")[0] + "#app" if host.endswith("greenhouse.io") else url


def fetch_greenhouse(slug: str) -> list[Job]:
    data = http_get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
    jobs = []
    for j in data.get("jobs", []):
        published = parse_iso(j.get("first_published"))
        updated = parse_iso(j.get("updated_at"))
        posted = published or updated
        kind = "published" if published else ("updated" if updated else "unknown")
        jobs.append(Job(
            title=j.get("title", ""),
            company=slug,
            location=(j.get("location") or {}).get("name", ""),
            url=j.get("absolute_url", ""),
            source="greenhouse",
            posted=posted,
            date_kind=kind,
            description=html_to_text(j.get("content", "")),
            apply_url=greenhouse_apply_url(j.get("absolute_url", "")),
        ))
    return jobs


def fetch_lever(slug: str) -> list[Job]:
    data = None
    for host in ("api.lever.co", "api.eu.lever.co"):
        try:
            data = http_get_json(f"https://{host}/v0/postings/{slug}?mode=json")
            break
        except PortalNotFound:
            continue
    if data is None:
        raise PortalNotFound(slug)
    jobs = []
    for j in data:
        created = j.get("createdAt")
        posted = datetime.fromtimestamp(created / 1000, tz=timezone.utc) if created else None
        cats = j.get("categories") or {}
        job = Job(
            title=j.get("text", ""),
            company=slug,
            location=cats.get("location", "") or "",
            url=j.get("hostedUrl", ""),
            source="lever",
            posted=posted,
            date_kind="published" if posted else "unknown",
            description=lever_full_text(j),
            apply_url=j.get("applyUrl") or j.get("hostedUrl", ""),
        )
        if is_intern(cats.get("commitment", "") or ""):
            job.job_type = "internship"
        jobs.append(job)
    return jobs


def fetch_ashby(slug: str) -> list[Job]:
    data = http_get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    jobs = []
    for j in (data.get("jobs") or []) if isinstance(data, dict) else []:
        if j.get("isListed") is False:
            continue                                   # unlisted = not public on the board
        posted = parse_iso(j.get("publishedAt"))
        job = Job(
            title=j.get("title", ""),
            company=slug,
            location=j.get("location") or "",
            url=j.get("jobUrl") or j.get("applyUrl") or "",
            source="ashby",
            posted=posted,
            date_kind="published" if posted else "unknown",
            description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", "")),
            apply_url=j.get("applyUrl") or j.get("jobUrl") or "",
        )
        if str(j.get("employmentType", "")).lower() == "intern":
            job.job_type = "internship"
        jobs.append(job)
    return jobs


# ---- Workday ----------------------------------------------------------

WORKDAY_LOCALE_RE = re.compile(r"^[a-z]{2}(-[A-Za-z]{2})?$")


def detect_from_url(url: str) -> dict | None:
    """Work out the portal type from a careers page link."""
    u = urlparse(url.strip())
    host = u.netloc.lower()
    parts = [x for x in u.path.split("/") if x]
    if host.endswith(".myworkdayjobs.com"):
        site_parts = [x for x in parts if not WORKDAY_LOCALE_RE.match(x)]
        if not site_parts:
            return None
        return {"ats": "workday", "host": host, "tenant": host.split(".")[0], "site": site_parts[0]}
    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io", "boards.eu.greenhouse.io") and parts:
        return {"ats": "greenhouse", "slug": parts[0]}
    if host in ("jobs.lever.co", "jobs.eu.lever.co") and parts:
        return {"ats": "lever", "slug": parts[0]}
    if host == "jobs.ashbyhq.com" and parts:
        return {"ats": "ashby", "slug": parts[0]}
    return None


def parse_workday_posted(text: str | None) -> int | None:
    """'Posted Today' -> 0, 'Posted 3 Days Ago' -> 3, '30+ Days Ago' -> 30."""
    t = (text or "").lower()
    if "today" in t:
        return 0
    if "yesterday" in t:
        return 1
    m = re.search(r"(\d+)\+?\s*days?", t)
    return int(m.group(1)) if m else None


def search_terms(role: str) -> list[str]:
    """Role itself plus a few related titles (Workday search is keyword based)."""
    terms = [role]
    for fam in families_for_query(norm(role)):
        for alias in ROLE_FAMILIES[fam]:
            if alias != norm(role) and alias not in terms and len(terms) < 4:
                terms.append(alias)
    return terms


def workday_detail_url(job_url: str) -> str:
    """https://HOST/SITE/job/LOCATION/TITLE_ID  ->  the JSON address of that one posting."""
    u = urlparse(job_url)
    parts = [x for x in u.path.split("/") if x]
    if parts and WORKDAY_LOCALE_RE.match(parts[0]):
        parts = parts[1:]
    if len(parts) < 2 or not u.netloc.endswith(".myworkdayjobs.com"):
        raise PortalError(f"not a Workday job link: {job_url}")
    return f"https://{u.netloc}/wday/cxs/{u.netloc.split('.')[0]}/{parts[0]}/" + "/".join(parts[1:])


def fetch_workday_description(job_url: str) -> str:
    info = http_get_json(workday_detail_url(job_url)).get("jobPostingInfo") or {}
    return html_to_text(info.get("jobDescription", ""))


def fetch_workday(host: str, tenant: str, site: str, role: str, days: int,
                  max_pages: int = 3, detail_cap: int = 40, countries: list[str] | None = None,
                  include_remote: bool = True, include_unknown: bool = True) -> "JobList":
    base = f"https://{host}/wday/cxs/{tenant}/{site}"
    now = datetime.now(timezone.utc)
    seen, cands = set(), []                       # cands: (job, externalPath)
    for q in search_terms(role):
        for page in range(max_pages):
            data = http_post_json(f"{base}/jobs", {
                "appliedFacets": {}, "limit": 20, "offset": page * 20, "searchText": q})
            postings = data.get("jobPostings", [])
            for item in postings:
                path = item.get("externalPath", "")
                if not path or path in seen:
                    continue
                seen.add(path)
                age = parse_workday_posted(item.get("postedOn"))
                posted = now - timedelta(days=age) if age is not None else None
                cands.append((Job(
                    title=item.get("title", ""), company=tenant,
                    location=item.get("locationsText", ""),
                    url=f"https://{host}/{site}{path}", source="workday",
                    posted=posted, date_kind="relative" if posted else "unknown",
                    description="", apply_url=f"https://{host}/{site}{path}/apply"), path))
            if len(postings) < 20:
                break
            time.sleep(REQUEST_DELAY)
    # Only fetch full descriptions for jobs that already pass title + date.
    shortlist = [(j, path) for j, path in cands
                 if match_title(j.title, role)
                 and (j.posted is None or (now - j.posted).days <= days)
                 and geo.location_allowed(j.location, countries, include_remote, include_unknown)]   # no detail download for other countries
    for job, path in shortlist[detail_cap:]:
        job.note = "description skipped (too many candidates)"
    for job, path in shortlist[:detail_cap]:
        time.sleep(REQUEST_DELAY)
        try:
            data = http_get_json(f"{base}{path}")
            info = data.get("jobPostingInfo", {}) or {}
            job.description = html_to_text(info.get("jobDescription", ""))
            if not job.description:
                job.note = (f"detail response had no jobDescription "
                            f"(top keys: {sorted(data)}, info keys: {sorted(info)})")
        except PortalNotFound:
            job.note = f"detail fetch failed: 404 for {base}{path}"
        except PortalError as e:
            job.note = f"detail fetch failed: {e}"
    job_list = JobList(j for j, _ in shortlist)
    job_list.seen = len(seen)
    return job_list


ADAPTERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby}

BOARD_TTL = 900            # seconds a downloaded board is reused (shared by every user and every role)
ERROR_TTL = 60             # a failed download is retried after this long
BOARD_CACHE_BYTES = int(os.environ.get("BOARD_CACHE_MB", "64")) * 1024 * 1024   # memory budget of the shared cache
# (portal, slug) -> (time.monotonic() when stored, zlib-compressed pickle of the jobs | (error class, message), size)
_BOARD_CACHE: dict = {}
_BOARD_LOCKS: dict = {}
_BOARD_GUARD = threading.Lock()
_SCOPE = threading.local()


def clear_board_cache() -> None:
    """Forget downloaded boards, so the next search downloads everything again."""
    with _BOARD_GUARD:
        _BOARD_CACHE.clear()
        _BOARD_LOCKS.clear()


def _cache_fresh(entry: tuple) -> bool:
    stored, value, _size = entry
    ttl = ERROR_TTL if isinstance(value, tuple) else BOARD_TTL
    return time.monotonic() - stored < ttl


def _trim_cache() -> None:
    """Keep the cache inside its memory budget: drop expired boards first, then the oldest ones.
    (A big company board is several MB of text. Without a budget a long search on a small host runs out of memory
    and the host restarts the server, which the browser sees as '502'.)"""
    with _BOARD_GUARD:
        for key in [k for k, e in _BOARD_CACHE.items() if not _cache_fresh(e)]:
            del _BOARD_CACHE[key]
        total = sum(e[2] for e in _BOARD_CACHE.values())
        for key in sorted(_BOARD_CACHE, key=lambda k: _BOARD_CACHE[k][0]):
            if total <= BOARD_CACHE_BYTES:
                break
            total -= _BOARD_CACHE.pop(key)[2]


class board_scope:
    """Inside `with board_scope():` a thread unpacks each board only once (for all roles of one company), then the
    memory is released when the block ends. Outside it, every call gets its own fresh copy of the jobs, so two people
    searching at the same time can never change each other's job objects."""

    def __enter__(self):
        _SCOPE.memo = {}
        return self

    def __exit__(self, *exc):
        _SCOPE.memo = None


def _extra_adapters() -> dict:
    """Readers for Oracle / SmartRecruiters / Workable / any other careers page (custom_portal.py)."""
    import custom_portal
    return custom_portal.ADAPTERS


def fetch_board_cached(name: str, slug: str) -> list[Job]:
    """Download a board once per BOARD_TTL, even when several roles, users or threads ask for it at the same time."""
    key = (name, slug)
    memo = getattr(_SCOPE, "memo", None)
    if memo is not None and key in memo:
        return memo[key]
    with _BOARD_GUARD:
        lock = _BOARD_LOCKS.setdefault(key, threading.Lock())
    with lock:
        hit = _BOARD_CACHE.get(key)
        if hit is None or not _cache_fresh(hit):
            try:
                jobs = (ADAPTERS.get(name) or _extra_adapters()[name])(slug)
            except (PortalNotFound, PortalError) as e:
                hit = (time.monotonic(), (type(e), str(e)), 0)      # remember the message, never the exception object
            else:
                blob = zlib.compress(pickle.dumps(jobs, protocol=4), 1)       # ~6x smaller than the live objects
                hit = (time.monotonic(), blob, len(blob))
            with _BOARD_GUARD:
                _BOARD_CACHE[key] = hit
            _trim_cache()
        value = hit[1]
    if isinstance(value, tuple):
        # A NEW exception each time. Re-raising one stored exception object makes its traceback grow with every raise,
        # and every traceback frame keeps that search's whole job list alive: a memory leak that filled the server.
        raise value[0](value[1]) from None
    jobs = pickle.loads(zlib.decompress(value))
    if memo is not None:
        memo[key] = jobs
    return jobs


# --------------------------------------------------------------------------
# 5. Filtering + ranking
# --------------------------------------------------------------------------

BATCH_ORDER = {"yes": 0, "internship": 1, "unverified": 2, "unspecified": 3, "": 4}


def filter_jobs(jobs: list[Job], role: str, max_exp: int, days: int,
                include_internships: bool = True, now: datetime | None = None,
                grad_year: int | None = None, include_unspecified: bool = False,
                countries: list[str] | None = None, include_remote: bool = True,
                include_unknown_location: bool = True) -> list[Job]:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)
    kept = []
    for original in jobs:
        job = replace(original)                     # work on a copy: the same board is shared by several roles
        m = match_title(job.title, role)
        if not m:
            continue
        place, _label = geo.location_check(job.location, countries)         # cheap, so it runs before the text analysis
        if (place == "no" or (place == "remote" and not include_remote)
                or (place == "unknown" and not include_unknown_location)):
            continue
        job.countries, job.geo = geo.detect_countries(job.location), place
        if is_intern(job.title):
            job.job_type = "internship"
        if job.job_type == "internship" and not include_internships:
            continue
        exp = classify_experience(job.title, job.description, max_exp)
        if exp == "reject":
            continue
        if job.posted is not None:
            if job.date_kind == "relative":          # e.g. Workday "Posted 3 Days Ago"
                if (now - job.posted).days > days:
                    continue
            elif job.posted < cutoff:
                continue
        if grad_year is not None:
            batch = batch_eligibility(job.title, job.description, grad_year, job.job_type == "internship")
            if batch.status == "no":
                continue                                      # names only other graduation years
            if batch.status == "unspecified" and not include_unspecified:
                continue                                      # full-time job that never says which batch
            job.batch, job.batch_note = batch.status, batch.note
        job.match, job.experience = m, exp
        job.min_years = min_years_required(f"{job.title}. {job.description}")
        job.apply_url = job.apply_url or job.url
        kept.append(job)

    far_past = datetime.min.replace(tzinfo=timezone.utc)
    kept.sort(key=lambda j: (
        BATCH_ORDER.get(j.batch, 4),              # jobs that name your graduation year first
        j.match != "exact",                       # exact first
        j.posted is None,                         # known dates before unknown
        -(j.posted or far_past).timestamp(),      # newest first
    ))
    return kept


# --------------------------------------------------------------------------
# 6. Search one company -> status + jobs
# --------------------------------------------------------------------------

def _run_search(label: str, fetchers: list, role: str, max_exp: int, days: int,
                include_internships: bool, not_found_msg: str,
                grad_year: int | None = None, include_unspecified: bool = False,
                geo_opts: dict | None = None) -> dict:
    all_jobs, reached, errors, scanned = [], False, [], 0
    for name, fetch in fetchers:
        try:
            got = fetch()
            all_jobs.extend(got)
            scanned += getattr(got, "seen", len(got))
            reached = True
        except PortalNotFound:
            continue
        except PortalError as e:
            errors.append(f"{name}: {e}")
    if not reached:
        return {"company": label, "status": "unreachable",
                "reason": "; ".join(errors) if errors else not_found_msg, "jobs": []}
    matches = filter_jobs(all_jobs, role, max_exp, days, include_internships,
                          grad_year=grad_year, include_unspecified=include_unspecified, **(geo_opts or {}))
    return {"company": label, "status": "found" if matches else "no_role",
            "scanned": scanned, "jobs": matches}


def search_company(slug: str, role: str, max_exp: int, days: int,
                   include_internships: bool = True, grad_year: int | None = None,
                   include_unspecified: bool = False, geo_opts: dict | None = None) -> dict:
    """Try Greenhouse and Lever using a company slug."""
    fetchers = [(n, (lambda n=n: fetch_board_cached(n, slug))) for n in ADAPTERS]
    return _run_search(slug, fetchers, role, max_exp, days, include_internships,
                       "not found on Greenhouse, Lever or Ashby - paste its careers page link with --url instead",
                       grad_year=grad_year, include_unspecified=include_unspecified, geo_opts=geo_opts)


def search_url(url: str, role: str, max_exp: int, days: int,
               include_internships: bool = True, grad_year: int | None = None,
               include_unspecified: bool = False, geo_opts: dict | None = None) -> dict:
    """Detect the portal from a careers page link, then search it."""
    d = detect_from_url(url)
    if d is None:
        if not url.strip().lower().startswith(("http://", "https://")):
            return {"company": url, "status": "unreachable", "jobs": [], "reason": "not a web link"}
        import custom_portal
        d = custom_portal.detect(url)                       # Oracle / SmartRecruiters / Workable, or a custom page
    if d["ats"] == "workday":
        label = f"{d['tenant']} (workday)"
        g = geo_opts or {}
        fetchers = [("workday", lambda: fetch_workday(
            d["host"], d["tenant"], d["site"], role, days, countries=g.get("countries"),
            include_remote=g.get("include_remote", True), include_unknown=g.get("include_unknown_location", True)))]
    else:
        label = f"{d['slug']} ({d['ats']})" if d["ats"] not in ("oracle", "smartrecruiters", "workable", "custom", "feed", "amazon", "phenom", "eightfold", "recruitee", "bamboohr", "pinpoint", "breezy", "personio") \
            else f"{urlparse(url).netloc.replace('www.', '')} ({d['ats']})"
        fetchers = [(d["ats"], lambda: fetch_board_cached(d["ats"], d["slug"]))]
    return _run_search(label, fetchers, role, max_exp, days, include_internships,
                       "careers site not found - check the link",
                       grad_year=grad_year, include_unspecified=include_unspecified, geo_opts=geo_opts)


# --------------------------------------------------------------------------
# 7. Output
# --------------------------------------------------------------------------

def age_text(job: Job) -> str:
    if job.posted is None:
        return "date unknown"
    hours = (datetime.now(timezone.utc) - job.posted).total_seconds() / 3600
    label = f"{int(hours)}h ago" if hours < 48 else f"{int(hours // 24)}d ago"
    return f"{label} ({job.date_kind})"


def print_report(result: dict, role: str, days: int, verbose: bool = False) -> None:
    co = result["company"]
    if result["status"] == "unreachable":
        print(f"\n[X] {co}: could not reach portal - {result['reason']}")
        return
    if result["status"] == "no_role":
        print(f"\n[-] {co}: portal reached ({result['scanned']} jobs scanned), "
              f"no '{role}' role posted in the last {days} days")
        return
    print(f"\n[OK] {co}: {len(result['jobs'])} match(es) from {result['scanned']} jobs scanned")
    for j in result["jobs"]:
        exp = j.experience
        if exp == "unspecified" and not j.description:
            exp += ", description not read"
        print(f"   * {j.title}  [{j.match}] [{j.job_type}] [exp: {exp}]")
        print(f"     {j.location or 'location n/a'} | {age_text(j)} | {j.source}")
        print(f"     {j.url}")
        if j.note:
            print(f"     note: {j.note}")
        if verbose:
            yrs = min_years_required(f"{j.title}. {j.description}")
            print(f"     debug: description {len(j.description)} chars | "
                  f"years found: {yrs if yrs is not None else 'none'}")


def main() -> int:
    p = argparse.ArgumentParser(description="Fresher-focused career portal job finder")
    p.add_argument("--company", action="append", default=[], help="company slug, e.g. stripe (repeatable)")
    p.add_argument("--url", action="append", default=[], help="careers page link: Workday/Greenhouse/Lever (repeatable)")
    p.add_argument("--role", required=True, help='e.g. "Software Engineer"')
    p.add_argument("--max-exp", type=int, default=2, help="max years of experience (default 2)")
    p.add_argument("--days", type=int, default=3, help="only jobs posted within N days (default 3)")
    p.add_argument("--no-internships", action="store_true")
    p.add_argument("--json", action="store_true", help="print JSON instead of a report")
    p.add_argument("--verbose", action="store_true", help="show why each job was classified")
    args = p.parse_args()
    if not args.company and not args.url:
        p.error("give at least one --company or --url")

    inc = not args.no_internships
    results = [search_company(c, args.role, args.max_exp, args.days, inc) for c in args.company]
    results += [search_url(u, args.role, args.max_exp, args.days, inc) for u in args.url]
    if args.json:
        def default(o):
            return o.isoformat() if isinstance(o, datetime) else asdict(o)
        print(json.dumps(results, default=default, indent=2))
    else:
        print(f"job_agent v{__version__}")
        for r in results:
            print_report(r, args.role, args.days, args.verbose)
    return 0


if __name__ == "__main__":
    sys.exit(main())
