from __future__ import annotations

from app.conversation.signals import (
    ItemOutcomeEntry,
    SpeakerCheck,
    TurnAssessment,
    TurnJudgement,
    appears_in,
    apply_outcomes,
    assess_turn,
    record_exposures,
)
from app.db.conversations import add_message, create_conversation, get_judged_item_ids, get_shown_item_ids
from app.db.memory import get_state
from app.db.models import SkillItem, User
from app.llm.client import LLMError
from test.conftest import FakeLLMClient
from test.factories import make_item, make_milestone, make_persona, make_user


def _assess(
    llm: FakeLLMClient,
    user: User,
    *,
    unshown: list[SkillItem] | None = None,
    unjudged: list[SkillItem] | None = None,
    previous_message: str | None = "Salut !",
    message: str = "bonjour",
    level: str = "A1",
    topic: str = "food",
) -> TurnAssessment:
    return assess_turn(
        llm,
        user,
        level,
        topic=topic,
        unshown=unshown or [],
        unjudged=unjudged or [],
        previous_message=previous_message,
        message=message,
    )


def test__assess_turn_reports_a_new_subject(fake_llm: FakeLLMClient) -> None:
    fake_llm.judge_responses[TurnJudgement] = TurnJudgement(topic="  Japanese   History ")

    assessment = _assess(fake_llm, make_user(), topic="music")

    assert assessment.new_topic == "japanese history"
    assert "Current subject: music" in fake_llm.judge_calls_for(TurnJudgement)[0][1]


def test__assess_turn_reports_no_new_subject_when_it_is_unchanged_or_missing(fake_llm: FakeLLMClient) -> None:
    user = make_user()
    fake_llm.judge_responses[TurnJudgement] = TurnJudgement(topic="Music")
    assert _assess(fake_llm, user, topic="music").new_topic is None

    fake_llm.judge_responses[TurnJudgement] = TurnJudgement()
    assert _assess(fake_llm, user, topic="music").new_topic is None


def test__assess_turn_counts_a_verbatim_use_as_shown_without_asking_the_judge_about_it(fake_llm: FakeLLMClient) -> None:
    item = make_item(make_milestone(), "ça va")

    assessment = _assess(fake_llm, make_user(), unshown=[item], previous_message="Salut, ÇA VA ?")

    assert assessment.shown_item_ids == [item.id]
    speaker_list = fake_llm.judge_calls_for(TurnJudgement)[0][1].split("Second list")[0]
    assert "ça va" not in speaker_list


def test__assess_turn_asks_the_judge_about_patterns_and_learner_use(fake_llm: FakeLLMClient) -> None:
    milestone = make_milestone()
    pattern = make_item(milestone, "je voudrais un café", "polite request with voudrais", item_type="grammar")
    used = make_item(milestone, "bonjour")
    fake_llm.judge_responses[TurnJudgement] = TurnJudgement(
        speaker_checks=[SpeakerCheck(item_id=pattern.id, used=True)],
        outcomes=[ItemOutcomeEntry(item_id=used.id, outcome="correct")],
    )

    assessment = _assess(
        fake_llm, make_user(), unshown=[pattern], unjudged=[used], previous_message="Je voudrais un thé, et toi ?"
    )

    assert assessment.shown_item_ids == [pattern.id]
    assert assessment.outcomes == [ItemOutcomeEntry(item_id=used.id, outcome="correct")]


def test__assess_turn_gives_the_judge_both_lists_notes_and_both_messages(fake_llm: FakeLLMClient) -> None:
    milestone = make_milestone()
    to_spot, to_judge = make_item(milestone, "à plus", "see you, casual"), make_item(milestone, "bonjour", "hello")

    _assess(
        fake_llm,
        make_user(),
        unshown=[to_spot],
        unjudged=[to_judge],
        previous_message="Salut, ça va ?",
        message="bonjour !",
        level="A2",
    )

    system_prompt, user_prompt = fake_llm.judge_calls_for(TurnJudgement)[0]
    assert "French" in system_prompt and "English speaker" in system_prompt and "A2" in system_prompt
    speaker_list, learner_list = user_prompt.split("Second list")
    assert f"id {to_spot.id}: à plus  (see you, casual)" in speaker_list
    assert f"id {to_judge.id}: bonjour  (hello)" in learner_list
    assert "Salut, ça va ?" in user_prompt and "bonjour !" in user_prompt


