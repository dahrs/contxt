from __future__ import annotations

import re
from functools import lru_cache
from typing import Literal
from zoneinfo import available_timezones

from pydantic import BaseModel, field_validator

SkillItemType = Literal["vocab", "grammar", "syntax", "phonetic", "register"]
MessageRole = Literal["user", "assistant"]
AvatarKind = Literal["selfie", "hobby", "random"]
PhotoStatus = Literal["pending", "ready", "failed"]
ItemOutcome = Literal["correct", "hesitant", "incorrect", "avoided"]
# The corrector's verdict on a learner message: nothing worth a note, a mistake fixed, a more natural
# way to say it, or a correct reuse of something an earlier note showed them.
CorrectionKind = Literal["none", "fix", "better", "praise"]
EngagementValence = Literal["positive", "negative"]
GenerationStatus = Literal["running", "failed"]
ReplyStatus = Literal["idle", "pending", "failed"]
ReadingHelpTarget = Literal["logographs", "words"]
ReadingHelpDisplay = Literal["above", "inline"]
READING_HELP_OFF = "off"
# How well a learner says they know a language (per pair), or the level a conversation is set to - see
# app/curriculum/levels.py for what each one means.
Proficiency = Literal["complete_beginner", "beginner", "intermediate", "upper_intermediate", "advanced"]
# How picky the corrector is for a pair (see app/conversation/mistakes.py): which slips count as mistakes,
# both for its notes and for the mistakes the personas work on.
Strictness = Literal["relaxed", "standard", "strict"]
DEFAULT_STRICTNESS: Strictness = "relaxed"
# A learner's recurring mistake: 'short' - seen once, worked on in the next few messages; 'long' - seen
# again, worked on now and then until FSRS says it's learned; 'learned' - until it comes back.
MistakeStage = Literal["short", "long", "learned"]
MistakeOutcome = Literal["wrong", "right"]


class User(BaseModel):
    """A learner, as a learner of one of their language pairs (`native_lang` -> `target_lang`, with that
    pair's settings) - the one they're on, unless loaded for a given pair (app.db.users.get_user_for_pair)."""

    id: int
    username: str
    password_hash: str
    display_name: str
    native_lang: str
    target_lang: str
    proficiency: Proficiency  # per pair: where they start; their progress takes them on from there
    email: str | None
    last_proactive_sent_at: str | None
    reading_help: str | None  # per pair. None: the pair's default; 'off'; or a ReadingHelpOption key
    strictness: Strictness = DEFAULT_STRICTNESS  # per pair
    reminder_enabled: bool
    reminder_time: str
    timezone: str
    last_reminder_on: str | None
    created_at: str


class UserPair(BaseModel):
    """One language pair a learner learns."""

    native_lang: str
    target_lang: str
    proficiency: Proficiency
    reading_help: str | None
    strictness: Strictness = DEFAULT_STRICTNESS
    added_at: str


_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_CLOCK_TIME = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
MAX_DISPLAY_NAME_LENGTH = 50


@lru_cache(maxsize=1)
def timezone_names() -> list[str]:
    return sorted(available_timezones())


