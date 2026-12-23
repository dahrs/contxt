from __future__ import annotations

import random
from datetime import datetime
from zoneinfo import ZoneInfo

from app.db.conversations import (
    get_most_recent_persona_id,
    get_persona_engagement_token_counts,
    get_personas_awaiting_reply,
    get_thread_activity,
    list_conversations,
)
from app.db.models import Persona, User
from app.db.personas import get_beginner_teacher_persona, get_persona, list_personas
from app.persona.candidate_interests import sensitive_topics

_PROACTIVE_CANDIDATE_COUNT = 4


def is_first_conversation(user: User) -> bool:
    """In the pair they're on: each pair starts afresh (a complete beginner's first conversation in it
    goes to the teacher)."""
    return len(list_conversations(user.id, (user.native_lang, user.target_lang))) == 0


def select_persona(user: User) -> Persona:
    """A complete beginner's very first conversation goes to the dedicated beginner-teacher
    persona; every other conversation (including a former beginner's second one onward) draws
    from the regular roster, avoiding whichever persona was used most recently for variety."""
    if user.proficiency == "complete_beginner" and is_first_conversation(user):
        beginner_teacher = get_beginner_teacher_persona(user.target_lang)
        if beginner_teacher is not None:
            return beginner_teacher

    roster = list_personas(user.target_lang)
    if not roster:
        raise LookupError(f"no personas exist yet for target_lang={user.target_lang!r}")

    # Someone new first; once they've talked with everyone, whoever they've talked with least recently.
    last_activity = get_thread_activity(user.id, user.native_lang)
    strangers = [p for p in roster if p.id not in last_activity]
    if strangers:
        return random.choice(strangers)
    most_recent_id = get_most_recent_persona_id(user.id)
    candidates = [p for p in roster if p.id != most_recent_id] or roster
    return min(candidates, key=lambda p: last_activity[p.id])


def shared_interest(persona: Persona, user_interests: dict[str, float]) -> tuple[str, bool]:
    """(topic, True) for a genuinely shared interest (the user's highest-weighted one this
    persona also has), or (topic, False) falling back to the user's top interest when there's no
    overlap - the bool tells the prompt builder which framing to use. Political/religious topics
    are excluded even if coincidentally shared - that's exactly what a persona shouldn't volunteer
    as small talk per the taboo-handling guardrail."""
    sensitive = sensitive_topics()
    safe_user_interests = {topic: weight for topic, weight in user_interests.items() if topic not in sensitive}
    if not safe_user_interests:
        raise ValueError("cannot compute a shared interest with no non-sensitive user interests configured")
    overlap = [topic for topic in persona.interests if topic in safe_user_interests]
    if overlap:
        best = max(overlap, key=lambda topic: safe_user_interests[topic])
        return best, True
    top_user_interest = max(safe_user_interests, key=lambda topic: safe_user_interests[topic])
    return top_user_interest, False


def is_free_now(persona: Persona) -> bool:
    return datetime.now(ZoneInfo(persona.timezone)).hour in persona.free_hours


def select_proactive_persona(user: User) -> Persona | None:
    """Among the (up to) 4 personas the user has talked to the most - measured in the user's own
    words, never the persona's, and never counting the beginner-teacher (see
    get_persona_engagement_token_counts) - pick one at random from whichever are free right now.
    A persona whose last message the learner hasn't answered yet doesn't write again.
    None means nothing eligible this hour: no engagement history yet, or none of the top 4 happen
    to be free or able to write - all expected, not errors."""
    awaiting_reply = get_personas_awaiting_reply(user.id)
    counts = {
        persona_id: count
        for persona_id, count in get_persona_engagement_token_counts(user.id).items()
        if persona_id not in awaiting_reply
    }
    if not counts:
        return None
    top_ids = sorted(counts, key=lambda persona_id: counts[persona_id], reverse=True)[:_PROACTIVE_CANDIDATE_COUNT]
    candidates = [get_persona(persona_id) for persona_id in top_ids]
    free_candidates = [p for p in candidates if p is not None and is_free_now(p)]
    if not free_candidates:
        return None
    return random.choice(free_candidates)
