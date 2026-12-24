"""Persona profile pictures: one per persona, made once, shared by every learner. Like real profile
pictures, some are selfies, some show them at their hobby, some are something else entirely."""

from __future__ import annotations

import random
from datetime import timedelta

from pydantic import BaseModel

from app.background import ensure_generated
from app.config import settings
from app.db.models import AvatarKind, Persona
from app.db.personas import get_persona, set_persona_avatar
from app.images.client import generate_image
from app.images.pixel import to_pixel_art
from app.images.prompts import avatar_prompt
from app.images.storage import avatar_path, save_image
from app.languages import language_name
from app.llm import get_llm_client
from app.logging import get_logger

log = get_logger(__name__)

_KIND_WEIGHTS: dict[AvatarKind, int] = {"selfie": 40, "hobby": 35, "random": 25}
_RETRY_AFTER = timedelta(hours=1)

_KIND_BRIEFS: dict[AvatarKind, str] = {
    "selfie": "a selfie of them - where they are and what they're doing should say something about who they are",
    "hobby": "them in the middle of one of their hobbies or something they love doing",
    "random": "not them at all - something they'd pick as a profile picture: their pet, a favorite place, an "
    "object they love, a view, something funny",
}


class _AvatarScene(BaseModel):
    scene: str


def _scene_prompt(persona: Persona, kind: AvatarKind) -> tuple[str, str]:
    system_prompt = (
        f"You pick the profile picture a person uses in a chat app. They are {persona.name}, {persona.age}, from "
        f"{persona.origin}, a native {language_name(persona.target_lang)} speaker. {persona.background} "
        f"Personality: {persona.psychological_profile} Interests: {', '.join(persona.interests)}. What they love "
        f"to share: {persona.preferred_medium}\n\nTheir picture is {_KIND_BRIEFS[kind]}. Describe it in one or two "
        "sentences of plain English: only what can be seen - the subject, the setting, the moment. No art style, "
        "no text or writing in the picture, no other identifiable people."
    )
    return system_prompt, "Describe the profile picture."


def make_avatar(persona: Persona, kind: AvatarKind | None = None) -> str:
    """Makes and stores the persona's avatar, returning its path (relative to settings.images_dir).
    `kind` is drawn at random when not given."""
    chosen: AvatarKind = kind or random.choices(list(_KIND_WEIGHTS), weights=list(_KIND_WEIGHTS.values()))[0]
    system_prompt, user_prompt = _scene_prompt(persona, chosen)
    scene = get_llm_client().judge(system_prompt, user_prompt, _AvatarScene).scene.strip()
    raw = generate_image(avatar_prompt(persona, scene, shows_persona=chosen != "random"))
    relative = avatar_path(persona)
    save_image(relative, to_pixel_art(raw))
    set_persona_avatar(persona.id, relative, chosen)
    log.info("made a %s avatar for persona %d: %s", chosen, persona.id, scene)
    return relative


def request_avatar(persona: Persona) -> None:
    """Starts making the persona's avatar in the background if images are on and it has none yet."""
    if not settings.images_available or persona.avatar_file is not None:
        return
    ensure_generated(
        f"avatar:{persona.id}", done=False, generate=lambda: _make_if_missing(persona.id), retry_after=_RETRY_AFTER
    )


def _make_if_missing(persona_id: int) -> None:
    persona = get_persona(persona_id)
    if persona is not None and persona.avatar_file is None:
        make_avatar(persona)