class UserSettings(BaseModel):
    """What a learner can change on the Settings page - validated on the way in."""

    display_name: str
    email: str | None
    reminder_enabled: bool
    reminder_time: str
    timezone: str
    reading_help: str | None
    proficiency: Proficiency  # of the pair they're on
    strictness: Strictness = DEFAULT_STRICTNESS  # of the pair they're on

    @field_validator("display_name")
    @classmethod
    def _display_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Please enter a display name.")
        if len(value) > MAX_DISPLAY_NAME_LENGTH:
            raise ValueError(f"Display names are at most {MAX_DISPLAY_NAME_LENGTH} characters.")
        return value

    @field_validator("email")
    @classmethod
    def _email(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        if not value:
            return None
        if not _EMAIL.fullmatch(value):
            raise ValueError("That doesn't look like an email address.")
        return value

    @field_validator("reminder_time")
    @classmethod
    def _reminder_time(cls, value: str) -> str:
        value = value.strip()[:5]  # browsers may send seconds: "12:00:00"
        if not _CLOCK_TIME.fullmatch(value):
            raise ValueError("Please pick a reminder time.")
        return value

    @field_validator("timezone")
    @classmethod
    def _timezone(cls, value: str) -> str:
        value = value.strip()
        if value not in available_timezones():
            raise ValueError("Please pick a timezone from the list, e.g. America/Toronto.")
        return value


class Milestone(BaseModel):
    id: int
    name: str
    description: str
    cefr_level: str
    prerequisite_ids: list[int]


class SkillItem(BaseModel):
    id: int
    type: SkillItemType
    native_lang: str
    target_lang: str
    milestone_id: int
    target_form: str
    notes: str
    prerequisite_ids: list[int]


class UserItemState(BaseModel):
    user_id: int
    item_id: int
    fsrs_card_json: str
    reps: int
    lapses: int
    last_reviewed_at: str | None
    due_at: str


class Conversation(BaseModel):
    id: int
    user_id: int
    persona_id: int
    native_lang: str  # of the learner's pair; the target is the persona's language
    topic: str
    claude_session_id: str | None
    target_item_ids: list[int]
    engagement_topic_ids: list[int]
    is_proactive: bool
    reply_status: ReplyStatus
    reply_error: str | None
    answered_through_message_id: int
    started_at: str
    proficiency: Proficiency | None = None  # a level set for this conversation; None: the learner's own


class ReadingHelpOption(BaseModel):
    """One kind of reading help for a language pair (see app/readings/options.py)."""

    key: str
    label: str
    description: str
    example: str
    instructions: str  # for the annotating model: what to give for one piece of text
    applies_to: ReadingHelpTarget  # Han characters only (furigana, pinyin), or every word
    display: ReadingHelpDisplay  # over the text (ruby), or the text itself rewritten with marks added
    is_default: bool
    refined: bool = False  # instructions reworked into a full rulebook (app/readings/refine.py)


class ReadingSpan(BaseModel):
    """A piece of a message, with its reading help (None for plain text): shown above it, or - when
    `inline`, the help being the text itself with marks added (stress, vowel marks) - in its place."""

    text: str
    reading: str | None = None
    inline: bool = False


class Correction(BaseModel):
    """The corrector's note under a learner message: `corrected` is their message as a native speaker
    would write it (empty for 'praise'), `explanation` one short line in their native language."""

    kind: CorrectionKind
    corrected: str = ""
    explanation: str = ""


class LearnerMistake(BaseModel):
    """A kind of mistake a learner makes in one language pair, shared by all its conversations: `label`
    names the pattern (in English), `wrong`/`right` are the latest example of it. `fsrs_card_json` and
    `due_at` schedule working on it again, like a skill item."""

    id: int
    user_id: int
    native_lang: str
    target_lang: str
    label: str
    category: str
    wrong: str
    right: str
    stage: MistakeStage
    times_wrong: int
    times_right: int
    fsrs_card_json: str
    due_at: str
    first_seen_at: str
    last_seen_at: str


class MessagePhoto(BaseModel):
    """A photo a persona sent with a message: made in the background from the persona's description."""

    message_id: int
    description: str
    status: PhotoStatus
    file: str | None  # relative to settings.images_dir, once ready


class Message(BaseModel):
    id: int
    conversation_id: int
    role: MessageRole
    text: str
    readings: list[ReadingSpan] | None
    created_at: str
    correction: Correction | None = None  # learner messages only, once checked
    photo: MessagePhoto | None = None  # persona messages only


class Persona(BaseModel):
    id: int
    target_lang: str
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
    is_beginner_teacher: bool
    interests: list[str]
    avatar_file: str | None = None  # relative to settings.images_dir, once made
    avatar_kind: AvatarKind | None = None


class PersonaMemory(BaseModel):
    user_id: int
    persona_id: int
    summary: str
    last_summarized_message_id: int | None
    updated_at: str


class EngagementTopic(BaseModel):
    id: int
    user_id: int
    topic: str
    valence: EngagementValence
    follow_up_note: str
    surfaced_at: str | None
    created_at: str


class GenerationJob(BaseModel):
    key: str
    status: GenerationStatus
    started_at: str
    error: str | None