def test__assess_turn_drops_ids_outside_each_list_negative_checks_and_duplicates(fake_llm: FakeLLMClient) -> None:
    milestone = make_milestone()
    spotted, missed, judged = (
        make_item(milestone, "à plus"),
        make_item(milestone, "à demain"),
        make_item(milestone, "x"),
    )
    fake_llm.judge_responses[TurnJudgement] = TurnJudgement(
        speaker_checks=[
            SpeakerCheck(item_id=spotted.id, used=True),
            SpeakerCheck(item_id=missed.id, used=False),
            SpeakerCheck(item_id=judged.id, used=True),
            SpeakerCheck(item_id=9999, used=True),
        ],
        outcomes=[
            ItemOutcomeEntry(item_id=judged.id, outcome="correct"),
            ItemOutcomeEntry(item_id=judged.id, outcome="incorrect"),
            ItemOutcomeEntry(item_id=spotted.id, outcome="correct"),
        ],
    )

    assessment = _assess(fake_llm, make_user(), unshown=[spotted, missed], unjudged=[judged])

    assert assessment.shown_item_ids == [spotted.id]
    assert assessment.outcomes == [ItemOutcomeEntry(item_id=judged.id, outcome="correct")]


def test__assess_turn_keeps_only_verbatim_matches_when_the_judge_fails(fake_llm: FakeLLMClient) -> None:
    milestone = make_milestone()
    literal, other = make_item(milestone, "salut"), make_item(milestone, "à plus")
    fake_llm.judge_responses[TurnJudgement] = LLMError("timed out")

    assessment = _assess(fake_llm, make_user(), unshown=[literal, other], unjudged=[other])

    assert assessment == TurnAssessment(shown_item_ids=[literal.id])  # and no subject change


def test__appears_in_ignores_spacing_and_punctuation_in_unspaced_scripts() -> None:
    assert appears_in("すみません、もう一度お願いします", "すみません、もう一度 お願いします。しごとは?")
    assert not appears_in("ゆっくり話してください", "ゆっくり書きますね")


def test__appears_in_matches_whole_words_in_spaced_scripts() -> None:
    assert appears_in("merci", "Merci beaucoup !")
    assert not appears_in("si", "moi aussi")
    assert not appears_in("bonjour", "bonjours")


def _conversation_id(user_id: int) -> int:
    return create_conversation(user_id, make_persona().id, "travel", []).id


def test__record_exposures_marks_the_items_shown_and_introduces_them_once() -> None:
    user = make_user()
    milestone = make_milestone()
    seen_before, new = make_item(milestone, "a"), make_item(milestone, "b")
    conversation_id = _conversation_id(user.id)
    used = add_message(conversation_id, "user", "a")
    apply_outcomes(user.id, used.id, [ItemOutcomeEntry(item_id=seen_before.id, outcome="correct")])

    record_exposures(user.id, add_message(conversation_id, "assistant", "a b").id, [seen_before, new])

    assert get_shown_item_ids(conversation_id) == {seen_before.id, new.id}
    assert get_state(user.id, seen_before.id).reps == 1  # type: ignore[union-attr]  # progress untouched
    new_state = get_state(user.id, new.id)
    assert new_state is not None and new_state.reps == 0


def test__apply_outcomes_records_the_event_and_reviews_a_never_seen_item() -> None:
    user = make_user()
    item = make_item(make_milestone())
    conversation_id = _conversation_id(user.id)
    message = add_message(conversation_id, "user", "bonjour")

    apply_outcomes(user.id, message.id, [ItemOutcomeEntry(item_id=item.id, outcome="correct")])

    state = get_state(user.id, item.id)
    assert state is not None
    assert (state.reps, state.lapses) == (1, 0)
    assert get_judged_item_ids(conversation_id) == {item.id}


def test__apply_outcomes_counts_incorrect_and_avoided_as_lapses() -> None:
    user = make_user()
    milestone = make_milestone()
    wrong, dodged, shaky = make_item(milestone, "a"), make_item(milestone, "b"), make_item(milestone, "c")

    apply_outcomes(
        user.id,
        add_message(_conversation_id(user.id), "user", "...").id,
        [
            ItemOutcomeEntry(item_id=wrong.id, outcome="incorrect"),
            ItemOutcomeEntry(item_id=dodged.id, outcome="avoided"),
            ItemOutcomeEntry(item_id=shaky.id, outcome="hesitant"),
        ],
    )

    assert get_state(user.id, wrong.id).lapses == 1  # type: ignore[union-attr]
    assert get_state(user.id, dodged.id).lapses == 1  # type: ignore[union-attr]
    assert get_state(user.id, shaky.id).lapses == 0  # type: ignore[union-attr]
