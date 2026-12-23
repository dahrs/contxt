from __future__ import annotations

from app.curriculum.levels import (
    CEFR_LEVELS,
    PROFICIENCY_LEVELS,
    LevelScope,
    conversation_scope,
    fixed_scope,
    pair_scope,
    parse_proficiency,
)
from app.db.models import Conversation, Milestone
from test.factories import make_user


def _milestone(milestone_id: int, cefr_level: str) -> Milestone:
    return Milestone(id=milestone_id, name="m", description="d", cefr_level=cefr_level, prerequisite_ids=[])


def _conversation(proficiency: str | None) -> Conversation:
    return Conversation.model_validate(
        {
            "id": 1,
            "user_id": 1,
            "persona_id": 1,
            "native_lang": "eng",
            "topic": "food",
            "claude_session_id": None,
            "target_item_ids": [],
            "engagement_topic_ids": [],
            "is_proactive": False,
            "reply_status": "idle",
            "reply_error": None,
            "answered_through_message_id": 0,
            "started_at": "2026-12-01T00:00:00Z",
            "proficiency": proficiency,
        }
    )


def test_parse_proficiency_accepts_only_known_levels() -> None:
    assert parse_proficiency("intermediate") == "intermediate"
    assert parse_proficiency("native") is None
    assert parse_proficiency("") is None


def test_proficiency_levels_go_up_and_each_spans_valid_cefr_levels() -> None:
    floors = [CEFR_LEVELS.index(level.floor) for level in PROFICIENCY_LEVELS.values()]
    assert floors == sorted(floors)
    assert all(
        CEFR_LEVELS.index(level.floor) <= CEFR_LEVELS.index(level.ceiling) for level in PROFICIENCY_LEVELS.values()
    )


def test_level_scope_takes_lower_milestones_as_known_and_leaves_out_higher_ones() -> None:
    scope = LevelScope(floor="B1", ceiling="B1")

    assert scope.takes_as_known(_milestone(1, "A2"))
    assert not scope.takes_as_known(_milestone(2, "B1"))
    assert scope.leaves_out(_milestone(3, "B2"))
    assert not scope.leaves_out(_milestone(2, "B1"))
    assert not LevelScope(floor="A1").leaves_out(_milestone(3, "B2"))  # no ceiling: nothing left out


def test_level_scope_resting_level_stays_within_the_scope_and_never_below_the_floor() -> None:
    curriculum = [_milestone(1, "A1"), _milestone(2, "A2"), _milestone(3, "B2")]

    assert pair_scope("beginner").resting_level(curriculum) == "B2"
    assert fixed_scope("beginner").resting_level(curriculum) == "A2"
    assert pair_scope("advanced").resting_level(curriculum) == "C1"  # past the end of the curriculum
    assert pair_scope("intermediate").resting_level([]) == "B1"


def test_conversation_scope_prefers_the_conversations_own_level() -> None:
    user = make_user(proficiency="intermediate")

    assert conversation_scope(user, _conversation("beginner")) == fixed_scope("beginner")
    assert conversation_scope(user, _conversation(None)) == pair_scope("intermediate")
    assert conversation_scope(user, None) == pair_scope("intermediate")
