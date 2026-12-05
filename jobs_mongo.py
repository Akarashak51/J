"""
jobs_mongo.py
Every person's jobs, stored in MongoDB (the replacement for the old one-file jobs.db).

Job states
  new      found, not handled yet            (shown in the "New" tab)
  seen     you looked at it, did nothing     (set automatically at your NEXT search, only after the job was displayed)
  applied  you applied
  saved    you want to come back to it
  skipped  not interested

Reading is done by the database: filters, sorting and paging all run in MongoDB, so the page only ever receives
the one page of jobs on screen (instead of every job ever found).
"""

import csv
import io
import re
from datetime import datetime, timezone

from bson import ObjectId
from pymongo import ASCENDING, DESCENDING, InsertOne, ReturnDocument, UpdateOne

import geo
import job_store as legacy            # reuse the link normaliser, so a job keeps one identity everywhere
from db import utcnow

USER_STATUSES = legacy.USER_STATUSES
ALL_STATUSES = legacy.ALL_STATUSES
TABS = ("new", "saved", "applied", "skipped", "seen", "all")
BATCH_RANK = {"yes": 0, "internship": 1, "unverified": 2, "unspecified": 3, "": 4}
PAGE_SIZE = 25
MAX_PAGE_SIZE = 100
LIST_FIELDS = {"description": 0}


def _naive_utc(iso: str | None) -> datetime | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() + "+00:00" if dt else None


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def next_run_number(db, user_id: ObjectId) -> int:
    doc = db.counters.find_one_and_update({"_id": f"run:{user_id}"}, {"$inc": {"seq": 1}}, upsert=True,
                                          return_document=ReturnDocument.AFTER)
    return int(doc["seq"])


def ingest_run(db, user_id: ObjectId, data: dict, profile: dict | None = None) -> dict:
    """Store the jobs of one finished search for this user. `data` is the dict from run_batch.serialise().
    Returns {run_id, found, new, archived, total}. All writes are batched: a few round trips, however many jobs."""
    stamp = utcnow()
    jobs = legacy.flatten_results(data)
    results = data.get("results", [])
    run_no = next_run_number(db, user_id)

    archived = db.jobs.update_many(
        {"user_id": user_id, "status": "new", "shown_at": {"$ne": None}},
        {"$set": {"status": "seen", "status_changed": stamp}}).modified_count

    existing = {d["job_key"]: d for d in db.jobs.find(
        {"user_id": user_id, "job_key": {"$in": [j["job_key"] for j in jobs]}}, {"job_key": 1, "roles": 1})}
    ops, descriptions, new_count = [], [], 0
    for j in jobs:
        key = j["job_key"]
        text = j.get("description") or ""
        if text:
            descriptions.append(UpdateOne({"job_key": key}, {"$set": {"job_key": key, "description": text}},
                                          upsert=True))
        fields = {
            "title": j.get("title", ""), "company": j.get("company", ""), "location": j.get("location", ""),
            "countries": j.get("countries") or [], "geo": j.get("geo", ""), "url": j.get("url", ""),
            "apply_url": j.get("apply_url") or j.get("url", ""), "source": j.get("source", ""),
            "job_type": j.get("job_type", ""), "match": j.get("match", ""), "experience": j.get("experience", ""),
            "min_years": j.get("min_years"), "date_kind": j.get("date_kind", ""),
            "posted": _naive_utc(j.get("posted")), "note": j.get("note", ""), "batch": j.get("batch", ""),
            "batch_note": j.get("batch_note", ""), "desc_read": bool(text),
            "rank": BATCH_RANK.get(j.get("batch", ""), 4) * 2 + (0 if j.get("match") == "exact" else 1),
            "last_seen": stamp, "last_run": run_no,
        }
        old = existing.get(key)
        if old:
            roles = sorted(set(old.get("roles") or []) | set(j["roles"]))
            if not text:
                fields.pop("desc_read")                    # keep "description read" if an earlier run had read it
            ops.append(UpdateOne({"_id": old["_id"]}, {"$set": {**fields, "roles": roles}, "$inc": {"times_seen": 1}}))
        else:
            new_count += 1
            ops.append(InsertOne({**fields, "user_id": user_id, "job_key": key, "roles": sorted(j["roles"]),
                                  "status": "new", "first_seen": stamp, "first_run": run_no, "times_seen": 1,
                                  "shown_at": None, "status_changed": None}))
    if ops:
        db.jobs.bulk_write(ops, ordered=False)
    if descriptions:
        db.descriptions.bulk_write(descriptions, ordered=False)

    unreachable = [{"company": r.get("company", ""), "role": r.get("role", ""), "reason": r.get("reason", "")}
                   for r in results if r.get("status") == "unreachable"]
    quiet = [{"company": r.get("company", ""), "role": r.get("role", "")} for r in results
             if r.get("status") == "no_role"]
    db.runs.insert_one({
        "user_id": user_id, "seq": run_no, "finished_at": stamp, "found": len(jobs), "new_jobs": new_count,
        "archived": archived, "companies": len({r.get("company") for r in results}),
        "unreachable": len(unreachable), "broken": unreachable[:300], "quiet": quiet[:300],
        "profile": data.get("profile") or profile or {}})
    total = db.jobs.count_documents({"user_id": user_id})
    return {"run_id": run_no, "found": len(jobs), "new": new_count, "archived": archived, "total": total}


