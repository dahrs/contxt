from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TypeVar

from app.db.generation_jobs import fail_job, finish_job, get_job, start_job
from app.logging import get_logger

log = get_logger(__name__)

T = TypeVar("T")

_started: list[threading.Thread] = []


def run_in_background(name: str, target: Callable[[], None]) -> None:
    """Runs `target` on a daemon thread. The thread is a boundary: anything it raises is logged."""

    def _boundary() -> None:
        try:
            target()
        except Exception:
            log.exception("background task %s failed", name)

    thread = threading.Thread(target=_boundary, name=name, daemon=True)
    _started.append(thread)
    thread.start()


def wait_for_background(timeout_seconds: float) -> None:
    """For a script about to exit: waits (up to `timeout_seconds` in all) for the background tasks it
    started - reading help, photos - which would otherwise die with it, half done."""
    deadline = datetime.now(UTC) + timedelta(seconds=timeout_seconds)
    while _started:
        remaining = (deadline - datetime.now(UTC)).total_seconds()
        if remaining <= 0:
            log.warning("%d background task(s) still running at exit", len(_started))
            return
        _started.pop().join(remaining)


def start_concurrently(name: str, target: Callable[[], T]) -> Callable[[], T]:
    """Starts `target` on another thread while the caller carries on. The returned function waits for
    it and returns its result - or re-raises, in the caller, whatever it raised."""
    results: list[T] = []
    errors: list[BaseException] = []

    def _run() -> None:
        try:
            results.append(target())
        except BaseException as exc:  # handed over to the caller, re-raised by wait()
            errors.append(exc)

    thread = threading.Thread(target=_run, name=name, daemon=True)
    thread.start()

    def wait() -> T:
        thread.join()
        if errors:
            raise errors[0]
        return results[0]

    return wait


def ensure_generated(
    key: str, *, done: bool, generate: Callable[[], None], retry_after: timedelta | None = None
) -> bool:
    """For content generated on first need: True if it already exists (`done`). Otherwise starts
    `generate` in the background, unless a job for `key` is already running - or, with `retry_after`,
    failed less than that long ago - and returns False."""
    if done:
        return True
    if retry_after is not None and failed_recently(key, retry_after):
        return False
    if start_job(key):
        run_in_background(key, lambda: _run_generation_job(key, generate))
    return False


def job_running(key: str) -> bool:
    job = get_job(key)
    return job is not None and job.status == "running"


def failed_recently(key: str, within: timedelta) -> bool:
    job = get_job(key)
    if job is None or job.status != "failed":
        return False
    return datetime.now(UTC) - datetime.fromisoformat(job.started_at) < within


def _run_generation_job(key: str, generate: Callable[[], None]) -> None:
    try:
        generate()
    except Exception as exc:
        log.exception("generation job %s failed", key)
        fail_job(key, f"{type(exc).__name__}: {exc}"[:500])
        return
    finish_job(key)
    log.info("generation job %s finished", key)
