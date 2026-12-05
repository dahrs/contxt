from __future__ import annotations

from datetime import UTC, datetime

from app.db.models import Message, MessageRole
from app.routes.display import avatar_for, thread_entries

_NOW = datetime(2026, 12, 4, 18, 0, tzinfo=UTC)  # 13:00 in Toronto


def _message(message_id: int, role: MessageRole, created_at: str) -> Message:
    return Message(id=message_id, conversation_id=1, role=role, text="x", readings=None, created_at=created_at)


def test_avatar_for_uses_the_first_two_initials_and_a_stable_hue() -> None:
    assert avatar_for("Kenji Watanabe").initials == "KW"
    assert avatar_for("Yamada-sensei").initials == "YS"
    assert avatar_for("Camille").initials == "C"
    assert avatar_for("Kenji Watanabe").hue == avatar_for("Kenji Watanabe").hue
    assert 0 <= avatar_for("Camille").hue < 360


def test_avatar_for_falls_back_for_a_blank_name() -> None:
    assert avatar_for("  ").initials == "?"


def test_thread_entries_label_each_local_day_once() -> None:
    messages = [
        _message(1, "assistant", "2026-12-03T17:00:00.000Z"),
        _message(2, "user", "2026-12-03T17:05:00.000Z"),
        _message(3, "assistant", "2026-12-04T16:00:00.000Z"),
    ]

    entries = thread_entries(messages, "America/Toronto", now=_NOW)

    assert [e.day_label for e in entries] == ["Yesterday", None, "Today"]


def test_thread_entries_use_the_learners_timezone_for_days_and_times() -> None:
    # 03:00 UTC on the 4th is still the evening of the 3rd in Toronto.
    entries = thread_entries([_message(1, "user", "2026-12-04T03:00:00.000Z")], "America/Toronto", now=_NOW)

    assert entries[0].day_label == "Yesterday"
    assert entries[0].time == "22:00"


def test_thread_entries_name_older_days() -> None:
    messages = [
        _message(1, "user", "2026-11-30T17:00:00.000Z"),
        _message(2, "user", "2026-10-01T17:00:00.000Z"),
        _message(3, "user", "2025-10-01T17:00:00.000Z"),
    ]

    labels = [e.day_label for e in thread_entries(messages, "America/Toronto", now=_NOW)]

    assert labels == ["Monday", "Thu 1 Oct", "Wed 1 Oct 2025"]


def test_thread_entries_group_consecutive_messages_from_the_same_sender() -> None:
    messages = [
        _message(1, "assistant", "2026-12-04T15:00:00.000Z"),
        _message(2, "assistant", "2026-12-04T15:01:00.000Z"),
        _message(3, "user", "2026-12-04T15:02:00.000Z"),
    ]

    entries = thread_entries(messages, "America/Toronto", now=_NOW)

    assert [(e.starts_group, e.ends_group) for e in entries] == [(True, False), (False, True), (True, True)]


def test_thread_entries_start_a_new_group_on_a_new_day() -> None:
    messages = [
        _message(1, "user", "2026-12-03T17:00:00.000Z"),
        _message(2, "user", "2026-12-04T17:00:00.000Z"),
    ]

    entries = thread_entries(messages, "America/Toronto", now=_NOW)

    assert [(e.starts_group, e.ends_group) for e in entries] == [(True, True), (True, True)]


def test_thread_entries_of_an_empty_thread_is_empty() -> None:
    assert thread_entries([], "UTC", now=_NOW) == []
