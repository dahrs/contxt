from __future__ import annotations

import sys

import pytest

from app.auth.security import verify_password
from app.db.users import get_interests, get_user_by_username
from scripts.create_user import main
from test.factories import make_user


def test__create_user_creates_an_account_with_default_interests(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        sys, "argv", ["create_user.py", "alice", "pw", "Alice", "eng", "fra", "--level", "complete_beginner"]
    )

    assert main() == 0

    user = get_user_by_username("alice")
    assert user is not None
    assert verify_password("pw", user.password_hash)
    assert user.proficiency == "complete_beginner"
    assert get_interests(user.id)
    assert "Created user 'alice'" in capsys.readouterr().out


def test__create_user_refuses_a_duplicate_username(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    make_user(username="alice")
    monkeypatch.setattr(sys, "argv", ["create_user.py", "alice", "pw", "Alice", "eng", "fra"])

    assert main() == 1
    assert "already exists" in capsys.readouterr().err


def test__create_user_rejects_an_unknown_language_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["create_user.py", "alice", "pw", "Alice", "eng", "xx"])

    assert main() == 1
    assert get_user_by_username("alice") is None
