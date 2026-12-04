from __future__ import annotations

from app.background import ensure_generated
from app.db.personas import get_beginner_teacher_persona, list_personas
from app.persona.generation import fill_persona_roster


def _ensure_roster(target_lang: str, *, done: bool) -> bool:
    # One job fills both the regular roster and the beginner-teacher, so both checks share its key.
    return ensure_generated(f"personas:{target_lang}", done=done, generate=lambda: _fill(target_lang))


def _fill(target_lang: str) -> None:
    fill_persona_roster(target_lang)


def ensure_regular_roster(target_lang: str) -> bool:
    """True if regular personas exist; otherwise starts generating them and returns False (show a wait page)."""
    return _ensure_roster(target_lang, done=bool(list_personas(target_lang)))


def ensure_beginner_teacher(target_lang: str) -> bool:
    return _ensure_roster(target_lang, done=get_beginner_teacher_persona(target_lang) is not None)
