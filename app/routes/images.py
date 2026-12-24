"""Serves generated images to logged-in users: persona avatars to anyone, a conversation's photos
only to the learner it belongs to."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from starlette.responses import FileResponse, Response

from app.auth.dependencies import require_user
from app.db.models import User
from app.db.personas import get_persona
from app.db.photos import get_message_photo, get_photo_owner
from app.images.storage import absolute

router = APIRouter()

_CACHE = {"Cache-Control": "private, max-age=604800"}


def _file(relative: str | None) -> Response:
    if relative is None:
        return Response(status_code=404)
    path = absolute(relative)
    if not path.is_file():
        return Response(status_code=404)
    return FileResponse(path, media_type="image/png", headers=_CACHE)


@router.get("/images/persona/{persona_id}")
def persona_avatar(persona_id: int, user: User = Depends(require_user)) -> Response:
    persona = get_persona(persona_id)
    return _file(persona.avatar_file if persona is not None else None)


@router.get("/images/chat/{message_id}")
def chat_photo(message_id: int, user: User = Depends(require_user)) -> Response:
    if get_photo_owner(message_id) != user.id:
        return Response(status_code=404)
    photo = get_message_photo(message_id)
    return _file(photo.file if photo is not None and photo.status == "ready" else None)
