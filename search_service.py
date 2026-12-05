"""
search_service.py
Runs one search per person in the background, using THAT person's saved profile (roles, experience, countries,
companies ...) and files the result under THAT person's account.

Speed
  * downloaded company boards are shared (job_agent.BOARD_TTL): when a second person searches within 15 minutes,
    nothing is downloaded again, the search is only filtering and takes seconds
  * at most `max_concurrent` searches download at the same time, so many users cannot overload the server
  * results are written to MongoDB in a few bulk operations
"""

import sys
import threading
import time
import traceback
from collections.abc import Callable
from typing import Any

from bson import ObjectId

import jobs_mongo as store
import run_batch as rb


def peak_memory_mb() -> str:
    """Highest memory this server process has used (Linux/Mac); shown in the log to spot an 'out of memory' restart."""
    try:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return str(round(peak / (1024 * 1024 if sys.platform == "darwin" else 1024)))
    except Exception:
        return "unknown"


def select_companies(companies: list[dict], names: list[str]) -> list[dict]:
    """The companies this person chose (empty list = all of them)."""
    if not names:
        return companies
    wanted = set(names)
    return [c for c in companies if (c.get("name") or c.get("slug") or c.get("url")) in wanted]


class SearchManager:
    def __init__(self, db, companies_loader: Callable[[], list[dict]], workers: int = 6,
                 runner: Callable[[dict, Callable[[int, int], None]], dict] | None = None,
                 max_concurrent: int = 1, min_gap: float = 60):
        self.db = db
        self.load_companies = companies_loader
        self.workers = workers
        self.runner = runner or self._default_runner
        self.min_gap = min_gap
        self._slots = threading.BoundedSemaphore(max_concurrent)
        self._lock = threading.Lock()
        self._states: dict[str, dict[str, Any]] = {}
        self.threads: list[threading.Thread] = []

    def _default_runner(self, profile: dict, on_progress: Callable[[int, int], None]) -> dict:
        companies = select_companies(self.load_companies(), profile.get("companies") or [])
        if not companies:
            raise ValueError("none of the chosen companies are in the company list")
        results = rb.run_batch(companies, profile, self.workers, progress=None, on_progress=on_progress, fresh=False)
        return rb.serialise(results, profile)

    def status(self, user_id: str) -> dict:
        with self._lock:
            return dict(self._states.get(user_id) or {"running": False, "queued": False, "started_at": None,
                                                      "finished_at": None, "error": None, "done": 0, "total": 0})

    def start(self, user_id: str, profile: dict, force: bool = False) -> dict:
        """Start this person's search unless one is already running (or one just finished and nothing changed)."""
        with self._lock:
            state = self._states.get(user_id)
            if state and state["running"]:
                return {"started": False, "reason": "already running"}
            if not force and state and state["finished_at"] and time.time() - state["finished_at"] < self.min_gap:
                return {"started": False, "reason": "a run just finished"}
            self._states[user_id] = {"running": True, "queued": True, "started_at": time.time(), "finished_at": None,
                                     "error": None, "done": 0, "total": 0}
        t = threading.Thread(target=self._work, args=(user_id, dict(profile)), daemon=True)
        self.threads = [x for x in self.threads if x.is_alive()] + [t]
        t.start()
        return {"started": True}

    def _progress(self, user_id: str, done: int, total: int) -> None:
        with self._lock:
            self._states[user_id].update(done=done, total=total)

    def _work(self, user_id: str, profile: dict) -> None:
        error = None
        try:
            with self._slots:
                with self._lock:
                    self._states[user_id]["queued"] = False
                data = self.runner(profile, lambda done, total: self._progress(user_id, done, total))
                store.ingest_run(self.db, ObjectId(user_id), data, profile)
        except BaseException as e:                           # report it on the page, keep the server alive
            error = f"{type(e).__name__}: {e}"
            traceback.print_exc()                            # and into the host's log, so the cause can be found
        with self._lock:
            state = self._states[user_id]
            state.update(running=False, queued=False, finished_at=time.time(), error=error)
            took = state["finished_at"] - state["started_at"]
        print(f"[search] user={user_id} {'FAILED: ' + error if error else 'ok'} in {took:.0f}s, "
              f"peak memory {peak_memory_mb()} MB", file=sys.stderr, flush=True)

    def wait_idle(self, timeout: float = 10) -> None:
        """For tests: wait until every started search has finished."""
        for t in list(self.threads):
            t.join(timeout)
