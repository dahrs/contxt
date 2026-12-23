from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth.security import hash_password
from app.config import settings
from app.db.users import create_user, get_user_by_username


def _create_test_user(username: str = "alice", password: str = "testpass") -> None:
    create_user(username, hash_password(password), "Alice", "eng", "fra")


def _signup_form(**overrides: str) -> dict[str, str]:
    defaults = {
        "username": "bob",
        "password": "testpass",
        "display_name": "Bob",
        "language_pair": "eng:fra",
        "invite_code": "test-invite-code",
        "email": "",
    }
    defaults.update(overrides)
    return defaults


def test__login_success_redirects_to_chat(client: TestClient) -> None:
    _create_test_user()

    response = client.post("/login", data={"username": "alice", "password": "testpass"}, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/chat"


def test__login_wrong_password_stays_on_login_page(client: TestClient) -> None:
    _create_test_user()

    response = client.post("/login", data={"username": "alice", "password": "wrong"}, follow_redirects=False)

    assert response.status_code == 401
    assert "Incorrect username or password" in response.text


def test__chat_requires_login(client: TestClient) -> None:
    response = client.get("/chat", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test__logout_clears_session(client: TestClient) -> None:
    _create_test_user()
    client.post("/login", data={"username": "alice", "password": "testpass"})

    client.post("/logout")
    response = client.get("/chat", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"


@pytest.fixture
def valid_invite_code(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "invite_code_hashes", hash_password("test-invite-code"))


def test__signup_success_creates_account_and_auto_logs_in(client: TestClient, valid_invite_code: None) -> None:
    response = client.post("/signup", data=_signup_form(), follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/chat"
    user = get_user_by_username("bob")
    assert user is not None
    assert user.native_lang == "eng"
    assert user.target_lang == "fra"
    chat_response = client.get("/chat", follow_redirects=False)
    assert chat_response.status_code == 200  # the session from signup is already authenticated


def test__signup_rejects_wrong_invite_code(client: TestClient, valid_invite_code: None) -> None:
    response = client.post("/signup", data=_signup_form(invite_code="wrong-code"), follow_redirects=False)

    assert response.status_code == 401
    assert "Invalid invite code" in response.text
    assert get_user_by_username("bob") is None


def test__signup_is_case_sensitive_on_invite_code(client: TestClient, valid_invite_code: None) -> None:
    response = client.post("/signup", data=_signup_form(invite_code="TEST-INVITE-CODE"), follow_redirects=False)

    assert response.status_code == 401
    assert get_user_by_username("bob") is None


def test__signup_rejects_already_taken_username(client: TestClient, valid_invite_code: None) -> None:
    _create_test_user(username="bob")

    response = client.post("/signup", data=_signup_form(), follow_redirects=False)

    assert response.status_code == 409
    assert "already taken" in response.text


def test__signup_rejects_unknown_language_pair(client: TestClient, valid_invite_code: None) -> None:
    response = client.post("/signup", data=_signup_form(language_pair="jpn:spa"), follow_redirects=False)

    assert response.status_code == 400
    assert get_user_by_username("bob") is None


def test__signup_can_mark_a_complete_beginner(client: TestClient, valid_invite_code: None) -> None:
    client.post("/signup", data={**_signup_form(), "proficiency": "complete_beginner"}, follow_redirects=False)

    user = get_user_by_username("bob")
    assert user is not None and user.proficiency == "complete_beginner"


def test__signup_error_keeps_what_was_typed_except_secrets(client: TestClient, valid_invite_code: None) -> None:
    response = client.post(
        "/signup", data=_signup_form(invite_code="wrong-code", display_name="Alice W."), follow_redirects=False
    )

    assert 'value="Alice W."' in response.text
    assert "wrong-code" not in response.text


def test__signup_asks_for_a_level_and_rejects_an_unknown_one(client: TestClient, valid_invite_code: None) -> None:
    page = client.get("/signup")
    assert 'name="proficiency"' in page.text and 'value="beginner" selected' in page.text

    response = client.post("/signup", data={**_signup_form(), "proficiency": "native"})

    assert response.status_code == 400 and "Please choose your level." in response.text
    assert get_user_by_username("bob") is None