def mark_shown(db, user_id: ObjectId, keys: list[str]) -> int:
    """The New jobs on the page that was just sent to the person are now 'seen by you'."""
    if not keys:
        return 0
    return db.jobs.update_many({"user_id": user_id, "job_key": {"$in": keys}, "status": "new", "shown_at": None},
                               {"$set": {"shown_at": utcnow()}}).modified_count


def set_status(db, user_id: ObjectId, key: str, status: str) -> str:
    if status not in USER_STATUSES:
        raise ValueError(f"status must be one of {', '.join(USER_STATUSES)}")
    update = {"status": status, "status_changed": utcnow()}
    if status != "new":
        update["shown_at"] = utcnow()
    else:
        update["shown_at"] = None
    if db.jobs.update_one({"user_id": user_id, "job_key": key}, {"$set": update}).matched_count == 0:
        raise ValueError("unknown job")
    return status


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def _age_text(posted: datetime | None, date_kind: str) -> str:
    if not posted:
        return "date unknown"
    hours = (utcnow() - posted).total_seconds() / 3600
    label = f"{max(0, int(hours))}h ago" if hours < 48 else f"{int(hours // 24)}d ago"
    return f"{label} ({date_kind})"


def last_run(db, user_id: ObjectId) -> dict | None:
    run = db.runs.find_one({"user_id": user_id}, sort=[("seq", DESCENDING)])
    if not run:
        return None
    return {"run_id": run["seq"], "finished_at": _iso(run["finished_at"]), "found": run["found"],
            "new_jobs": run["new_jobs"], "companies": run.get("companies", 0), "unreachable": run.get("unreachable", 0),
            "broken": run.get("broken", []), "quiet": run.get("quiet", []), "profile": run.get("profile", {})}


def _public(doc: dict, latest_run: int | None) -> dict:
    return {
        "job_key": doc["job_key"], "title": doc["title"], "company": doc["company"], "location": doc.get("location", ""),
        "countries": doc.get("countries", []), "geo": doc.get("geo", ""), "url": doc.get("url", ""),
        "apply_url": doc.get("apply_url") or doc.get("url", ""), "source": doc.get("source", ""),
        "job_type": doc.get("job_type", ""), "match": doc.get("match", ""), "experience": doc.get("experience", ""),
        "min_years": doc.get("min_years"), "date_kind": doc.get("date_kind", ""), "posted": _iso(doc.get("posted")),
        "note": doc.get("note", ""), "batch": doc.get("batch", ""), "batch_note": doc.get("batch_note", ""),
        "roles": doc.get("roles", []), "status": doc.get("status", "new"), "first_seen": _iso(doc.get("first_seen")),
        "times_seen": doc.get("times_seen", 1), "desc_read": bool(doc.get("desc_read")),
        "still_listed": doc.get("last_run") == latest_run, "age_text": _age_text(doc.get("posted"), doc.get("date_kind", "")),
    }


def _scope(f: dict, scope_countries: list[str] | None, country: str = "") -> None:
    """Strict countries: with countries chosen, only jobs located in one of them are visible."""
    if scope_countries:
        if country and country not in scope_countries:
            f["countries"] = {"$in": []}                    # asked for a country that is not chosen: nothing matches
        else:
            f["countries"] = country or {"$in": list(scope_countries)}
    elif country:
        f["countries"] = country


def build_filter(user_id: ObjectId, *, tab: str = "new", q: str = "", role: str = "", company: str = "",
                 country: str = "", job_type: str = "", exp: str = "", match: str = "", batch: str = "",
                 scope_countries: list[str] | None = None) -> dict:
    f: dict = {"user_id": user_id}
    if tab in ("new", "saved", "applied", "skipped", "seen"):
        f["status"] = tab
    elif tab != "all":
        raise ValueError("unknown tab")
    q = q.strip()
    if q:
        rx = {"$regex": re.escape(q[:80]), "$options": "i"}
        f["$or"] = [{"title": rx}, {"company": rx}, {"location": rx}]
    if role:
        f["roles"] = role
    if company:
        f["company"] = company
    _scope(f, scope_countries, country)
    if job_type in ("full-time", "internship"):
        f["job_type"] = job_type
    if exp in ("fit", "unspecified"):
        f["experience"] = exp
    if match == "exact":
        f["match"] = "exact"
    if batch == "other":
        f["batch"] = {"$in": ["", "unspecified", "unverified"]}
    elif batch in ("yes", "internship"):
        f["batch"] = batch
    return f


