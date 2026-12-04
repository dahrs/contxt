from __future__ import annotations

import pytest

from app.background import ensure_generated, run_in_background
from app.db.generation_jobs import get_job, start_job


def test__run_in_background_logs_instead_of_raising(caplog: pytest.LogCaptureFixture) -> None:
    def _boom() -> None:
        raise RuntimeError("kaboom")

    run_in_background("test-task", _boom)

    assert "background task test-task failed" in caplog.text


def test__ensure_generated_returns_true_without_running_when_done() -> None:
    ran: list[bool] = []

    assert ensure_generated("k", done=True, generate=lambda: ran.append(True)) is True
    assert ran == []


def test__ensure_generated_runs_once_and_clears_the_job() -> None:
    ran: list[bool] = []

    assert ensure_generated("k", done=False, generate=lambda: ran.append(True)) is False
    assert ran == [True]
    assert get_job("k") is None


def test__ensure_generated_does_not_run_while_another_job_holds_the_key() -> None:
    start_job("k")
    ran: list[bool] = []

    ensure_generated("k", done=False, generate=lambda: ran.append(True))

    assert ran == []


def test__ensure_generated_records_a_failure_for_a_later_retry() -> None:
    def _boom() -> None:
        raise ValueError("bad batch")

    ensure_generated("k", done=False, generate=_boom)

    job = get_job("k")
    assert job is not None and job.status == "failed"
    assert job.error == "ValueError: bad batch"
