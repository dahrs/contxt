from __future__ import annotations

from app.auth.security import hash_password
from app.db.milestones import create_milestone
from app.db.models import (
    Milestone,
    Persona,
    Proficiency,
    ReadingHelpDisplay,
    ReadingHelpOption,
    ReadingHelpTarget,
    SkillItem,
    SkillItemType,
    User,
    UserSettings,
)
from app.db.personas import create_persona
from app.db.reading_help import save_help_options
from app.db.skills import create_skill_item
from app.db.users import create_user, get_user_by_id, update_user_settings


def make_user(
    username: str = "alice",
    native_lang: str = "eng",
    target_lang: str = "fra",
    display_name: str = "Alice",
    password: str = "testpass",
    proficiency: Proficiency = "beginner",
    email: str | None = None,
) -> User:
    return create_user(
        username,
        hash_password(password),
        display_name,
        native_lang,
        target_lang,
        proficiency=proficiency,
        email=email,
    )


def make_persona(
    target_lang: str = "fra",
    name: str = "Test Persona",
    is_beginner_teacher: bool = False,
    interests: list[str] | None = None,
    free_hours: list[int] | None = None,
) -> Persona:
    """Persona with placeholder prose - for tests about identity/routing, not prompt content."""
    return create_persona(
        target_lang=target_lang,
        name=name,
        origin="N/A",
        age=30,
        background="N/A",
        physical_description="N/A",
        psychological_profile="N/A",
        social_habits="N/A",
        explanation_style="N/A",
        teaching_philosophy="N/A",
        correction_style="N/A",
        preferred_medium="N/A",
        vocabulary_strictness="N/A",
        cultural_depth="N/A",
        timezone="UTC",
        daily_routine="N/A",
        free_hours=free_hours if free_hours is not None else list(range(24)),
        interests=interests or [],
        is_beginner_teacher=is_beginner_teacher,
    )


def make_milestone(
    name: str = "Greetings", cefr_level: str = "A1", prerequisite_ids: list[int] | None = None
) -> Milestone:
    return create_milestone(name, f"Can handle {name.lower()}", cefr_level, prerequisite_ids)


def make_item(
    milestone: Milestone,
    target_form: str = "bonjour",
    notes: str = "hello, the default greeting",
    item_type: SkillItemType = "vocab",
    native_lang: str = "eng",
    target_lang: str = "fra",
    prerequisite_ids: list[int] | None = None,
) -> SkillItem:
    return create_skill_item(
        item_type, native_lang, target_lang, milestone.id, target_form, notes, prerequisite_ids=prerequisite_ids
    )


def set_reading_help(user_id: int, reading_help: str | None) -> None:
    user = get_user_by_id(user_id)
    assert user is not None
    update_user_settings(
        user_id,
        UserSettings(
            display_name=user.display_name,
            email=user.email,
            reminder_enabled=user.reminder_enabled,
            reminder_time=user.reminder_time,
            timezone=user.timezone,
            reading_help=reading_help,
            proficiency=user.proficiency,
        ),
    )


def make_help_option(
    key: str,
    *,
    applies_to: ReadingHelpTarget = "words",
    display: ReadingHelpDisplay = "above",
    is_default: bool = False,
) -> ReadingHelpOption:
    return ReadingHelpOption(
        key=key,
        label=f"{key.title()} help",
        description=f"Shows {key}.",
        example=f"example of {key}",
        instructions=f"Give the {key}.",
        applies_to=applies_to,
        display=display,
        is_default=is_default,
    )


def make_japanese_help_options(native_lang: str = "eng") -> list[ReadingHelpOption]:
    """Kana over kanji (the default), romaji and IPA - stored for native_lang -> Japanese."""
    options = [
        make_help_option("kana", applies_to="logographs", is_default=True),
        make_help_option("romaji"),
        make_help_option("ipa"),
    ]
    save_help_options(native_lang, "jpn", options)
    return options
