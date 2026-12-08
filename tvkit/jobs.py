"""Long steps (sign-in, install, Home button) run in the background and report progress."""
from __future__ import annotations

import logging
import secrets
import threading
import traceback

from .problems import Problem

log = logging.getLogger("tvkit.jobs")
_jobs: dict[str, "Job"] = {}


class Job:
    def __init__(self, kind: str):
        self.id = secrets.token_hex(6)
        self.kind = kind
        self.steps: list[str] = []
        self.status = "running"   # running | done | failed
        self.result = None
        self.problem: dict | None = None
        self.cancel = threading.Event()

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "steps": list(self.steps), "status": self.status,
                "result": self.result, "problem": self.problem}


def start(kind: str, work) -> Job:
    """work(say, cancelled) runs on its own thread; its return value becomes the result."""
    job = Job(kind)
    _jobs[job.id] = job

    def run():
        try:
            job.result = work(job.steps.append, job.cancel.is_set)
            job.status = "done"
        except Problem as p:
            log.info("%s stopped: %s", kind, p)
            job.problem, job.status = p.to_dict(), "failed"
        except Exception as e:  # noqa: BLE001
            log.error("%s crashed: %s", kind, traceback.format_exc())
            job.problem = Problem("unexpected", detail=f"{type(e).__name__}: {e}").to_dict()
            job.status = "failed"

    threading.Thread(target=run, daemon=True, name=f"job-{kind}").start()
    return job


def get(job_id: str) -> Job | None:
    return _jobs.get(job_id)
