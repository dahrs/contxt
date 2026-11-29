from __future__ import annotations

import pytest

from app.auth.security import hash_password, verify_invite_code, verify_password
from app.config import settings


def test__hash_password_does_not_store_plaintext() -> None:
    assert hash_password("secret123") != "secret123"


def test__verify_password_accepts_correct_password() -> None:
    hashed = hash_password("secret123")

    assert verify_password("secret123", hashed) is True


def test__verify_password_rejects_wrong_password() -> None:
    hashed = hash_password("secret123")

    assert verify_password("wrong-password", hashed) is False


def test__verify_invite_code_accepts_a_configured_code(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "invite_code_hashes", hash_password("letmein"))

    assert verify_invite_code("letmein") is True


def test__verify_invite_code_accepts_any_of_several_configured_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "invite_code_hashes", f"{hash_password('first')},{hash_password('second')}")

    assert verify_invite_code("first") is True
    assert verify_invite_code("second") is True


def test__verify_invite_code_rejects_an_unconfigured_code(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "invite_code_hashes", hash_password("letmein"))

    assert verify_invite_code("wrong-code") is False


def test__verify_invite_code_is_case_sensitive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "invite_code_hashes", hash_password("MixedCase"))

    assert verify_invite_code("mixedcase") is False


def test__verify_invite_code_rejects_everything_when_unconfigured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "invite_code_hashes", "")

    assert verify_invite_code("anything") is False
