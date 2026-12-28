from __future__ import annotations

from datetime import timedelta

from app.conversation.prompt import (
    PromptContext,
    build_proactive_kickoff_message,
    build_system_prompt,
    build_turn_reminder,
    format_elapsed,
)
from app.conversation.session_plan import LearnerState
from app.db.models import EngagementTopic, Milestone, Persona, SkillItem, User


def _user(native_lang: str = "fra", target_lang: str = "jpn") -> User:
    return User(
        id=1,
        username="alice",
        password_hash="x",
        display_name="Alice",
        native_lang=native_lang,
        target_lang=target_lang,
        proficiency="beginner",
        email=None,
        last_proactive_sent_at=None,
        reading_help=None,
        reminder_enabled=True,
        reminder_time="12:00",
        timezone="UTC",
        last_reminder_on=None,
        created_at="2026-01-01T00:00:00Z",
    )


def _persona(**overrides: object) -> Persona:
    defaults: dict[str, object] = {
        "id": 1,
        "target_lang": "jpn",
        "name": "Kenji",
        "origin": "Osaka",
        "age": 34,
        "background": "Runs a record shop.",
        "physical_description": "tall",
        "psychological_profile": "warm",
        "social_habits": "habits",
        "explanation_style": "stories",
        "teaching_philosophy": "patient",
        "correction_style": "playful teasing",
        "preferred_medium": "old songs",
        "vocabulary_strictness": "loose",
        "cultural_depth": "deep",
        "timezone": "Asia/Tokyo",
        "daily_routine": "Opens the shop at ten.",
        "free_hours": list(range(24)),
        "is_beginner_teacher": False,
        "interests": ["music"],
    }
    defaults.update(overrides)
    return Persona.model_validate(defaults)


def _item(id_: int, target_form: str, notes: str) -> SkillItem:
    return SkillItem(
        id=id_,
        type="vocab",
        native_lang="fra",
        target_lang="jpn",
        milestone_id=1,
        target_form=target_form,
        notes=notes,
        prerequisite_ids=[],
    )


def _learner(**overrides: object) -> LearnerState:
    defaults: dict[str, object] = {
        "level": "A1",
        "chronic_issue_items": [],
        "curriculum_complete": False,
    }
    defaults.update(overrides)
    return LearnerState.model_validate(defaults)


def _context(**overrides: object) -> PromptContext:
    defaults: dict[str, object] = {
        "user": _user(),
        "persona": _persona(),
        "learner": _learner(),
        "topic": "food",
        "new_items": [_item(1, "もういちど いってください", "please say it again")],
        "review_items": [_item(2, "すみません", "excuse me; gets attention")],
        "goals": [],
        "engagement_topics": [],
        "shared_interest": ("music", True),
        "relationship_summary": "",
        "time_since_last_contact": None,
    }
    defaults.update(overrides)
    return PromptContext.model_validate(defaults)


def test__regular_persona_must_write_only_in_the_target_language() -> None:
    prompt = build_system_prompt(_context())

    assert "only in Japanese" in prompt
    assert "Stay in Japanese even when they write in French" in prompt
    assert "never explain grammar" in prompt
    assert "switch to French" not in prompt


def test__prompt_names_languages_in_words_not_codes() -> None:
    prompt = build_system_prompt(_context())

    assert "jpn" not in prompt
    assert "fra" not in prompt


def test__regular_persona_is_pitched_at_the_learners_level() -> None:
    prompt = build_system_prompt(_context(learner=_learner(level="A2")))

    assert "CEFR A2" in prompt


def test__regular_persona_models_target_expressions_and_keeps_notes_private() -> None:
    prompt = build_system_prompt(_context())

    assert "- もういちど いってください  (please say it again)" in prompt
    assert "- すみません  (excuse me; gets attention)" in prompt
    assert "never say them or explain the expressions" in prompt


