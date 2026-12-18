"""Thread-safe in-memory state for local simulators, tracked jobs, and sessions."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
import threading
from typing import Any, Literal

from gjq_client import LocalSimulator

from .config import GuardError

MAX_TRACKED_JOBS = 500


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class TrackedJob:
    """In-memory handle for a job submitted through this MCP server process."""

    job_id: str
    job: Any
    backend_name: str
    primitive: Literal["sampler", "estimator"]
    shots: int
    is_local: bool
    session_id: str | None = None
    submit_time: str = field(default_factory=utc_now_iso)
    local_engine: str | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class TrackedSession:
    """In-memory handle for a cloud Session created through this MCP server."""

    session_id: str
    backend_name: str
    session: Any
    max_time_seconds: int | None = None
    created_at: str = field(default_factory=utc_now_iso)
    closed: bool = False


class RuntimeStore:
    """Centralized, thread-safe state store for the MCP server process."""

    def __init__(self, max_tracked_jobs: int = MAX_TRACKED_JOBS) -> None:
        self._lock = threading.Lock()
        self._max_tracked_jobs = max_tracked_jobs
        self._local_backends: dict[str, LocalSimulator] = {}
        self._jobs: OrderedDict[str, TrackedJob] = OrderedDict()
        self._sessions: OrderedDict[str, TrackedSession] = OrderedDict()
        self._cloud_submissions = 0

    def get_local_backend(self, engine: str) -> LocalSimulator:
        with self._lock:
            backend = self._local_backends.get(engine)
            if backend is None:
                backend = LocalSimulator(engine=engine)
                self._local_backends[engine] = backend
            return backend

    def register_job(self, tracked: TrackedJob) -> None:
        with self._lock:
            self._jobs[tracked.job_id] = tracked
            self._jobs.move_to_end(tracked.job_id)
            while len(self._jobs) > self._max_tracked_jobs:
                self._jobs.popitem(last=False)

    def get_job(self, job_id: str) -> TrackedJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list_local_jobs(self) -> list[TrackedJob]:
        with self._lock:
            return [job for job in self._jobs.values() if job.is_local]

    def register_session(self, tracked: TrackedSession) -> None:
        with self._lock:
            self._sessions[tracked.session_id] = tracked
            self._sessions.move_to_end(tracked.session_id)

    def get_session(self, session_id: str) -> TrackedSession | None:
        with self._lock:
            return self._sessions.get(session_id)

    def mark_session_closed(self, session_id: str) -> None:
        with self._lock:
            tracked = self._sessions.get(session_id)
            if tracked is not None:
                tracked.closed = True

    def tracked_session_ids(self) -> set[str]:
        with self._lock:
            return set(self._sessions.keys())

    def reserve_cloud_slot(self, limit: int) -> int:
        with self._lock:
            if self._cloud_submissions >= limit:
                raise GuardError(
                    f"Cloud submission limit reached "
                    f"(GJQ_MAX_CLOUD_SUBMISSIONS={limit}). Restart the server "
                    "to reset, or raise the limit if intentional."
                )
            self._cloud_submissions += 1
            return self._cloud_submissions

    def release_cloud_slot(self) -> None:
        with self._lock:
            if self._cloud_submissions > 0:
                self._cloud_submissions -= 1

    def cloud_submission_count(self) -> int:
        with self._lock:
            return self._cloud_submissions

    def reset(self) -> None:
        with self._lock:
            self._local_backends.clear()
            self._jobs.clear()
            self._sessions.clear()
            self._cloud_submissions = 0
