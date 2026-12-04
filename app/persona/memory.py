from __future__ import annotations

from pydantic import BaseModel

from app.config import settings
from app.db.conversations import get_messages_with_persona_after
from app.db.engagement import add_engagement_topic
from app.db.models import EngagementValence, Persona, User
from app.db.persona_memory import get_memory, upsert_memory
from app.db.personas import add_persona_interest, remove_persona_interest, update_persona_character
from app.db.users import get_interests, set_interests
from app.llm.client import LLMClient, LLMError
from app.logging import get_logger

log = get_logger(__name__)

_SYNC_TIMEOUT_SECONDS = 180
# A positive engagement topic is a directly observed signal, so it gets picked as a headline topic more often.
_ENGAGEMENT_INTEREST_BUMP = 0.5


class CharacterUpdates(BaseModel):
    """Changes the persona committed to about themself - applied to their shared character sheet."""

    interests_added: list[str] = []
    interests_removed: list[str] = []
    daily_routine: str | None = None
    background: str | None = None


class EngagementTopicUpdate(BaseModel):
    topic: str
    valence: EngagementValence
    follow_up_note: str


class ConversationSyncResult(BaseModel):
    relationship_summary: str
    character_updates: CharacterUpdates = CharacterUpdates()
    engagement_topics: list[EngagementTopicUpdate] = []


def _build_sync_prompt(persona: Persona, user: User, previous_summary: str, transcript: str) -> tuple[str, str]:
    system_prompt = (
        f"You are {persona.name}, {persona.age}, from {persona.origin}. Personality: "
        f"{persona.psychological_profile} Your interests: {', '.join(persona.interests) or 'none'}. Your daily "
        f"routine: {persona.daily_routine} After talking with {user.display_name}, you do three things.\n"
        f"(1) relationship_summary: rewrite your private memory of {user.display_name} in plain prose - what you "
        "told them about yourself (so you stay consistent), what they told you about themselves, and your own "
        f"honest, personality-driven feelings about them. Under {settings.relationship_summary_max_words} words: "
        "memory is lossy, so let the least important older details fade.\n"
        "(2) character_updates: only changes YOU explicitly committed to about yourself in this conversation - "
        "taking up or dropping an interest, or a real change to your routine or life. Never things they did, and "
        "never things you merely discussed. For daily_routine/background, give the complete updated text, or "
        "null if unchanged.\n"
        f"(3) engagement_topics: up to 3 specific subjects (e.g. 'training for a half-marathon', not 'sport') that "
        f"{user.display_name} engaged with noticeably more than the rest - longer, more animated replies, asking "
        "questions back, volunteering detail. Only what you actually saw in this transcript. For each: valence "
        "positive (enjoys, proud of, excited about) or negative (stressful, upsetting), and follow_up_note - for a "
        "positive subject, an angle not explored yet worth asking about next time; for a negative one, a nearby "
        "safe opening that lets them bring it up again themselves. Empty if nothing stood out."
    )
    user_prompt = (
        f"Your current memory of {user.display_name}: {previous_summary or '(you have not met them before)'}\n\n"
        f"New messages to fold in:\n{transcript}"
    )
    return system_prompt, user_prompt


def _apply_character_updates(persona: Persona, updates: CharacterUpdates) -> None:
    for topic in updates.interests_added:
        add_persona_interest(persona.id, topic)
    for topic in updates.interests_removed:
        remove_persona_interest(persona.id, topic)
    update_persona_character(persona.id, daily_routine=updates.daily_routine, background=updates.background)
    if updates != CharacterUpdates():
        log.info("persona %s (%s) character sheet updated: %s", persona.id, persona.name, updates)


def _apply_engagement_topics(user: User, topics: list[EngagementTopicUpdate]) -> None:
    """Records every topic for a future conversation, and bumps the interest weight of positive ones
    (never negative ones - those only get a quiet opening, never the headline)."""
    if not topics:
        return
    positive = [t.topic for t in topics if t.valence == "positive"]
    if positive:
        interests = get_interests(user.id)
        for name in positive:
            interests[name] = interests.get(name, 1.0) + _ENGAGEMENT_INTEREST_BUMP
        set_interests(user.id, interests)
    for update in topics:
        add_engagement_topic(user.id, update.topic, update.valence, update.follow_up_note)
    log.info("user %s engagement topics recorded: %s", user.id, [t.topic for t in topics])


def sync_after_conversation(llm: LLMClient, user: User, persona: Persona) -> str:
    """Folds this user's messages with `persona` since the last sync into the persona's memory of them,
    applying any character changes and engagement topics, and returns the current relationship summary.
    Never raises LLMError: a failed sync is logged and the previous summary is kept (retried next time)."""
    memory = get_memory(user.id, persona.id)
    new_messages = get_messages_with_persona_after(user.id, persona.id, memory.last_summarized_message_id or 0)
    if not new_messages:
        return memory.summary

    transcript = "\n".join(
        f"{user.display_name if m.role == 'user' else persona.name + ' (you)'}: {m.text}" for m in new_messages
    )
    system_prompt, user_prompt = _build_sync_prompt(persona, user, memory.summary, transcript)
    try:
        result = llm.judge(system_prompt, user_prompt, ConversationSyncResult, timeout_seconds=_SYNC_TIMEOUT_SECONDS)
    except LLMError as exc:
        log.warning("memory sync for user %s / persona %s failed, keeping prior memory: %s", user.id, persona.id, exc)
        return memory.summary

    _apply_character_updates(persona, result.character_updates)
    _apply_engagement_topics(user, result.engagement_topics)
    upsert_memory(user.id, persona.id, result.relationship_summary, last_summarized_message_id=new_messages[-1].id)
    return result.relationship_summary
