"""
manage.py
Small admin commands for the MongoDB database.

  python manage.py check                                   test the connection and create the indexes
  python manage.py stats                                   how many users and jobs are stored
  python manage.py import-sqlite you@example.com jobs.db   copy the jobs of your OLD jobs.db into your account
"""

import sys

import config as cfg
import jobs_mongo as store
from db import connect, ensure_indexes

USAGE = __doc__


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] not in ("check", "stats", "import-sqlite"):
        print(USAGE)
        return 1
    config = cfg.from_env()
    try:
        db = connect(config.mongodb_uri, config.mongodb_db)
    except ConnectionError as e:
        print(e)
        return 1
    ensure_indexes(db)
    if argv[0] == "check":
        print(f"Connected to MongoDB database '{config.mongodb_db}'. Indexes are ready.")
        return 0
    if argv[0] == "stats":
        print(f"{db.users.count_documents({})} user(s), {db.jobs.count_documents({})} stored job(s), "
              f"{db.runs.count_documents({})} search run(s)")
        return 0
    if len(argv) != 3:
        print("Usage: python manage.py import-sqlite you@example.com jobs.db")
        return 1
    user = db.users.find_one({"email": argv[1].strip().lower()})
    if not user:
        print(f"No account with the email {argv[1]}. Create it on the website first, then run this again.")
        return 1
    try:
        count = store.import_sqlite(db, user["_id"], argv[2])
    except Exception as e:
        print(f"Cannot import {argv[2]}: {type(e).__name__}: {e}")
        return 1
    print(f"Copied {count} job(s) from {argv[2]} into the account {user['email']}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
