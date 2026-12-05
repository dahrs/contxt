from __future__ import annotations

from app.db.models import User
from app.db.reading_help import list_help_options
from app.llm.client import LLMError
from app.readings.options import (
    MAX_OPTIONS,
    _GeneratedOption,
    _GeneratedOptions,
    chosen_help,
    ensure_help_options,
    generate_help_options,
)
from test.conftest import FakeLLMClient
from test.factories import make_help_option, make_user


def _option(key: str, **overrides: str) -> _GeneratedOption:
    values = {"key": key, "label": key.title(), "instructions": f"Give {key}.", **overrides}
    return _GeneratedOption.model_validate(values)


def test_generate_help_options_stores_cleaned_options_in_order(use_fake_llm: FakeLLMClient) -> None:
    use_fake_llm.judge_responses[_GeneratedOptions] = _GeneratedOptions(
        options=[
            _option("Stress Marks", display="inline"),
            _option("none"),  # the app offers "off" itself
            _option("stress-marks"),  # duplicate key
            _option("ipa", instructions="  "),  # unusable: nothing to tell the annotator
            _option("kana", applies_to="logographs", display="inline"),
            _option("ISO 9"),
        ],
        default_key="stress marks",
    )

    options = generate_help_options("eng", "rus")

    assert [(o.key, o.display, o.is_default) for o in options] == [
        ("stress-marks", "inline", True),
        ("kana", "above", False),  # marks over Han characters aren't a thing
        ("iso-9", "above", False),
    ]
    assert list_help_options("eng", "rus") == options
    [(system_prompt, _)] = use_fake_llm.judge_calls_for(_GeneratedOptions)
    assert "native English speaker is learning Russian" in system_prompt


def test_generate_help_options_keeps_at_most_the_maximum(use_fake_llm: FakeLLMClient) -> None:
    use_fake_llm.judge_responses[_GeneratedOptions] = _GeneratedOptions(
        options=[_option(f"kind{n}") for n in range(MAX_OPTIONS + 3)]
    )

    assert len(generate_help_options("eng", "jpn")) == MAX_OPTIONS


def test_a_pair_with_no_useful_help_is_stored_as_generated(use_fake_llm: FakeLLMClient) -> None:
    generate_help_options("spa", "fra")  # the fake answers with no options

    assert list_help_options("spa", "fra") == []
    assert ensure_help_options("spa", "fra") == []
    assert len(use_fake_llm.judge_calls_for(_GeneratedOptions)) == 1


def test_ensure_help_options_waits_and_doesnt_retry_a_failure_at_once(use_fake_llm: FakeLLMClient) -> None:
    use_fake_llm.judge_responses[_GeneratedOptions] = LLMError("down")

    assert ensure_help_options("eng", "jpn") is None
    assert ensure_help_options("eng", "jpn") is None
    assert len(use_fake_llm.judge_calls_for(_GeneratedOptions)) == 1


def _with_choice(user: User, reading_help: str | None) -> User:
    return user.model_copy(update={"reading_help": reading_help})


def test_chosen_help_follows_the_learners_pick_then_the_pairs_default() -> None:
    user = make_user(target_lang="jpn")
    options = [make_help_option("kana", is_default=True), make_help_option("romaji")]

    assert chosen_help(_with_choice(user, None), options) == options[0]
    assert chosen_help(_with_choice(user, "romaji"), options) == options[1]
    assert chosen_help(_with_choice(user, "off"), options) is None
    assert chosen_help(_with_choice(user, "gone"), options) == options[0]  # an option that no longer exists


def test_chosen_help_is_off_for_a_pair_without_a_default() -> None:
    user = make_user()
    assert chosen_help(user, [make_help_option("ipa")]) is None
    assert chosen_help(user, []) is None
