from __future__ import annotations

import pytest

import app.conversation.replies as replies_module
from app.config import settings
from app.conversation.replies import open_conversation, resume_pending_replies, run_reply_job, schedule_reply
from app.conversation.review import _Review
from app.conversation.signals import ItemOutcomeEntry, TurnJudgement
from app.db.conversations import (
    add_message,
    claim_reply,
    create_conversation,
    fail_reply,
    get_conversation,
    get_messages,
    get_shown_item_ids,
)
from app.db.memory import get_state
from app.db.models import ReadingSpan
from app.llm.client import LLMError
from app.persona.memory import ConversationSyncResult
from app.readings.annotate import _Part, _PieceHelp, _PiecesHelp
from test.conftest import FakeLLMClient
from test.factories import make_item, make_japanese_help_options, make_milestone, make_persona, make_user


@pytest.fixture(autouse=True)
def _no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(replies_module, "_RETRY_DELAY_SECONDS", 0)


def _started(use_fake_llm: FakeLLMClient, opener: str = "Salut !") -> int:
    use_fake_llm.generate_response = (opener, "session-1")
    conversation = open_conversation(make_user(), make_persona())
    schedule_reply(conversation.id)
    return conversation.id


def test__opening_message_is_generated_reviewed_and_stored(use_fake_llm: FakeLLMClient) -> None:
    conversation_id = _started(use_fake_llm, "Salut ! Ça va ?")

    conversation = get_conversation(conversation_id)
    assert conversation is not None
    assert conversation.reply_status == "idle"
    assert conversation.claude_session_id == "session-1"
    assert [(m.role, m.text) for m in get_messages(conversation_id)] == [("assistant", "Salut ! Ça va ?")]
    system_prompt, session_id, kickoff = use_fake_llm.generate_calls[0]
    assert session_id is None
    assert "only in French" in system_prompt
    assert "first message" in kickoff
    assert len(use_fake_llm.judge_calls_for(_Review)) == 1


def test__opening_alone_does_not_count_its_items_as_introduced(use_fake_llm: FakeLLMClient) -> None:
    item = make_item(make_milestone())

    conversation_id = _started(use_fake_llm)

    assert get_conversation(conversation_id).target_item_ids == [item.id]  # type: ignore[union-attr]
    assert get_state(1, item.id) is None


def test__items_the_persona_actually_used_become_introduced_when_the_learner_replies(
    use_fake_llm: FakeLLMClient,
) -> None:
    milestone = make_milestone()
    used, skipped = make_item(milestone, "bonjour"), make_item(milestone, "merci")
    conversation_id = _started(use_fake_llm, "Bonjour !")  # uses "bonjour" verbatim; the judge sees no "merci"

    add_message(conversation_id, "user", "salut")
    schedule_reply(conversation_id)

    assert get_shown_item_ids(conversation_id) == {used.id}
    assert get_state(1, used.id) is not None
    assert get_state(1, skipped.id) is None
    judge_prompt = use_fake_llm.judge_calls_for(TurnJudgement)[0][1]
    speaker_list = judge_prompt.split("Second list")[0]
    assert "Bonjour !" in judge_prompt
    assert "merci" in speaker_list and "bonjour" not in speaker_list  # a verbatim match needs no judging
    reminder = use_fake_llm.generate_calls[-1][2]
    assert "work in when they fit naturally, one at a time" in reminder and "merci (" in reminder
    assert "leave natural openings for them to: bonjour." in reminder


def test__a_user_message_gets_a_reply_with_the_turn_reminder(use_fake_llm: FakeLLMClient) -> None:
    conversation_id = _started(use_fake_llm)
    use_fake_llm.generate_response = ("Très bien !", "session-1")

    add_message(conversation_id, "user", "ça va bien")
    schedule_reply(conversation_id)

    texts = [m.text for m in get_messages(conversation_id)]
    assert texts == ["Salut !", "ça va bien", "Très bien !"]
    _, session_id, sent = use_fake_llm.generate_calls[-1]
    assert session_id == "session-1"
    assert sent.startswith("<reminder>") and sent.endswith("ça va bien")
    assert "Write only in French" in sent
    assert get_conversation(conversation_id).reply_status == "idle"  # type: ignore[union-attr]


def test__several_quick_messages_are_answered_in_one_turn(use_fake_llm: FakeLLMClient) -> None:
    conversation_id = _started(use_fake_llm)
    add_message(conversation_id, "user", "salut")
    add_message(conversation_id, "user", "tu fais quoi ?")
    claim_reply(conversation_id)

    run_reply_job(conversation_id)

    assert len(use_fake_llm.generate_calls) == 2
    assert use_fake_llm.generate_calls[-1][2].endswith("salut\ntu fais quoi ?")
    assert [m.role for m in get_messages(conversation_id)] == ["assistant", "user", "user", "assistant"]


