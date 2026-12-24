"""Where generated images live: under settings.images_dir, by persona for avatars and by language pair,
learner and persona for the photos in their conversations. Paths stored in the database are relative to it."""

from __future__ import annotations

import re
import shutil
import unicodedata
from pathlib import Path

from app.config import settings
from app.db.models import Persona
from app.logging import get_logger

log = get_logger(__name__)


def _slug(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-") or "persona"


def _persona_folder(persona: Persona) -> str:
    return f"{persona.id}-{_slug(persona.name)}"


def avatar_path(persona: Persona) -> str:
    return f"personas/{persona.target_lang}/{_persona_folder(persona)}/avatar.png"


def _chat_folder(user_id: int, native_lang: str, persona: Persona) -> str:
    return f"chats/{native_lang}-{persona.target_lang}/user-{user_id}/{_persona_folder(persona)}"


def photo_path(user_id: int, native_lang: str, persona: Persona, message_id: int) -> str:
    return f"{_chat_folder(user_id, native_lang, persona)}/msg-{message_id}.png"


def absolute(relative: str) -> Path:
    return settings.images_dir / relative


def save_image(relative: str, data: bytes) -> None:
    path = absolute(relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def delete_chat_photos(user_id: int, native_lang: str, persona: Persona) -> None:
    """Removes the photos of the learner's thread with this persona in that pair."""
    folder = absolute(_chat_folder(user_id, native_lang, persona))
    if folder.is_dir():
        shutil.rmtree(folder)
        log.info("deleted photo folder %s", folder)
