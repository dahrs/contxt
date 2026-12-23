from __future__ import annotations

from datetime import UTC, datetime

import pytest

import app.notifications.reminders as reminders_module
from app.config import settings
from app.db.conversations import add_message, create_conversation
from app.db.models import MessageRole, User, UserSettings
from app.db.users import get_user_by_id, update_user_settings
from app.notifications.email import EmailNotConfiguredError
from app.notifications.reminders import build_reminder, due_reminder_date, send_due_reminders
from test.factories import make_persona, make_user

# 12:05 in Toronto (UTC-5 in December).
_NOON_TORONTO = datetime(2026, 12, 4, 17, 5, tzinfo=UTC)


def _user(*, email: str | None = "alice@example.com", enabled: bool = True, time: str = "12:00") -> User:
    user = make_user(email=email)
    update_user_settings(
        user.id,
        UserSettings(
            display_name=user.display_name,
            email=email,
            reminder_enabled=enabled,
            reminder_time=time,
            timezone="America/Toronto",
            reading_help=None,
            proficiency="beginner",
        ),
    )
    refreshed = get_user_by_id(user.id)
    assert refreshed is not None
    return refreshed


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    outbox: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        reminders_module, "send_notification_email", lambda to, subject, body: outbox.append((to, subject, body))
    )
    return outbox


def test__due_reminder_date_is_the_local_date_from_the_reminder_time_for_a_few_hours() -> None:
    user = _user()

    assert due_reminder_date(user, datetime(2026, 12, 4, 16, 59, tzinfo=UTC)) is None  # 11:59 local
    assert str(due_reminder_date(user, _NOON_TORONTO)) == "2026-12-04"
    assert due_reminder_date(user, datetime(2026, 12, 4, 20, 30, tzinfo=UTC)) is None  # 15:30: too late today


def test__due_reminder_date_is_none_without_an_email() -> None:
    assert due_reminder_date(_user(email=None), _NOON_TORONTO) is None


def test__due_reminder_date_is_none_when_turned_off() -> None:
    assert due_reminder_date(_user(enabled=False), _NOON_TORONTO) is None


def test__send_due_reminders_sends_once_per_day(sent: list[tuple[str, str, str]]) -> None:
    _user()

    assert send_due_reminders(_NOON_TORONTO) == 1
    assert send_due_reminders(datetime(2026, 12, 4, 17, 30, tzinfo=UTC)) == 0
    assert send_due_reminders(datetime(2026, 12, 5, 17, 1, tzinfo=UTC)) == 1  # the next day
    assert [to for to, _, _ in sent] == ["alice@example.com", "alice@example.com"]


def test__send_due_reminders_carries_on_when_email_is_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    def not_configured(to: str, subject: str, body: str) -> None:
        raise EmailNotConfiguredError("no SMTP")

    monkeypatch.setattr(reminders_module, "send_notification_email", not_configured)
    user = _user()

    assert send_due_reminders(_NOON_TORONTO) == 0
    assert get_user_by_id(user.id).last_reminder_on == "2026-12-04"  # type: ignore[union-attr]  # not retried today


def test__the_reminder_names_who_is_waiting_for_a_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "public_url", "https://contxt.example/")
    user = _user()
    waiting: list[tuple[str, MessageRole]] = [("Camille", "assistant"), ("Hugo", "user"), ("Léa", "assistant")]
    for name, last_role in waiting:
        conversation = create_conversation(user.id, make_persona(name=name).id, "travel", [])
        add_message(conversation.id, last_role, "...")

    subject, body = build_reminder(user)

    assert subject == "Léa and Camille are waiting for your reply"
    assert "Hi Alice," in body
    assert "https://contxt.example/chat" in body and "https://contxt.example/settings" in body
    assert "every day at 12:00 (America/Toronto)" in body


def test__the_reminder_nudges_when_nobody_is_waiting() -> None:
    subject, body = build_reminder(_user())

    assert subject == "A little French today?"
    assert "A few messages in French a day" in body