def test__a_message_sent_while_replying_is_answered_by_the_same_job(
    use_fake_llm: FakeLLMClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    conversation_id = _started(use_fake_llm)
    add_message(conversation_id, "user", "first")
    sent_during_generation = False

    def generate_and_receive_another(system_prompt: str, session_id: str | None, message: str) -> tuple[str, str]:
        nonlocal sent_during_generation
        if not sent_during_generation:
            sent_during_generation = True
            add_message(conversation_id, "user", "second")
            schedule_reply(conversation_id)  # what the route does - the running job must absorb it
        return f"re: {message.rsplit(chr(10), 1)[-1]}", "session-1"

    monkeypatch.setattr(use_fake_llm, "generate", generate_and_receive_another)
    schedule_reply(conversation_id)

    # "second" arrived while "re: first" was being generated, so it's stored before that reply
    assert [m.text for m in get_messages(conversation_id)] == ["Salut !", "first", "second", "re: first", "re: second"]
    assert get_conversation(conversation_id).reply_status == "idle"  # type: ignore[union-attr]


def test__the_review_rewrite_is_what_gets_stored(use_fake_llm: FakeLLMClient) -> None:
    use_fake_llm.judge_responses[_Review] = _Review(problems=["English"], rewritten_reply="Salut !")

    conversation_id = _started(use_fake_llm, "Hi! Salut means hello.")

    assert [m.text for m in get_messages(conversation_id)] == ["Salut !"]


def test__learner_outcomes_are_recorded_against_their_message(use_fake_llm: FakeLLMClient) -> None:
    item = make_item(make_milestone(), "bonjour")
    conversation_id = _started(use_fake_llm)
    use_fake_llm.judge_responses[TurnJudgement] = TurnJudgement(
        outcomes=[ItemOutcomeEntry(item_id=item.id, outcome="correct")]
    )

    add_message(conversation_id, "user", "bonjour !")
    schedule_reply(conversation_id)

    state = get_state(1, item.id)
    assert state is not None and state.reps == 1
    assessment_prompt = use_fake_llm.judge_calls_for(TurnJudgement)[0][1]
    assert "Salut !" in assessment_prompt  # the persona's message they were replying to


def test__a_flaky_generation_is_retried(use_fake_llm: FakeLLMClient, monkeypatch: pytest.MonkeyPatch) -> None:
    conversation_id = _started(use_fake_llm)
    attempts = 0

    def flaky(system_prompt: str, session_id: str | None, message: str) -> tuple[str, str]:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise LLMError("timed out")
        return "Coucou !", "session-1"

    monkeypatch.setattr(use_fake_llm, "generate", flaky)
    add_message(conversation_id, "user", "hello?")
    schedule_reply(conversation_id)

    assert attempts == 2
    assert get_messages(conversation_id)[-1].text == "Coucou !"


def test__a_persistent_failure_marks_the_conversation_failed_and_a_retry_recovers(
    use_fake_llm: FakeLLMClient,
) -> None:
    conversation_id = _started(use_fake_llm)
    use_fake_llm.generate_response = LLMError("down")
    add_message(conversation_id, "user", "hello?")

    schedule_reply(conversation_id)

    failed = get_conversation(conversation_id)
    assert failed is not None and failed.reply_status == "failed"
    assert failed.reply_error is not None and "down" in failed.reply_error
    assert [m.role for m in get_messages(conversation_id)] == ["assistant", "user"]  # nothing duplicated

    use_fake_llm.generate_response = ("Désolé, j'étais occupé !", "session-1")
    schedule_reply(conversation_id)

    assert get_conversation(conversation_id).reply_status == "idle"  # type: ignore[union-attr]
    assert get_messages(conversation_id)[-1].text == "Désolé, j'étais occupé !"


def test__a_failed_opening_leaves_no_message_and_can_be_retried(use_fake_llm: FakeLLMClient) -> None:
    use_fake_llm.generate_response = LLMError("down")
    conversation = open_conversation(make_user(), make_persona())
    schedule_reply(conversation.id)
    assert get_messages(conversation.id) == []
    assert get_conversation(conversation.id).reply_status == "failed"  # type: ignore[union-attr]

    use_fake_llm.generate_response = ("Salut !", "session-1")
    schedule_reply(conversation.id)

    assert [m.text for m in get_messages(conversation.id)] == ["Salut !"]


def test__resume_pending_replies_finishes_jobs_a_restart_interrupted(use_fake_llm: FakeLLMClient) -> None:
    conversation_id = _started(use_fake_llm)
    add_message(conversation_id, "user", "still there?")
    claim_reply(conversation_id)  # the previous process claimed it, then died

    assert resume_pending_replies() == 1
    assert get_messages(conversation_id)[-1].role == "assistant"


def test__proactive_conversations_open_with_the_ice_breaker(use_fake_llm: FakeLLMClient) -> None:
    conversation = open_conversation(make_user(), make_persona(), is_proactive=True)
    schedule_reply(conversation.id)

    assert "Break the ice yourself" in use_fake_llm.generate_calls[0][2]


def _chat(conversation_id: int, texts: list[str]) -> None:
    for text in texts:
        add_message(conversation_id, "user", text)
        schedule_reply(conversation_id)


def test__a_conversation_gets_more_items_once_the_current_ones_are_covered_and_practiced(
    use_fake_llm: FakeLLMClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "new_items_per_session", 1)
    milestone = make_milestone()
    first, second = make_item(milestone, "bonjour"), make_item(milestone, "merci")
    conversation_id = _started(use_fake_llm, "Bonjour !")

    _chat(conversation_id, ["salut", "ça va"])
    assert get_conversation(conversation_id).target_item_ids == [first.id]  # type: ignore[union-attr]

    _chat(conversation_id, ["et toi ?"])  # third learner message: enough time with the first item

    assert get_conversation(conversation_id).target_item_ids == [first.id, second.id]  # type: ignore[union-attr]
    reminder = use_fake_llm.generate_calls[-1][2]
    assert "merci (hello, the default greeting)" in reminder  # a new item arrives with its private notes


def test__a_conversation_that_never_had_items_picks_some_up(use_fake_llm: FakeLLMClient) -> None:
    conversation_id = _started(use_fake_llm)  # no curriculum content existed when it opened
    item = make_item(make_milestone(), "bonjour")

    _chat(conversation_id, ["salut"])

    assert get_conversation(conversation_id).target_item_ids == [item.id]  # type: ignore[union-attr]


def test__a_job_stops_quietly_if_the_conversation_is_no_longer_pending(use_fake_llm: FakeLLMClient) -> None:
    conversation_id = _started(use_fake_llm)
    add_message(conversation_id, "user", "hello?")
    fail_reply(conversation_id, "someone else's job failed it")

    run_reply_job(conversation_id)  # a stale job: must neither reply nor overwrite the status

    assert [m.role for m in get_messages(conversation_id)] == ["assistant", "user"]
    assert get_conversation(conversation_id).reply_error == "someone else's job failed it"  # type: ignore[union-attr]


def test__opening_tells_the_persona_how_long_since_they_last_talked(use_fake_llm: FakeLLMClient) -> None:
    user, persona = make_user(), make_persona()
    earlier = create_conversation(user.id, persona.id, "travel", [])
    add_message(earlier.id, "assistant", "À plus !")  # the last message is just now, even if it started long ago
    use_fake_llm.judge_responses[ConversationSyncResult] = ConversationSyncResult(relationship_summary="Nice.")

    conversation = open_conversation(user, persona)
    schedule_reply(conversation.id)

    assert "The last time you talked with them was just now" in use_fake_llm.generate_calls[0][0]


def test__a_subject_change_is_stored_and_the_persona_told_to_follow_it(use_fake_llm: FakeLLMClient) -> None:
    conversation_id = _started(use_fake_llm)
    opening_topic = get_conversation(conversation_id).topic  # type: ignore[union-attr]
    use_fake_llm.judge_responses[TurnJudgement] = TurnJudgement(topic="history")

    add_message(conversation_id, "user", "je préfère parler d'histoire")
    schedule_reply(conversation_id)

    assert get_conversation(conversation_id).topic == "history"  # type: ignore[union-attr]
    assert f"Current subject: {opening_topic}" in use_fake_llm.judge_calls_for(TurnJudgement)[0][1]
    reminder = use_fake_llm.generate_calls[-1][2]
    assert "moved the conversation to history: go with it" in reminder


def test__persona_messages_get_reading_help_after_they_are_delivered(use_fake_llm: FakeLLMClient) -> None:
    use_fake_llm.generate_response = ("音楽、好き?", "session-1")
    use_fake_llm.judge_responses[_PiecesHelp] = _PiecesHelp(
        pieces=[
            _PieceHelp(number=1, parts=[_Part(text="音楽", reading="おんがく")]),
            _PieceHelp(number=2, parts=[_Part(text="好", reading="す")]),
        ]
    )
    make_japanese_help_options()
    conversation = open_conversation(make_user(target_lang="jpn"), make_persona(target_lang="jpn"))

    schedule_reply(conversation.id)

    [opener] = get_messages(conversation.id, "kana")
    assert opener.text == "音楽、好き?"
    assert opener.readings == [
        ReadingSpan(text="音楽", reading="おんがく"),
        ReadingSpan(text="、"),
        ReadingSpan(text="好", reading="す"),
        ReadingSpan(text="き?"),
    ]