def test__beginner_teacher_may_explain_in_the_native_language() -> None:
    prompt = build_system_prompt(_context(persona=_persona(is_beginner_teacher=True)))

    assert "switch to French whenever they need an explanation" in prompt
    assert "Teach these, one at a time" in prompt
    assert "only in Japanese" not in prompt


def test__personas_leave_corrections_to_the_note_and_never_ask_to_repeat() -> None:
    prompt = build_system_prompt(_context())

    assert "Never point out a mistake, quote it" in prompt
    assert "give them a reason to use it themselves" in prompt
    assert "playful teasing" not in prompt
    assert "never ask them to repeat" in prompt


def test__focus_section_comes_last() -> None:
    prompt = build_system_prompt(_context(relationship_summary="She likes jazz."))

    sections = ["## Who you are", "## Language", "## Ground rules", "## What you remember", "## Right now"]
    positions = [prompt.index(section) for section in sections]
    assert positions == sorted(positions)
    assert prompt.rindex("## ") == prompt.index("## This conversation")


def test__memory_section_only_when_there_is_a_memory() -> None:
    assert "## What you remember" not in build_system_prompt(_context())
    assert "She likes jazz." in build_system_prompt(_context(relationship_summary="She likes jazz."))


def test__shared_interest_framing_depends_on_whether_it_is_genuine() -> None:
    assert "are both into music" in build_system_prompt(_context(shared_interest=("music", True)))
    assert "recently gotten curious about chess" in build_system_prompt(_context(shared_interest=("chess", False)))


def test__first_contact_and_elapsed_time_are_stated() -> None:
    assert "never talked with them before" in build_system_prompt(_context())
    assert "3 days ago" in build_system_prompt(_context(time_since_last_contact=timedelta(days=3)))


def test__no_expressions_and_nothing_left_at_this_level_says_so() -> None:
    prompt = build_system_prompt(_context(new_items=[], review_items=[], learner=_learner(curriculum_complete=True)))

    assert "nothing new to teach them at this level" in prompt
    assert "Expressions to use yourself" not in prompt


def test__chronic_items_get_natural_openings() -> None:
    chronic = [_item(3, "ありがとう", "thanks")]

    prompt = build_system_prompt(_context(learner=_learner(chronic_issue_items=chronic)))

    assert "keep tripping over these" in prompt
    assert "- ありがとう  (thanks)" in prompt


def test__engagement_topics_are_framed_by_valence() -> None:
    topics = [
        EngagementTopic(
            id=1,
            user_id=1,
            topic="marathon",
            valence="positive",
            follow_up_note="ask about the race",
            surfaced_at=None,
            created_at="x",
        ),
        EngagementTopic(
            id=2,
            user_id=1,
            topic="layoffs",
            valence="negative",
            follow_up_note="ask how work is",
            surfaced_at=None,
            created_at="x",
        ),
    ]

    prompt = build_system_prompt(_context(engagement_topics=topics))

    assert "marathon: they lit up talking about this before - ask about the race" in prompt
    assert "layoffs: this was hard for them to talk about - don't raise it directly" in prompt


def _reminder(
    persona: Persona | None = None,
    to_show: list[SkillItem] | None = None,
    to_practice: list[SkillItem] | None = None,
    gap: timedelta | None = None,
    topic: str = "music",
    topic_changed: bool = False,
) -> str:
    return build_turn_reminder(
        persona or _persona(),
        _user(),
        "A1",
        topic=topic,
        topic_changed=topic_changed,
        to_show=to_show or [],
        to_practice=to_practice or [],
        time_since_last_message=gap,
    )


def test__turn_reminder_restates_the_language_rule() -> None:
    reminder = _reminder()

    assert "Write only in Japanese, at CEFR A1: no French" in reminder
    assert "Kenji" in reminder
    assert "Never mention this note" in reminder


