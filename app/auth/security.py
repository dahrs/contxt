from __future__ import annotations

import bcrypt

from app.config import settings


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))


def verify_invite_code(code: str) -> bool:
    """Case-sensitive (bcrypt.checkpw is a plain byte comparison, no normalization) - checked
    against every configured hash in `settings.invite_code_hash_list` rather than a single one,
    so more than one invite code can be valid at once."""
    return any(verify_password(code, hashed) for hashed in settings.invite_code_hash_list)
