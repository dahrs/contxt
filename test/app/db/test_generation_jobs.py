from __future__ import annotations

from app.db.generation_jobs import fail_interrupted_jobs, fail_job, finish_job, get_job, start_job


def test__get_job_returns_none_when_nothing_started() -> None:
    assert get_job("personas:jpn") is None


def test__start_job_claims_and_persists_running_status() -> None:
    assert start_job("personas:jpn") is True

    job = get_job("personas:jpn")
    assert job is not None
    assert job.status == "running"
    assert job.error is None


def test__start_job_does_not_claim_twice_while_running() -> None:
    start_job("personas:jpn")

    assert start_job("personas:jpn") is False


def test__finish_job_removes_the_row() -> None:
    start_job("personas:jpn")

    finish_job("personas:jpn")

    assert get_job("personas:jpn") is None


def test__fail_job_records_status_and_error() -> None:
    start_job("personas:jpn")

    fail_job("personas:jpn", "boom")

    job = get_job("personas:jpn")
    assert job is not None
    assert (job.status, job.error) == ("failed", "boom")


def test__start_job_claims_again_after_a_failure() -> None:
    start_job("personas:jpn")
    fail_job("personas:jpn", "boom")

    assert start_job("personas:jpn") is True
    assert get_job("personas:jpn").error is None  # type: ignore[union-attr]


def test__jobs_are_isolated_per_key() -> None:
    start_job("personas:jpn")

    assert start_job("personas:fra") is True
    assert start_job("skill_items:eng:jpn:1") is True


def test__fail_interrupted_jobs_frees_jobs_left_running_by_a_dead_process() -> None:
    start_job("personas:jpn")
    start_job("personas:fra")
    fail_job("personas:fra", "already failed")

    assert fail_interrupted_jobs() == 1
    assert get_job("personas:jpn").status == "failed"  # type: ignore[union-attr]
    assert start_job("personas:jpn") is True
