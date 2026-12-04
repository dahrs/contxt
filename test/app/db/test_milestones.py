from __future__ import annotations

from app.db.milestones import create_milestone, get_milestone, list_milestones


def test__create_milestone_roundtrip_with_prerequisites() -> None:
    first = create_milestone("Classroom language", "Can follow a lesson", "A1")
    second = create_milestone("Greetings", "Can greet someone", "A1", prerequisite_ids=[first.id])

    assert second.prerequisite_ids == [first.id]
    assert get_milestone(second.id) == second


def test__get_milestone_missing_returns_none() -> None:
    assert get_milestone(999) is None


def test__list_milestones_returns_them_in_id_order() -> None:
    first = create_milestone("Greetings", "Can greet someone", "A1")
    second = create_milestone("Shopping", "Can buy something", "A1")

    assert [m.id for m in list_milestones()] == [first.id, second.id]
