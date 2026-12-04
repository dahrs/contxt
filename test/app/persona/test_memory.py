from __future__ import annotations

from app.db.conversations import add_message, create_conversation
from app.db.engagement import get_unsurfaced_engagement_topics
from app.db.models import Persona, User
from app.db.persona_memory import get_memory, upsert_memory
from app.db.personas import get_persona
from app.db.users import get_interests, set_interests
from app.llm.client import LLMError
from app.persona.memory import CharacterUpdates, ConversationSyncResult, EngagementTopicUpdate, sync_after_conversation
from test.conftest import FakeLLMClient
from test.factories import make_persona, make_user


def _chat(*lines: tuple[str, str]) -> tuple[User, Persona]:
    user = make_user()
    persona = make_persona(name="Camille", interests=["cooking"])
    conversation = create_conversation(user.id, persona.id, "travel", [])
    for role, text in lines:
        add_message(conversation.id, "user" if role == "user" else "assistant", text)
    return user, persona


def test__sync_is_a_noop_without_new_messages(fake_llm: FakeLLMClient) -> None:
    user, persona = _chat()
    upsert_memory(user.id, persona.id, "old summary", last_summarized_message_id=0)

    assert sync_after_conversation(fake_llm, user, persona) == "old summary"
    assert fake_llm.judge_calls == []


def test__sync_folds_new_messages_in_and_advances_the_watermark(fake_llm: FakeLLMClient) -> None:
    user, persona = _chat(("user", "I'm a software engineer"), ("assistant", "neat!"))
    fake_llm.judge_responses[ConversationSyncResult] = ConversationSyncResult(relationship_summary="An engineer.")

    summary = sync_after_conversation(fake_llm, user, persona)

    assert summary == "An engineer."
    memory = get_memory(user.id, persona.id)
    assert (memory.summary, memory.last_summarized_message_id) == ("An engineer.", 2)
    assert sync_after_conversation(fake_llm, user, persona) == "An engineer."
    assert len(fake_llm.judge_calls) == 1


def test__sync_transcript_names_both_speakers_and_the_prompt_caps_length(fake_llm: FakeLLMClient) -> None:
    user, persona = _chat(("user", "hi"), ("assistant", "salut"))
    fake_llm.judge_responses[ConversationSyncResult] = ConversationSyncResult(relationship_summary="s")

    sync_after_conversation(fake_llm, user, persona)

    system_prompt, user_prompt = fake_llm.judge_calls_for(ConversationSyncResult)[0]
    assert "Alice: hi" in user_prompt
    assert "Camille (you): salut" in user_prompt
    assert "words" in system_prompt


def test__sync_keeps_the_prior_summary_when_the_llm_fails(fake_llm: FakeLLMClient) -> None:
    user, persona = _chat(("user", "hi"))
    upsert_memory(user.id, persona.id, "prior summary", last_summarized_message_id=0)
    fake_llm.judge_responses[ConversationSyncResult] = LLMError("timed out")

    assert sync_after_conversation(fake_llm, user, persona) == "prior summary"
    assert get_memory(user.id, persona.id).last_summarized_message_id == 0  # retried next time


def test__sync_applies_character_commitments_to_the_persona(fake_llm: FakeLLMClient) -> None:
    user, persona = _chat(("user", "do you still cook?"))
    fake_llm.judge_responses[ConversationSyncResult] = ConversationSyncResult(
        relationship_summary="s",
        character_updates=CharacterUpdates(
            interests_added=["painting"], interests_removed=["cooking"], daily_routine="up at 6am now"
        ),
    )

    sync_after_conversation(fake_llm, user, persona)

    updated = get_persona(persona.id)
    assert updated is not None
    assert updated.interests == ["painting"]
    assert updated.daily_routine == "up at 6am now"
    assert updated.background == persona.background


def test__sync_records_engagement_topics_and_bumps_only_positive_interests(fake_llm: FakeLLMClient) -> None:
    user, persona = _chat(("user", "I ran my first half-marathon!"))
    set_interests(user.id, {"running": 1.0})
    fake_llm.judge_responses[ConversationSyncResult] = ConversationSyncResult(
        relationship_summary="s",
        engagement_topics=[
            EngagementTopicUpdate(topic="running", valence="positive", follow_up_note="ask about the next race"),
            EngagementTopicUpdate(topic="job stress", valence="negative", follow_up_note="ask how work is"),
        ],
    )

    sync_after_conversation(fake_llm, user, persona)

    assert get_interests(user.id) == {"running": 1.5}
    recorded = {(t.topic, t.valence) for t in get_unsurfaced_engagement_topics(user.id, 10)}
    assert recorded == {("running", "positive"), ("job stress", "negative")}


def test__sync_leaves_interests_alone_without_positive_topics(fake_llm: FakeLLMClient) -> None:
    user, persona = _chat(("user", "work is awful"))
    before = get_interests(user.id)
    fake_llm.judge_responses[ConversationSyncResult] = ConversationSyncResult(
        relationship_summary="s",
        engagement_topics=[EngagementTopicUpdate(topic="job stress", valence="negative", follow_up_note="n")],
    )

    sync_after_conversation(fake_llm, user, persona)

    assert get_interests(user.id) == before
