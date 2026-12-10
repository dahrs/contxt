from __future__ import annotations

import pytest

from app.db.personas import get_beginner_teacher_persona, list_personas
from app.llm.client import LLMError
from app.persona.generation import REGULAR_ROSTER_SIZE, _GeneratedPersona, _GeneratedPersonas, fill_persona_roster
from test.conftest import FakeLLMClient
from test.factories import make_persona


def _persona(name: str) -> _GeneratedPersona:
    return _GeneratedPersona(
        name=name,
        origin="Tours",
        age=30,
        background="bg",
        physical_description="desc",
        psychological_profile="warm",
        social_habits="habits",
        explanation_style="metaphors",
        teaching_philosophy="patient",
        correction_style="gentle",
        preferred_medium="storytelling",
        vocabulary_strictness="strict",
        cultural_depth="light",
        timezone="Europe/Paris",
        daily_routine="N/A",
        free_hours=[20, 21],
        interests=["cooking"],
    )


def _respond_with_requested_count(system_prompt: str, user_prompt: str) -> _GeneratedPersonas:
    count = int(user_prompt.split("exactly ")[1].split(" ")[0])
    return _GeneratedPersonas(personas=[_persona(f"P{i}") for i in range(count)])


def test__fill_persona_roster_creates_the_full_roster_and_a_teacher(use_fake_llm: FakeLLMClient) -> None:
    use_fake_llm.judge_responses[_GeneratedPersonas] = _respond_with_requested_count

    created = fill_persona_roster("fra")

    assert created == REGULAR_ROSTER_SIZE + 1
    assert len(list_personas("fra")) == REGULAR_ROSTER_SIZE
    assert get_beginner_teacher_persona("fra") is not None


def test__fill_persona_roster_only_tops_up_what_is_missing(use_fake_llm: FakeLLMClient) -> None:
    for i in range(REGULAR_ROSTER_SIZE - 2):
        make_persona(name=f"existing {i}")
    make_persona(is_beginner_teacher=True)
    use_fake_llm.judge_responses[_GeneratedPersonas] = _respond_with_requested_count

    created = fill_persona_roster("fra")

    assert created == 2
    assert len(use_fake_llm.judge_calls) == 1
    assert "Create exactly 2 distinct personas" in use_fake_llm.judge_calls[0][1]


def test__fill_persona_roster_names_the_language_in_words(use_fake_llm: FakeLLMClient) -> None:
    use_fake_llm.judge_responses[_GeneratedPersonas] = _respond_with_requested_count

    fill_persona_roster("jpn")

    for system_prompt, _, _ in use_fake_llm.judge_calls:
        assert "Japanese" in system_prompt
        assert "jpn" not in system_prompt


def test__fill_persona_roster_gives_up_if_the_model_keeps_returning_nothing(use_fake_llm: FakeLLMClient) -> None:
    use_fake_llm.judge_responses[_GeneratedPersonas] = _GeneratedPersonas(personas=[])

    with pytest.raises(RuntimeError, match="incomplete"):
        fill_persona_roster("fra")


def test__fill_persona_roster_propagates_llm_failures(use_fake_llm: FakeLLMClient) -> None:
    use_fake_llm.judge_responses[_GeneratedPersonas] = LLMError("down")

    with pytest.raises(LLMError):
        fill_persona_roster("fra")


def test__fill_persona_roster_rejects_an_invalid_timezone(use_fake_llm: FakeLLMClient) -> None:
    bad = _persona("Bad").model_copy(update={"timezone": "Paris"})
    use_fake_llm.judge_responses[_GeneratedPersonas] = _GeneratedPersonas(personas=[bad])

    with pytest.raises(ValueError, match="IANA"):
        fill_persona_roster("fra")


def test__fill_persona_roster_makes_everyone_a_native_speaker_but_one_in_a_new_roster(
    use_fake_llm: FakeLLMClient,
) -> None:
    use_fake_llm.judge_responses[_GeneratedPersonas] = _respond_with_requested_count

    fill_persona_roster("fra")

    regular = [
        system for system, _ in use_fake_llm.judge_calls_for(_GeneratedPersonas) if "is a native speaker" in system
    ]
    assert len(regular) == REGULAR_ROSTER_SIZE // 5
    assert [("non-native" in system) for system in regular] == [False] * (len(regular) - 1) + [True]


def test__fill_persona_roster_tops_up_with_native_speakers_unlike_the_existing_ones(
    use_fake_llm: FakeLLMClient,
) -> None:
    make_persona(name="Léa Fabre")
    make_persona(is_beginner_teacher=True)
    use_fake_llm.judge_responses[_GeneratedPersonas] = _respond_with_requested_count

    fill_persona_roster("fra")

    for system, user in use_fake_llm.judge_calls_for(_GeneratedPersonas):
        assert "non-native" not in system  # the exception is for a brand-new roster only
        assert "Léa Fabre" in user
