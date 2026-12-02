"""
job_store.py  -  STEP 8
A small database (one file: jobs.db) that remembers every job the agent has ever found.

Why: the freshness window is 3 days, so a daily search finds the same job up to 3 times.
The store makes each job show up as NEW only once.

Job states
  new      found, not handled yet            (shown in the "New" tab)
  seen     you looked at it, did nothing     (set automatically at the NEXT run, only after the job was displayed)
  applied  you applied
  saved    you want to come back to it
  skipped  not interested

You can open jobs.db with any SQLite viewer, or export everything to CSV:
  python job_store.py stats
  python job_store.py export jobs_export.csv
  python job_store.py import results.json        (put an old results.json into the database)
"""

import csv
import io
import json
import os
import shutil
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

USER_STATUSES = ("new", "applied", "saved", "skipped")
ALL_STATUSES = USER_STATUSES + ("seen",)

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_key        TEXT PRIMARY KEY,
    title          TEXT NOT NULL,
    company        TEXT NOT NULL,
    location       TEXT,
    url            TEXT,
    source         TEXT,
    job_type       TEXT,
    match          TEXT,
    experience     TEXT,
    min_years      INTEGER,
    date_kind      TEXT,
    posted         TEXT,
    description    TEXT,
    note           TEXT,
    apply_url      TEXT,
    batch          TEXT,
    batch_note     TEXT,
    roles          TEXT,
    status         TEXT NOT NULL DEFAULT 'new',
    first_seen     TEXT NOT NULL,
    last_seen      TEXT NOT NULL,
    first_run      INTEGER,
    last_run       INTEGER,
    times_seen     INTEGER NOT NULL DEFAULT 1,
    shown_at       TEXT,
    status_changed TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE TABLE IF NOT EXISTS runs (
    run_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    finished_at TEXT,
    companies   INTEGER,
    found       INTEGER,
    new_jobs    INTEGER,
    archived    INTEGER,
    unreachable INTEGER
);
"""

# Link parts that change between visits but do not identify the job.
TRACKING_PARAMS = {"gh_src", "src", "source", "ref", "referrer", "lever-origin", "lever-source", "fbclid", "gclid"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


NEW_COLUMNS = ("apply_url", "batch", "batch_note")      # added after the first release: older databases get them on open


def _migrate(con: sqlite3.Connection) -> None:
    existing = {row["name"] for row in con.execute("PRAGMA table_info(jobs)")}
    for column in NEW_COLUMNS:
        if column not in existing:
            con.execute(f"ALTER TABLE jobs ADD COLUMN {column} TEXT")
    con.commit()


def connect(db_path: str) -> sqlite3.Connection:
    con = sqlite3.connect(db_path, timeout=30)       # wait up to 30 s if another thread is writing
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    _migrate(con)
    return con


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------

def job_key(url: str, company: str = "", title: str = "", location: str = "") -> str:
    """Stable identity of a job: its link without tracking junk (or company|title|location if there is no link)."""
    url = (url or "").strip()
    if url:
        p = urlparse(url)
        query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
                 if not k.lower().startswith("utm_") and k.lower() not in TRACKING_PARAMS]
        return urlunparse((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), "",
                           urlencode(sorted(query)), ""))
    return "|".join(x.strip().lower() for x in (company, title, location))


def flatten_results(data: dict) -> list[dict]:
    """One entry per distinct job from a run_batch results dict; roles that found it are merged."""
    merged: dict = {}
    for r in data.get("results", []):
        for j in r.get("jobs", []):
            key = job_key(j.get("url", ""), r.get("company", ""), j.get("title", ""), j.get("location", ""))
            if key in merged:
                if r["role"] not in merged[key]["roles"]:
                    merged[key]["roles"].append(r["role"])
                continue
            merged[key] = {**j, "job_key": key, "company": r.get("company", ""), "roles": [r["role"]]}
    return list(merged.values())


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def backup(db_path: str) -> None:
    """Keep one copy of the database from before each run. Cheap insurance against a bad write."""
    if os.path.exists(db_path) and os.path.getsize(db_path) > 0:
        shutil.copy2(db_path, db_path + ".bak")


def ingest_run(db_path: str, data: dict) -> dict:
    """Store the jobs of one finished run. Returns a summary: found / new / archived / total."""
    backup(db_path)
    jobs = flatten_results(data)
    stamp = now_iso()
    results = data.get("results", [])
    with closing(connect(db_path)) as con, con:                      # one transaction: all or nothing
        # Jobs the user has already been shown but never acted on are filed as "seen earlier".
        archived = con.execute(
            "UPDATE jobs SET status='seen', status_changed=? WHERE status='new' AND shown_at IS NOT NULL",
            (stamp,)).rowcount
        run_id = con.execute("INSERT INTO runs(finished_at) VALUES (?)", (stamp,)).lastrowid
        new_count = 0
        for j in jobs:
            row = con.execute("SELECT roles FROM jobs WHERE job_key=?", (j["job_key"],)).fetchone()
            fields = (j.get("title", ""), j.get("location", ""), j.get("url", ""), j.get("source", ""),
                      j.get("job_type", ""), j.get("match", ""), j.get("experience", ""), j.get("min_years"),
                      j.get("date_kind", ""), j.get("posted"), j.get("description", ""), j.get("note", ""),
                      j.get("apply_url") or j.get("url", ""), j.get("batch", ""), j.get("batch_note", ""))
            if row:
                roles = sorted(set(json.loads(row["roles"] or "[]")) | set(j["roles"]))
                con.execute(
                    "UPDATE jobs SET title=?, location=?, url=?, source=?, job_type=?, match=?, experience=?, "
                    "min_years=?, date_kind=?, posted=?, description=COALESCE(NULLIF(?, ''), description), note=?, "
                    "apply_url=?, batch=?, batch_note=?, "
                    "roles=?, last_seen=?, "
                    "last_run=?, times_seen=times_seen+1 WHERE job_key=?",
                    fields + (json.dumps(roles), stamp, run_id, j["job_key"]))
            else:
                new_count += 1
                con.execute(
                    "INSERT INTO jobs(title, location, url, source, job_type, match, experience, min_years, "
                    "date_kind, posted, description, note, apply_url, batch, batch_note, roles, company, job_key, "
                    "status, first_seen, last_seen, first_run, last_run, times_seen) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'new',?,?,?,?,1)",
                    fields + (json.dumps(j["roles"]), j.get("company", ""), j["job_key"], stamp, stamp, run_id, run_id))
        unreachable = sum(1 for r in results if r.get("status") == "unreachable")
        companies = len({r.get("company") for r in results})
        con.execute("UPDATE runs SET companies=?, found=?, new_jobs=?, archived=?, unreachable=? WHERE run_id=?",
                    (companies, len(jobs), new_count, archived, unreachable, run_id))
        total = con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    return {"run_id": run_id, "found": len(jobs), "new": new_count, "archived": archived, "total": total}


def mark_shown(db_path: str) -> int:
    """Called when the dashboard displays its New tab: those jobs are now 'seen by you'."""
    if not os.path.exists(db_path):
        return 0
    with closing(connect(db_path)) as con, con:
        return con.execute("UPDATE jobs SET shown_at=? WHERE status='new' AND shown_at IS NULL",
                           (now_iso(),)).rowcount


def set_status(db_path: str, key: str, status: str) -> str:
    if status not in USER_STATUSES:
        raise ValueError(f"status must be one of {', '.join(USER_STATUSES)}")
    with closing(connect(db_path)) as con, con:
        if con.execute("UPDATE jobs SET status=?, status_changed=? WHERE job_key=?",
                       (status, now_iso(), key)).rowcount == 0:
            raise ValueError("unknown job")
    return status


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def age_text(posted: str | None, date_kind: str) -> str:
    if not posted:
        return "date unknown"
    try:
        dt = datetime.fromisoformat(posted)
    except ValueError:
        return "date unknown"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    hours = (datetime.now(timezone.utc) - dt).total_seconds() / 3600
    label = f"{int(hours)}h ago" if hours < 48 else f"{int(hours // 24)}d ago"
    return f"{label} ({date_kind})"


def last_run(db_path: str) -> dict | None:
    if not os.path.exists(db_path):
        return None
    with closing(connect(db_path)) as con:
        row = con.execute("SELECT * FROM runs ORDER BY run_id DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def load_jobs(db_path: str) -> list[dict]:
    """Every stored job for the dashboard (without the long description text)."""
    if not os.path.exists(db_path):
        return []
    with closing(connect(db_path)) as con:
        latest = con.execute("SELECT MAX(run_id) FROM runs").fetchone()[0]
        rows = con.execute(
            "SELECT job_key, title, company, location, url, source, job_type, match, experience, min_years, "
            "date_kind, posted, note, apply_url, batch, batch_note, roles, status, first_seen, last_seen, "
            "times_seen, last_run, "
            "(description IS NOT NULL AND description <> '') AS desc_read FROM jobs "
            "ORDER BY CASE batch WHEN 'yes' THEN 0 WHEN 'internship' THEN 1 WHEN 'unverified' THEN 2 "
            "WHEN 'unspecified' THEN 3 ELSE 4 END, (match='exact') DESC, posted DESC").fetchall()
    jobs = []
    for r in rows:
        j = dict(r)
        j["roles"] = json.loads(j["roles"] or "[]")
        j["desc_read"] = bool(j["desc_read"])
        j["apply_url"] = j["apply_url"] or j["url"]
        j["batch"], j["batch_note"] = j["batch"] or "", j["batch_note"] or ""
        j["still_listed"] = j.pop("last_run") == latest
        j["age_text"] = age_text(j["posted"], j["date_kind"])
        jobs.append(j)
    return jobs


def get_job(db_path: str, key: str) -> dict | None:
    """One stored job INCLUDING its full description (load_jobs leaves the long text out)."""
    if not os.path.exists(db_path):
        return None
    with closing(connect(db_path)) as con:
        row = con.execute("SELECT * FROM jobs WHERE job_key=?", (key,)).fetchone()
    if row is None:
        return None
    job = dict(row)
    job["roles"] = json.loads(job["roles"] or "[]")
    for field in ("description", "batch", "batch_note", "note"):
        job[field] = job.get(field) or ""
    job["apply_url"] = job.get("apply_url") or job["url"]
    job["age_text"] = age_text(job["posted"], job["date_kind"])
    return job


def set_description(db_path: str, key: str, text: str) -> None:
    """Save a description that was fetched on demand, so it is only fetched once."""
    with closing(connect(db_path)) as con, con:
        con.execute("UPDATE jobs SET description=? WHERE job_key=?", (text, key))


def counts(db_path: str) -> dict:
    out = {s: 0 for s in ALL_STATUSES}
    if not os.path.exists(db_path):
        return out
    with closing(connect(db_path)) as con:
        for status, n in con.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status"):
            out[status] = n
    return out


EXPORT_FIELDS = ["status", "company", "title", "location", "apply_url", "url", "source", "job_type", "batch",
                 "batch_note", "match", "experience", "min_years", "posted", "first_seen", "last_seen", "times_seen",
                 "roles"]


def export_csv_text(db_path: str) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=EXPORT_FIELDS, extrasaction="ignore")
    w.writeheader()
    for j in load_jobs(db_path):
        w.writerow({**j, "roles": ", ".join(j["roles"])})
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    db = "jobs.db"
    if not argv or argv[0] not in ("stats", "export", "import"):
        print(__doc__)
        return 1
    if argv[0] == "stats":
        if not os.path.exists(db):
            print("No jobs.db yet. Run run_batch.py or press 'Run search' on the dashboard first.")
            return 1
        c = counts(db)
        lr = last_run(db)
        print(f"{sum(c.values())} jobs stored: " + ", ".join(f"{n} {s}" for s, n in c.items()))
        if lr:
            print(f"Last run #{lr['run_id']} at {lr['finished_at']}: found {lr['found']}, {lr['new_jobs']} new, "
                  f"{lr['unreachable']} company searches could not be checked")
        return 0
    if argv[0] == "export":
        target = argv[1] if len(argv) > 1 else "jobs_export.csv"
        with open(target, "w", encoding="utf-8-sig", newline="") as f:      # BOM so Excel reads it correctly
            f.write(export_csv_text(db))
        print(f"Wrote {target}")
        return 0
    if len(argv) < 2:
        print("Usage: python job_store.py import results.json")
        return 1
    try:
        with open(argv[1], encoding="utf-8") as f:
            summary = ingest_run(db, json.load(f))
    except (OSError, json.JSONDecodeError) as e:
        print(f"Cannot import {argv[1]}: {e}")
        return 1
    print(f"Imported: {summary['found']} jobs found, {summary['new']} new, {summary['total']} stored in total")
    return 0


if __name__ == "__main__":
    sys.exit(main())
