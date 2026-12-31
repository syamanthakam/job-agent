"""Job tracker: data/jobs.json, mirrored to data/tracker.csv so you can open it in Excel."""
from __future__ import annotations

import csv
import os
import threading
import time
from contextlib import contextmanager

from . import config
from .util import read_json, stamp, write_json

JOBS = config.DATA / "jobs.json"
CSV = config.DATA / "tracker.csv"
COLUMNS = ["status", "fit_score", "company", "title", "location", "posted", "url", "resume", "applied_at", "notes", "id"]


_lock = threading.RLock()
_depth = 0


@contextmanager
def locked():
    """One writer at a time, across threads and across programs (the page and the nightly run)."""
    global _depth
    with _lock:
        path = config.DATA / "jobs.lock"
        if _depth == 0:
            for _ in range(200):
                try:
                    os.close(os.open(path, os.O_CREAT | os.O_EXCL))
                    break
                except (FileExistsError, PermissionError):
                    try:
                        if time.time() - path.stat().st_mtime > 15:  # left behind by a closed window
                            path.unlink()
                    except OSError:
                        pass
                    time.sleep(0.05)
        _depth += 1
        try:
            yield
        finally:
            _depth -= 1
            if _depth == 0:
                try:
                    path.unlink()
                except OSError:
                    pass


def load() -> dict:
    return read_json(JOBS, {})


def save(jobs: dict) -> None:
    write_json(JOBS, jobs)
    try:
        with open(CSV, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore")
            w.writeheader()
            rows = sorted(jobs.values(), key=lambda j: (-(j.get("fit_score") or 0), j.get("company", "")))
            for j in rows:
                w.writerow({c: j.get(c, "") for c in COLUMNS})
    except PermissionError:
        pass  # tracker.csv is open in Excel; jobs.json is still saved


def update(job_id: str, **fields) -> dict:
    with locked():
        jobs = load()
        job = jobs.get(job_id, {"id": job_id})
        job.update(fields)
        job["updated_at"] = stamp()
        jobs[job_id] = job
        save(jobs)
        return job
