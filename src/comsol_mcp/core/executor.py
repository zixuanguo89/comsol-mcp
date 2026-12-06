"""Serialized COMSOL executor and asynchronous job manager.

The COMSOL clientapi is not thread-safe, so *all* access goes through one
single-threaded executor.  Tool handlers (which run in the MCP server's worker
threads) submit work here; long simulations can be submitted as *jobs* that
report progress and can be polled without blocking the client.
"""

from __future__ import annotations

import threading
import time
import traceback
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..errors import ComsolMCPError, translate


class ComsolExecutor:
    """Runs COMSOL operations one at a time on a dedicated thread."""

    def __init__(self, name: str = "comsol-worker") -> None:
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix=name)
        self._current: str | None = None
        self._lock = threading.Lock()

    def call(self, fn: Callable[..., Any], *args: Any, timeout: float | None = None, **kwargs: Any) -> Any:
        """Run ``fn`` on the COMSOL thread and wait for the result."""
        future = self._pool.submit(fn, *args, **kwargs)
        try:
            return future.result(timeout=timeout)
        except TimeoutError as exc:
            raise ComsolMCPError(
                f"Operation timed out after {timeout} s.",
                hint="The COMSOL operation keeps running in the background. Use job tools for long solves.",
                code="timeout",
            ) from exc

    def submit(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Future:
        return self._pool.submit(fn, *args, **kwargs)

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


@dataclass
class Job:
    """A background task (typically a simulation) managed by the MCP server."""

    id: str
    name: str
    kind: str = "task"
    status: str = "pending"  # pending | running | success | error | cancelled
    created: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None
    progress: float | None = None
    message: str = ""
    result: Any = None
    error: dict | None = None
    artifacts: list[dict] = field(default_factory=list)
    model: str | None = None
    cancel_requested: bool = False

    def duration(self) -> float | None:
        if self.started is None:
            return None
        end = self.finished if self.finished is not None else time.time()
        return round(end - self.started, 3)

    def to_dict(self, include_result: bool = False) -> dict:
        data = {
            "job_id": self.id,
            "name": self.name,
            "kind": self.kind,
            "status": self.status,
            "created": self.created,
            "started": self.started,
            "finished": self.finished,
            "duration_s": self.duration(),
            "progress": self.progress,
            "message": self.message,
            "model": self.model,
            "artifacts": self.artifacts,
        }
        if self.error:
            data["error"] = self.error
        if include_result:
            data["result"] = self.result
        return data


class JobContext:
    """Handle passed to a job function to report progress and artifacts."""

    def __init__(self, job: Job):
        self.job = job

    @property
    def cancelled(self) -> bool:
        return self.job.cancel_requested

    def update(self, progress: float | None = None, message: str | None = None) -> None:
        if progress is not None:
            self.job.progress = max(0.0, min(1.0, float(progress)))
        if message is not None:
            self.job.message = message

    def artifact(self, path: str | Path, description: str = "") -> None:
        p = Path(path)
        self.job.artifacts.append({
            "path": str(p),
            "description": description,
            "exists": p.exists(),
            "size": p.stat().st_size if p.exists() else None,
        })

    def check_cancelled(self) -> None:
        if self.cancelled:
            raise _Cancelled()


class _Cancelled(Exception):
    pass


class JobManager:
    """Creates, tracks and cancels background jobs."""

    def __init__(self, executor: ComsolExecutor, max_jobs: int = 200) -> None:
        self.executor = executor
        self._jobs: dict[str, Job] = {}
        self._order: list[str] = []
        self._lock = threading.Lock()
        self._max_jobs = max_jobs

    # -- creation ---------------------------------------------------------
    def submit(self, name: str, fn: Callable[[JobContext], Any], *, kind: str = "task",
               model: str | None = None) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], name=name, kind=kind, model=model)
        with self._lock:
            self._jobs[job.id] = job
            self._order.append(job.id)
            self._trim()
        self.executor.submit(self._run, job, fn)
        return job

    def _run(self, job: Job, fn: Callable[[JobContext], Any]) -> None:
        if job.cancel_requested:
            job.status = "cancelled"
            job.finished = time.time()
            return
        job.status = "running"
        job.started = time.time()
        ctx = JobContext(job)
        try:
            result = fn(ctx)
            job.result = result
            if ctx.cancelled:
                job.status = "cancelled"
            else:
                job.status = "success"
                job.progress = 1.0
        except _Cancelled:
            job.status = "cancelled"
            job.message = job.message or "Cancelled by user."
        except BaseException as exc:  # noqa: BLE001 - job worker must never crash the pool
            job.status = "error"
            err = translate(exc, context=f"job '{job.name}'")
            job.error = err.to_dict()
            job.error["traceback"] = traceback.format_exc(limit=12)
        finally:
            job.finished = time.time()

    # -- inspection -------------------------------------------------------
    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list(self, limit: int = 50, status: str | None = None) -> list[Job]:
        with self._lock:
            jobs = [self._jobs[j] for j in reversed(self._order) if j in self._jobs]
        if status:
            jobs = [j for j in jobs if j.status == status]
        return jobs[:limit]

    def cancel(self, job_id: str) -> Job | None:
        job = self.get(job_id)
        if job is None:
            return None
        job.cancel_requested = True
        if job.status == "pending":
            job.status = "cancelled"
            job.finished = time.time()
        job.message = "Cancellation requested."
        return job

    def wait(self, job_id: str, timeout: float = 60.0) -> Job | None:
        job = self.get(job_id)
        if job is None:
            return None
        deadline = time.time() + timeout
        while job.status in ("pending", "running") and time.time() < deadline:
            time.sleep(0.05)
        return job

    def _trim(self) -> None:
        if len(self._jobs) <= self._max_jobs:
            return
        for job_id in list(self._order):
            if len(self._jobs) <= self._max_jobs:
                break
            job = self._jobs.get(job_id)
            if job is not None and job.status in ("success", "error", "cancelled"):
                self._jobs.pop(job_id, None)
                self._order.remove(job_id)
