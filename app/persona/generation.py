from __future__ import annotations

from pydantic import BaseModel

from app.db.personas import create_persona, get_beginner_teacher_persona, list_personas
from app.languages import language_name
from app.llm import get_llm_client
from app.persona.candidate_interests import non_sensitive_topics

REGULAR_ROSTER_SIZE = 20
_PERSONAS_PER_BATCH = 5
_GENERATION_TIMEOUT_SECONDS = 600


class _GeneratedPersona(BaseModel):
    name: str
    origin: str
    age: int
    background: str
    physical_description: str
    psychological_profile: str
    social_habits: str
    explanation_style: str
    teaching_philosophy: str
    correction_style: str
    preferred_medium: str
    vocabulary_strictness: str
    cultural_depth: str
    timezone: str
    daily_routine: str
    free_hours: list[int]
    interests: list[str]


class _GeneratedPersonas(BaseModel):
    personas: list[_GeneratedPersona]


_FIELD_GUIDE = (
    "Each persona needs: name; origin (city/region and country); age (plausible for their life); background "
    "(2-3 sentences of life story); physical_description (1-2 sentences); psychological_profile (personality, "
    "including how opinionated they are - some hold strong views, none are abusive); social_habits (1-2 "
    "sentences); explanation_style (how they explain things and argue a point in everyday conversation - "
    "examples, metaphors, stories, bluntness); teaching_philosophy (their patience and pacing with someone still "
    "learning their language); correction_style (how they react when the other person gets something wrong - "
    "from barely-there recasting, to a blunt correction, to playful teasing for the extroverted ones); "
    "preferred_medium (what they love to share - songs, films, recipes, anecdotes, photos of their city...); "
    "vocabulary_strictness (from strict - sticks close to what the learner knows - to loose - talks naturally "
    "and stretches them); cultural_depth (from deep - weaves in culture and history - to light); timezone (a "
    "real IANA zone name for where they live, e.g. 'Asia/Tokyo'); daily_routine (2-4 sentences: wake time, "
    "work or school hours, social time, sleep, how weekends differ); free_hours (2-4 integer hours 0-23, their "
    "local time, when they'd be relaxed enough to text someone first, consistent with daily_routine); "
    "interests (2-4 short topic tags)."
)


def _regular_batch_prompt(target_lang: str, count: int, culture_specific: bool) -> tuple[str, str]:
    target = language_name(target_lang)
    flavor = (
        f"Each persona lives in a specific place where {target} is spoken natively, with locally grounded detail."
        if culture_specific
        else f"Each persona speaks {target} fluently but comes from anywhere in the world - an expat, a heritage "
        "speaker, someone who lived abroad for years."
    )
    system_prompt = (
        f"You create believable people for a conversation app where learners of {target} chat by text with "
        f"fluent speakers. They are ordinary people with lives of their own, not teachers. {flavor} "
        f"{_FIELD_GUIDE} Give the batch real variety in age, personality, correction_style, preferred_medium, "
        "vocabulary_strictness, cultural_depth and daily rhythm. Pick interests mostly from this pool: "
        f"{', '.join(non_sensitive_topics())} - one or two can be something specific to the persona's own life."
    )
    return system_prompt, f"Create exactly {count} distinct personas."


def _beginner_teacher_prompt(target_lang: str) -> tuple[str, str]:
    target = language_name(target_lang)
    system_prompt = (
        f"You create one believable person for a conversation app where learners of {target} chat by text with "
        f"fluent speakers. This one is the exception: the patient tutor-type friend a complete beginner can ask "
        f"for explanations, who is comfortable explaining things in the learner's own language. {_FIELD_GUIDE} "
        "This persona's teaching_philosophy should be patient and structured (single words, then short phrases, "
        "then simple patterns, then full sentences - never assuming more than the learner has shown), "
        "correction_style gentle, vocabulary_strictness strict, and cultural_depth light at first."
    )
    return system_prompt, "Create exactly 1 persona."


def _generate_and_store(target_lang: str, system_prompt: str, user_prompt: str, is_beginner_teacher: bool) -> int:
    batch = get_llm_client().judge(
        system_prompt, user_prompt, _GeneratedPersonas, timeout_seconds=_GENERATION_TIMEOUT_SECONDS, effort="medium"
    )
    for p in batch.personas:
        create_persona(
            target_lang=target_lang,
            name=p.name,
            origin=p.origin,
            age=p.age,
            background=p.background,
            physical_description=p.physical_description,
            psychological_profile=p.psychological_profile,
            social_habits=p.social_habits,
            explanation_style=p.explanation_style,
            teaching_philosophy=p.teaching_philosophy,
            correction_style=p.correction_style,
            preferred_medium=p.preferred_medium,
            vocabulary_strictness=p.vocabulary_strictness,
            cultural_depth=p.cultural_depth,
            timezone=p.timezone,
            daily_routine=p.daily_routine,
            free_hours=p.free_hours,
            interests=p.interests,
            is_beginner_teacher=is_beginner_teacher,
        )
    return len(batch.personas)


def fill_persona_roster(target_lang: str) -> int:
    """Tops the roster up to REGULAR_ROSTER_SIZE regular personas plus one beginner-teacher, creating
    only what's missing - safe to rerun after a partial failure. Returns how many were created."""
    created = 0
    max_batches = REGULAR_ROSTER_SIZE // _PERSONAS_PER_BATCH + 2
    for batch_index in range(max_batches):
        missing = REGULAR_ROSTER_SIZE - len(list_personas(target_lang))
        if missing <= 0:
            break
        system_prompt, user_prompt = _regular_batch_prompt(
            target_lang, min(missing, _PERSONAS_PER_BATCH), culture_specific=batch_index % 2 == 0
        )
        created += _generate_and_store(target_lang, system_prompt, user_prompt, is_beginner_teacher=False)
    if len(list_personas(target_lang)) < REGULAR_ROSTER_SIZE:
        raise RuntimeError(f"persona roster for {target_lang!r} still incomplete after {max_batches} batches")

    if get_beginner_teacher_persona(target_lang) is None:
        system_prompt, user_prompt = _beginner_teacher_prompt(target_lang)
        created += _generate_and_store(target_lang, system_prompt, user_prompt, is_beginner_teacher=True)
    return created
