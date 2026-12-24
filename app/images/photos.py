"""Photos personas send in conversations, like on a real phone.

When a photo would be welcome (images on, the learner's daily cap not reached, none sent in this
conversation for a while), the persona is told it may end its message with `[photo: what it shows]`.
The marker is taken out of the message, and the photo is made in the background from that
description: the thread shows a placeholder until it's ready.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from functools import partial

from app.background import ensure_generated, job_running
from app.config import settings
from app.db.conversations import get_conversation, get_message_conversation_id
from app.db.models import Conversation, Persona
from app.db.personas import get_persona
from app.db.photos import (
    count_user_photos_since,
    create_message_photo,
    get_message_photo,
    list_pending_photos,
    persona_messages_since_last_photo,
    set_photo_failed,
    set_photo_ready,
)
from app.images.client import ImageError, generate_image
from app.images.pixel import to_pixel_art
from app.images.prompts import photo_prompt
from app.images.storage import absolute, photo_path, save_image
from app.logging import get_logger

log = get_logger(__name__)

_MARKER = re.compile(r"\[\s*photo\s*:\s*([^\]]*)\]", re.IGNORECASE)
_RETRY_AFTER = timedelta(minutes=10)
_MAX_DESCRIPTION = 600


def split_photo(draft: str) -> tuple[str, str | None]:
    """The message without any photo marker, and the first marker's description (None if none)."""
    descriptions = [m.group(1).strip() for m in _MARKER.finditer(draft)]
    text = _MARKER.sub("", draft)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    description = next((d for d in descriptions if d), None)
    return text, description[:_MAX_DESCRIPTION] if description is not None else None


def photo_welcome(conversation: Conversation, *, requested: bool = False) -> bool:
    """Whether the persona may send a photo with its next message here. `requested`: the learner just
    asked for one - then only the daily cap applies, not the spacing between photos."""
    if not settings.images_available:
        return False
    since = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%fZ")
    if count_user_photos_since(conversation.user_id, since) >= settings.photos_per_user_per_day:
        return False
    if requested:
        return True
    gap = persona_messages_since_last_photo(conversation.id)
    return gap is None or gap >= settings.photo_min_messages_between


def attach_photo(message_id: int, description: str) -> None:
    """Records a photo on its way for this persona message; request_photos makes it."""
    create_message_photo(message_id, description)
    log.info("message %d: photo requested: %s", message_id, description)


def request_photos(conversation: Conversation) -> bool:
    """Starts making the conversation's pending photos (unless one failed a moment ago); True while
    some are still being made."""
    making = False
    for photo in list_pending_photos(conversation.id):
        key = f"photo:{photo.message_id}"
        ensure_generated(key, done=False, generate=partial(make_photo, photo.message_id), retry_after=_RETRY_AFTER)
        making = making or job_running(key)
    return making


def make_photo(message_id: int) -> None:
    """Makes and stores one pending photo. A refusal or failed request marks it failed (the message
    just goes without it); anything else propagates to the job."""
    photo = get_message_photo(message_id)
    if photo is None or photo.status != "pending":
        return
    conversation, persona = _photo_context(message_id)
    reference = absolute(persona.avatar_file) if persona.avatar_kind == "selfie" and persona.avatar_file else None
    if reference is not None and not reference.is_file():
        reference = None
    try:
        raw = generate_image(photo_prompt(persona, photo.description, has_reference=reference is not None), reference)
    except ImageError as exc:
        log.warning("message %d: no photo - %s", message_id, exc)
        set_photo_failed(message_id, str(exc)[:500])
        return
    relative = photo_path(conversation.user_id, conversation.native_lang, persona, message_id)
    save_image(relative, to_pixel_art(raw))
    set_photo_ready(message_id, relative)
    log.info("message %d: photo ready", message_id)


def _photo_context(message_id: int) -> tuple[Conversation, Persona]:
    conversation_id = get_message_conversation_id(message_id)
    conversation = get_conversation(conversation_id) if conversation_id is not None else None
    if conversation is None:
        raise LookupError(f"photo of message {message_id} has no conversation")
    persona = get_persona(conversation.persona_id)
    if persona is None:
        raise LookupError(f"conversation {conversation.id} references a missing persona")
    return conversation, persona