def test__turn_reminder_carries_items_still_to_show_with_their_private_notes() -> None:
    reminder = _reminder(to_show=[_item(1, "すみません", "excuse me")])

    assert "work in when they fit naturally, one at a time" in reminder
    assert "すみません (excuse me)" in reminder
    assert "never say or explain them" in reminder


def test__turn_reminder_asks_for_openings_to_practice_items_already_shown() -> None:
    reminder = _reminder(to_practice=[_item(1, "すみません", "excuse me")])

    assert "seen these but not used them yet - leave natural openings for them to: すみません." in reminder
    assert "excuse me" not in reminder


def test__turn_reminder_lets_the_teacher_explain_and_teach_the_next_items() -> None:
    reminder = _reminder(persona=_persona(is_beginner_teacher=True), to_show=[_item(1, "すみません", "excuse me")])

    assert "switch to French only to explain" in reminder
    assert "Next to teach, one at a time" in reminder


def test__turn_reminder_mentions_only_notable_gaps() -> None:
    assert "after the previous one" not in _reminder(gap=timedelta(minutes=5))
    assert "2 hours after" in _reminder(gap=timedelta(hours=2))


def test__milestone_goal_is_named_so_the_persona_can_create_a_need_for_it() -> None:
    goal = Milestone(
        id=1, name="Keeping a Conversation Going", description="Can ask someone to repeat.", cefr_level="A1",
        prerequisite_ids=[],
    )  # fmt: skip

    prompt = build_system_prompt(_context(goals=[goal]))

    assert "working toward: Keeping a Conversation Going (Can ask someone to repeat.)" in prompt
    assert "create a natural moment where they'd need exactly that" in prompt


def test__format_elapsed_buckets() -> None:
    assert format_elapsed(timedelta(seconds=30)) == "just now"
    assert format_elapsed(timedelta(minutes=5)) == "5 minutes ago"
    assert format_elapsed(timedelta(hours=1)) == "1 hour ago"
    assert format_elapsed(timedelta(days=2)) == "2 days ago"


def test__proactive_kickoff_asks_the_persona_to_break_the_ice() -> None:
    assert "Break the ice yourself" in build_proactive_kickoff_message()


def test__turn_reminder_keeps_the_current_subject_open_to_change() -> None:
    assert "Talking about: music - if they take it somewhere else, follow them." in _reminder()


def test__turn_reminder_tells_the_persona_to_follow_a_subject_change() -> None:
    reminder = _reminder(topic="japanese history", topic_changed=True)

    assert "moved the conversation to japanese history: go with it, and don't steer back" in reminder


def test__personas_know_they_are_there_to_help_the_learner_learn_and_enjoy_the_language() -> None:
    prompt = build_system_prompt(_context())

    assert "## Why you're talking" in prompt and "you want them to get there" in prompt
    assert "## How you help them learn" in prompt
    assert "whose natural answer needs that same form" in prompt
    assert "French" not in prompt.split("## How you help them learn")[1].split("## Ground")[0]  # no French examples
    assert "Stay with what they're trying to say before moving on" in prompt
    assert "come in through what you tell them" in prompt  # expressions the learner would say
    assert "Now and then - not every message - share something" in prompt
    sections = ["## Who you are", "## Why you're talking", "## Language", "## How you help them learn", "## Ground"]
    positions = [prompt.index(section) for section in sections]
    assert positions == sorted(positions)


def test__the_teacher_may_point_out_mistakes_and_other_personas_may_not() -> None:
    teacher = build_system_prompt(_context(persona=_persona(is_beginner_teacher=True)))
    regular = build_system_prompt(_context())

    assert "you may say so - briefly, kindly, in French" in teacher
    assert "Never point out a mistake" not in teacher
    assert "Never point out a mistake" in regular


def test__personas_pitch_themselves_just_above_what_the_learner_shows() -> None:
    prompt = build_system_prompt(_context())

    assert "pitch yourself just above what their own messages show they can do" in prompt
