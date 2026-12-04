"""
db.py
The MongoDB connection and the indexes every collection needs.

Collections
  users           one per person: email, password hash and/or Google id, name, and their saved search profile
  jobs            one per (user, job): what was found for that person, and their status (new/saved/applied/skipped/seen)
  descriptions    full job text, stored once per job link and shared by everyone
  runs            one per finished search of a user (counts, and which companies could not be checked)
  login_attempts  recent failed sign-ins, used to slow down password guessing (expires by itself)
  counters        a running number per user for their runs
"""

from datetime import datetime, timezone

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.database import Database


def utcnow() -> datetime:
    """Current UTC time without tzinfo (what MongoDB stores and returns)."""
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def connect(uri: str, db_name: str, timeout_ms: int = 8000) -> Database:
    """Connect and fail fast with a readable message when the server cannot be reached."""
    client = MongoClient(uri, serverSelectionTimeoutMS=timeout_ms, appname="job-agent")
    try:
        client.admin.command("ping")
    except Exception as e:
        raise ConnectionError(
            f"Cannot reach MongoDB ({type(e).__name__}). Check MONGODB_URI in your .env file, and for MongoDB Atlas "
            "add your IP address under Network Access.") from e
    return client[db_name]


def ensure_indexes(db: Database) -> None:
    db.users.create_index([("email", ASCENDING)], unique=True)
    db.users.create_index([("google_sub", ASCENDING)], unique=True, sparse=True)
    db.jobs.create_index([("user_id", ASCENDING), ("job_key", ASCENDING)], unique=True)
    db.jobs.create_index([("user_id", ASCENDING), ("status", ASCENDING), ("rank", ASCENDING), ("posted", DESCENDING)])
    db.jobs.create_index([("user_id", ASCENDING), ("status", ASCENDING), ("posted", DESCENDING)])
    db.jobs.create_index([("user_id", ASCENDING), ("company", ASCENDING)])
    db.descriptions.create_index([("job_key", ASCENDING)], unique=True)
    db.runs.create_index([("user_id", ASCENDING), ("seq", DESCENDING)])
    db.login_attempts.create_index([("at", ASCENDING)], expireAfterSeconds=3600)
    db.login_attempts.create_index([("key", ASCENDING), ("at", DESCENDING)])
