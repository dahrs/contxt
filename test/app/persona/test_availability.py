from __future__ import annotations

import pytest

import app.persona.availability as availability_module
from app.db.generation_jobs import fail_job, get_job, start_job
from app.persona.availability import ensure_beginner_teacher, ensure_regular_roster
from test.factories import make_persona


@pytest.fixture
def fill_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    return _record_fills(monkeypatch)


def _record_fills(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def _fill(target_lang: str) -> int:
        calls.append(target_lang)
        return 0

    monkeypatch.setattr(availability_module, "fill_persona_roster", _fill)
    return calls


def test__ensure_regular_roster_true_without_generating_when_personas_exist(fill_calls: list[str]) -> None:
    make_persona(target_lang="fra")

    assert ensure_regular_roster("fra") is True
    assert fill_calls == []


def test__ensure_beginner_teacher_false_when_only_the_regular_roster_exists(fill_calls: list[str]) -> None:
    make_persona(target_lang="fra")

    assert ensure_beginner_teacher("fra") is False
    assert fill_calls == ["fra"]


def test__ensure_regular_roster_starts_generation_and_clears_the_job_when_done(fill_calls: list[str]) -> None:
    assert ensure_regular_roster("fra") is False
    assert fill_calls == ["fra"]
    assert get_job("personas:fra") is None


def test__neither_check_starts_a_second_job_while_one_is_running(fill_calls: list[str]) -> None:
    start_job("personas:fra")

    assert ensure_regular_roster("fra") is False
    assert ensure_beginner_teacher("fra") is False
    assert fill_calls == []


def test__a_failed_generation_is_recorded_and_retried_on_the_next_check(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(target_lang: str) -> int:
        raise RuntimeError("llm exploded")

    monkeypatch.setattr(availability_module, "fill_persona_roster", _boom)
    ensure_regular_roster("fra")
    job = get_job("personas:fra")
    assert job is not None and job.status == "failed" and "llm exploded" in (job.error or "")

    calls = _record_fills(monkeypatch)
    ensure_regular_roster("fra")

    assert calls == ["fra"]


def test__a_job_marked_failed_elsewhere_can_be_claimed_again(fill_calls: list[str]) -> None:
    start_job("personas:fra")
    fail_job("personas:fra", "interrupted by a restart")

    ensure_regular_roster("fra")

    assert fill_calls == ["fra"]
