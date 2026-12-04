from __future__ import annotations

from app.background import ensure_generated
from app.curriculum.generation import generate_milestone_items
from app.db.models import Milestone
from app.db.skills import has_milestone_items


def ensure_milestone_items(native_lang: str, target_lang: str, milestone: Milestone) -> bool:
    """True if this milestone has content for the pair; otherwise starts generating it in the background."""
    return ensure_generated(
        f"skill_items:{native_lang}:{target_lang}:{milestone.id}",
        done=has_milestone_items(native_lang, target_lang, milestone.id),
        generate=lambda: _generate(native_lang, target_lang, milestone),
    )


def _generate(native_lang: str, target_lang: str, milestone: Milestone) -> None:
    generate_milestone_items(native_lang, target_lang, milestone)
