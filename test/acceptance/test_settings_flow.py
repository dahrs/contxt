from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app.routes.settings as settings_routes
from app.db.users import get_user_by_id
from app.llm.client import LLMError
from app.notifications.email import EmailNotConfiguredError
from app.readings.options import _GeneratedOptions
from test.conftest import FakeLLMClient, login
from test.factories import make_japanese_help_options, make_persona, make_user

_VALID = {
    "display_name": "  Ali  ",
    "email": "ali@example.com",
    "reminder_enabled": "true",
    "reminder_time": "08:30",
    "timezone": "Asia/Tokyo",
    "reading_help": "romaji",
}


def test__settings_page_shows_the_current_values(client: TestClient) -> None:
    make_user(target_lang="jpn", email="alice@example.com")
    make_japanese_help_options()
    login(client)

    page = client.get("/settings")

    assert page.status_code == 200
    assert 'value="alice@example.com"' in page.text and 'value="12:00"' in page.text
    assert "Reading help for English → Japanese" in page.text
    # The pair's options, with its default picked until the learner chooses.
    assert 'value="kana" checked' in page.text
    assert 'value="romaji">' in page.text and 'value="ipa">' in page.text and 'value="off">' in page.text


def test__settings_page_waits_for_the_reading_help_options_of_a_new_pair(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    make_user(target_lang="jpn")
    login(client)
    use_fake_llm.judge_responses[_GeneratedOptions] = LLMError("down")

    page = client.get("/settings")

    assert "Working out which kinds of reading help suit English → Japanese" in page.text
    assert 'name="reading_help"' not in page.text
    client.get("/settings")
    assert len(use_fake_llm.judge_calls_for(_GeneratedOptions)) == 1  # not retried straight away


def test__the_conversation_list_links_to_settings(client: TestClient) -> None:
    make_persona()
    make_user()
    login(client)

    assert 'href="/settings"' in client.get("/chat").text


def test__saving_settings_updates_the_user(client: TestClient) -> None:
    user = make_user(target_lang="jpn")
    make_japanese_help_options()
    login(client)

    response = client.post("/settings", data=_VALID, follow_redirects=False)

    assert response.status_code == 303 and response.headers["location"] == "/settings?saved=1"
    saved = get_user_by_id(user.id)
    assert saved is not None
    assert (saved.display_name, saved.email, saved.reminder_time, saved.timezone) == (
        "Ali",
        "ali@example.com",
        "08:30",
        "Asia/Tokyo",
    )
    assert saved.reminder_enabled and saved.reading_help == "romaji"
    assert "Saved." in client.get("/settings?saved=1").text


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("display_name", "   ", "Please enter a display name."),
        ("email", "not-an-email", "look like an email address"),
        ("reminder_time", "25:00", "Please pick a reminder time."),
        ("timezone", "Mars/Olympus", "Please pick a timezone from the list"),
    ],
)
def test__invalid_settings_are_explained_and_not_saved(
    client: TestClient, field: str, value: str, message: str
) -> None:
    user = make_user()
    login(client)

    response = client.post("/settings", data={**_VALID, field: value})

    assert response.status_code == 400
    assert message in response.text
    assert get_user_by_id(user.id).display_name == "Alice"  # type: ignore[union-attr]


def test__an_empty_email_turns_reminders_into_nothing_to_send(client: TestClient) -> None:
    user = make_user(email="alice@example.com")
    login(client)

    client.post("/settings", data={**_VALID, "email": ""})

    assert get_user_by_id(user.id).email is None  # type: ignore[union-attr]


def test__moving_the_reminder_to_a_time_already_passed_today_starts_tomorrow(client: TestClient) -> None:
    user = make_user(email="alice@example.com")
    login(client)

    client.post("/settings", data={**_VALID, "reminder_time": "00:00", "timezone": "UTC"})

    assert get_user_by_id(user.id).last_reminder_on is not None  # type: ignore[union-attr]


def test__the_test_email_reports_what_happened(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    make_user(email="alice@example.com")
    login(client)
    outbox: list[str] = []
    monkeypatch.setattr(settings_routes, "send_reminder", lambda user: outbox.append(user.email))

    response = client.post("/settings/test-email", follow_redirects=False)
    assert response.headers["location"] == "/settings?test=sent" and outbox == ["alice@example.com"]
    assert "Test email sent" in client.get("/settings?test=sent").text

    def not_configured(user: object) -> None:
        raise EmailNotConfiguredError("no SMTP")

    monkeypatch.setattr(settings_routes, "send_reminder", not_configured)
    assert client.post("/settings/test-email", follow_redirects=False).headers["location"].endswith("notconfigured")


def test__the_test_email_needs_an_address(client: TestClient) -> None:
    make_user()
    login(client)

    assert client.post("/settings/test-email", follow_redirects=False).headers["location"].endswith("noemail")


def test__settings_require_login(client: TestClient) -> None:
    assert client.get("/settings", follow_redirects=False).status_code in (302, 303, 307)


def test__a_reading_help_option_the_pair_doesnt_have_is_refused(client: TestClient) -> None:
    user = make_user(target_lang="jpn")
    make_japanese_help_options()
    login(client)

    response = client.post("/settings", data={**_VALID, "reading_help": "zhuyin"})

    assert response.status_code == 400
    assert "Please pick one of the reading help options." in response.text
    assert get_user_by_id(user.id).reading_help is None  # type: ignore[union-attr]
