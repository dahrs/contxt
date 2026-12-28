from __future__ import annotations

from app.conversation.correction import _Verdict, check_message
from app.db.models import User
from test.conftest import FakeLLMClient
from test.factories import make_user


def _check(fake: FakeLLMClient, user: User, message: str, corrected: str) -> str:
    fake.judge_responses[_Verdict] = _Verdict(kind="fix", corrected=corrected, explanation="...")
    result = check_message(fake, user, "A1", previous_message=None, message=message, earlier_notes=[], tracked=[])
    return result.correction.kind


def test__a_correction_that_changes_only_spacing_or_punctuation_is_dropped(fake_llm: FakeLLMClient) -> None:
    user = make_user()

    assert (
        _check(
            fake_llm, user, "Je ne connais pas. C'est quoi la recette?", "Je ne connais pas. C'est quoi la recette ?"
        )
        == "none"
    )
    assert _check(fake_llm, user, "je ne cuisine", "Je ne cuisine pas.") == "fix"


def test__under_strict_strictness_punctuation_counts(fake_llm: FakeLLMClient) -> None:
    user = make_user().model_copy(update={"strictness": "strict"})

    assert _check(fake_llm, user, "C'est quoi la recette", "C'est quoi la recette ?") == "fix"
    assert _check(fake_llm, user, "C'est quoi", "c'est   quoi") == "none"


def test__the_corrector_is_told_to_doubt_and_stay_consistent(fake_llm: FakeLLMClient) -> None:
    _check(fake_llm, make_user(), "salut", "Salut !")

    [(system, _)] = fake_llm.judge_calls_for(_Verdict)
    assert "if it's acceptable, even if not how you'd put it, it's none" in system
    assert "never contradict it" in system
