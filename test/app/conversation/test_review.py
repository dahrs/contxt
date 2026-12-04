from __future__ import annotations

from app.conversation.review import _Review, review_reply
from app.llm.client import LLMError
from test.conftest import FakeLLMClient
from test.factories import make_persona, make_user


def test__review_reply_keeps_a_draft_with_no_problems(fake_llm: FakeLLMClient) -> None:
    draft = "Salut ! Tu as passé un bon week-end ?"

    assert review_reply(fake_llm, make_persona(), make_user(), "A1", draft) == draft


def test__review_reply_uses_the_rewrite_when_problems_are_found(fake_llm: FakeLLMClient) -> None:
    fake_llm.judge_responses[_Review] = _Review(
        problems=["explains grammar in English"], rewritten_reply="Salut ! Ça va ?"
    )

    reply = review_reply(fake_llm, make_persona(), make_user(), "A1", "Hi! In French we say 'ça va'...")

    assert reply == "Salut ! Ça va ?"


def test__review_reply_ignores_a_rewrite_without_listed_problems(fake_llm: FakeLLMClient) -> None:
    fake_llm.judge_responses[_Review] = _Review(problems=[], rewritten_reply="something else")

    assert review_reply(fake_llm, make_persona(), make_user(), "A1", "Salut !") == "Salut !"


def test__review_reply_prompt_states_the_language_pair_and_level(fake_llm: FakeLLMClient) -> None:
    review_reply(fake_llm, make_persona(name="Camille"), make_user(native_lang="eng", target_lang="fra"), "A2", "x")

    system_prompt, user_prompt = fake_llm.judge_calls_for(_Review)[0]
    assert "Every word is French" in system_prompt
    assert "nothing in English" in system_prompt
    assert "A2" in system_prompt
    assert "Camille" in system_prompt
    assert user_prompt.endswith("x")


def test__review_reply_skips_the_beginner_teacher(fake_llm: FakeLLMClient) -> None:
    draft = "In French, 'bonjour' means hello. Try it!"

    assert review_reply(fake_llm, make_persona(is_beginner_teacher=True), make_user(), "A1", draft) == draft
    assert fake_llm.judge_calls == []


def test__review_reply_falls_back_to_the_draft_when_the_review_fails(fake_llm: FakeLLMClient) -> None:
    fake_llm.judge_responses[_Review] = LLMError("timed out")

    assert review_reply(fake_llm, make_persona(), make_user(), "A1", "Salut !") == "Salut !"
