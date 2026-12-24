"""What every image request says: one shared art style, so avatars and photos all look alike."""

from __future__ import annotations

from app.db.models import Persona

STYLE = (
    "Art style: cute, colorful, small pixel art, like a cozy retro video game. Chunky, clearly visible pixels, a "
    "limited bright and cheerful palette, simple readable shapes. People are drawn chibi-style: big head, small "
    "body, expressive face. The picture fills the whole square frame. No text, letters, numbers, signs, labels or "
    "speech bubbles anywhere. Wholesome: everyone is fully and casually dressed, nothing suggestive."
)


def _looks(persona: Persona) -> str:
    return f"{persona.name} ({persona.age}, from {persona.origin}) looks like this: {persona.physical_description}"


def avatar_prompt(persona: Persona, scene: str, *, shows_persona: bool) -> str:
    looks = f" {_looks(persona)}" if shows_persona else ""
    return f"{STYLE}\n\nA chat app profile picture for {persona.name}: {scene}{looks}"


def photo_prompt(persona: Persona, description: str, *, has_reference: bool) -> str:
    reference = (
        f" The attached picture is {persona.name}'s profile picture: if they appear, draw them the same way."
        if has_reference
        else ""
    )
    return (
        f"{STYLE}\n\nA photo {persona.name} just took on their phone to send to a friend in a text chat: "
        f"{description} If {persona.name} is in it: {_looks(persona)}{reference}"
    )