def query_jobs(db, user_id: ObjectId, *, sort: str = "best", page: int = 1, per_page: int = PAGE_SIZE,
               **filters) -> dict:
    """One page of this person's jobs, filtered and sorted by the database."""
    flt = build_filter(user_id, **filters)
    per_page = max(1, min(int(per_page), MAX_PAGE_SIZE))
    page = max(1, int(page))
    order = [("posted", DESCENDING), ("_id", ASCENDING)] if sort == "new" else \
            [("rank", ASCENDING), ("posted", DESCENDING), ("_id", ASCENDING)]
    latest = (db.runs.find_one({"user_id": user_id}, {"seq": 1}, sort=[("seq", DESCENDING)]) or {}).get("seq")
    total = db.jobs.count_documents(flt)
    docs = list(db.jobs.find(flt, LIST_FIELDS).sort(order).skip((page - 1) * per_page).limit(per_page))
    return {"jobs": [_public(d, latest) for d in docs], "total": total, "page": page, "per_page": per_page,
            "pages": max(1, -(-total // per_page))}


def tab_counts(db, user_id: ObjectId, scope_countries: list[str] | None = None) -> dict:
    counts = {s: 0 for s in ALL_STATUSES}
    match: dict = {"user_id": user_id}
    _scope(match, scope_countries)
    for row in db.jobs.aggregate([{"$match": match}, {"$group": {"_id": "$status", "n": {"$sum": 1}}}]):
        counts[row["_id"]] = row["n"]
    counts["all"] = sum(counts[s] for s in ALL_STATUSES)
    return counts


def facets(db, user_id: ObjectId, scope_countries: list[str] | None = None) -> dict:
    """Values for the filter drop-downs on the page."""
    flt: dict = {"user_id": user_id}
    _scope(flt, scope_countries)
    countries = db.jobs.distinct("countries", flt)
    if scope_countries:
        countries = [c for c in countries if c in scope_countries]
    return {"companies": sorted(db.jobs.distinct("company", flt), key=str.lower),
            "roles": sorted(db.jobs.distinct("roles", flt), key=str.lower), "countries": sorted(countries)}


def get_description(db, user_id: ObjectId, key: str) -> str | None:
    """Full text of one of this person's jobs, or None if the job is not theirs."""
    if not db.jobs.find_one({"user_id": user_id, "job_key": key}, {"_id": 1}):
        return None
    doc = db.descriptions.find_one({"job_key": key})
    return (doc or {}).get("description", "")


EXPORT_FIELDS = ["status", "company", "title", "location", "countries", "apply_url", "url", "source", "job_type",
                 "batch", "batch_note", "match", "experience", "min_years", "posted", "first_seen", "times_seen", "roles"]


def export_csv_text(db, user_id: ObjectId) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=EXPORT_FIELDS, extrasaction="ignore")
    w.writeheader()
    for doc in db.jobs.find({"user_id": user_id}, LIST_FIELDS).sort([("rank", ASCENDING), ("posted", DESCENDING)]):
        j = _public(doc, None)
        w.writerow({**j, "roles": ", ".join(j["roles"]), "countries": ", ".join(j["countries"])})
    return buf.getvalue()


def import_sqlite(db, user_id: ObjectId, sqlite_path: str) -> int:
    """Copy the jobs of an old jobs.db into this person's account (keeps their status: applied / saved / ...)."""
    stamp = utcnow()
    old_jobs = legacy.load_jobs(sqlite_path)
    ops, desc_ops = [], []
    for j in old_jobs:
        full = legacy.get_job(sqlite_path, j["job_key"]) or j
        doc = {
            "title": j["title"], "company": j["company"], "location": j.get("location") or "",
            "countries": geo.detect_countries(j.get("location") or ""), "geo": "",
            "url": j.get("url") or "", "apply_url": j.get("apply_url") or j.get("url") or "",
            "source": j.get("source") or "", "job_type": j.get("job_type") or "", "match": j.get("match") or "",
            "experience": j.get("experience") or "", "min_years": j.get("min_years"),
            "date_kind": j.get("date_kind") or "", "posted": _naive_utc(j.get("posted")), "note": j.get("note") or "",
            "batch": j.get("batch") or "", "batch_note": j.get("batch_note") or "", "roles": j.get("roles", []),
            "desc_read": bool(full.get("description")),
            "rank": BATCH_RANK.get(j.get("batch") or "", 4) * 2 + (0 if j.get("match") == "exact" else 1),
            "last_seen": _naive_utc(j.get("last_seen")) or stamp, "last_run": 0, "status": j.get("status", "new"),
            "first_seen": _naive_utc(j.get("first_seen")) or stamp, "first_run": 0,
            "times_seen": j.get("times_seen", 1), "shown_at": stamp, "status_changed": stamp}
        ops.append(UpdateOne({"user_id": user_id, "job_key": j["job_key"]}, {"$setOnInsert": doc}, upsert=True))
        if full.get("description"):
            desc_ops.append(UpdateOne({"job_key": j["job_key"]},
                                      {"$setOnInsert": {"job_key": j["job_key"], "description": full["description"]}},
                                      upsert=True))
    if desc_ops:
        db.descriptions.bulk_write(desc_ops, ordered=False)
    if ops:
        db.jobs.bulk_write(ops, ordered=False)
    return len(ops)
