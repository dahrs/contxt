from __future__ import annotations

import threading
from collections.abc import Callable

from app.db.generation_jobs import fail_job, finish_job, start_job
from app.logging import get_logger

log = get_logger(__name__)


def run_in_background(name: str, target: Callable[[], None]) -> None:
    """Runs `target` on a daemon thread. The thread is a boundary: anything it raises is logged."""

    def _boundary() -> None:
        try:
            target()
        except Exception:
            log.exception("background task %s failed", name)

    threading.Thread(target=_boundary, name=name, daemon=True).start()


def ensure_generated(key: str, *, done: bool, generate: Callable[[], None]) -> bool:
    """For content generated on first need: True if it already exists (`done`). Otherwise starts
    `generate` in the background, unless a job for `key` is already running, and returns False."""
    if done:
        return True
    if start_job(key):
        run_in_background(key, lambda: _run_generation_job(key, generate))
    return False


def _run_generation_job(key: str, generate: Callable[[], None]) -> None:
    try:
        generate()
    except Exception as exc:
        log.exception("generation job %s failed", key)
        fail_job(key, f"{type(exc).__name__}: {exc}"[:500])
        return
    finish_job(key)
    log.info("generation job %s finished", key)
