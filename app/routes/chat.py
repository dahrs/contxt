from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.templating import Jinja2Templates
from starlette.responses import RedirectResponse, Response

from app.auth.dependencies import require_user
from app.conversation.prompt import format_elapsed
from app.conversation.replies import change_conversation_level, elapsed_since, open_conversation, schedule_reply
from app.conversation.session_plan import prepare_curriculum
from app.curriculum.levels import PROFICIENCY_LEVELS, parse_proficiency
from app.db.conversations import (
    add_message,
    delete_conversation,
    get_conversation,
    get_last_messages,
    get_messages,
    get_most_recent_conversation_with_persona,
    list_conversations,
)
from app.db.models import Conversation, Persona, User
from app.db.persona_memory import forget_learner
from app.db.personas import get_beginner_teacher_persona, get_persona
from app.db.users import get_user_for_pair, switch_pair
from app.images.avatars import request_avatar
from app.images.photos import request_photos
from app.images.storage import delete_chat_photos
from app.languages import language_name
from app.logging import get_logger
from app.persona.availability import ensure_beginner_teacher, ensure_regular_roster
from app.persona.selection import is_free_now, select_persona
from app.readings.fill import request_readings
from app.routes.display import Avatar, avatar_for, thread_entries
from app.routes.languages import pair_tabs

log = get_logger(__name__)
router = APIRouter()
templates = Jinja2Templates(directory="frontend/templates")

MAX_MESSAGE_LENGTH = 2000
_PREVIEW_LENGTH = 90


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url=url, status_code=303)


def _is_fetch(request: Request) -> bool:
    return request.headers.get("X-Requested-With") == "fetch"


def _owned_conversation(conversation_id: int, user: User) -> Conversation | None:
    conversation = get_conversation(conversation_id)
    return conversation if conversation is not None and conversation.user_id == user.id else None


def _persona_name(persona: Persona | None) -> str:
    return persona.name if persona is not None else "Unknown"


def _avatar(persona: Persona | None) -> Avatar:
    """The persona's picture if it has one - otherwise their initials, while the picture is made."""
    if persona is None:
        return avatar_for(_persona_name(persona))
    if persona.avatar_file is None:
        request_avatar(persona)
        return avatar_for(persona.name)
    return avatar_for(persona.name, f"/images/persona/{persona.id}")


@router.get("/chat")
def chat_index(request: Request, user: User = Depends(require_user)) -> Response:
    if not ensure_regular_roster(user.target_lang):
        return templates.TemplateResponse(
            request,
            "generating.html",
            {"language": language_name(user.target_lang), "pairs": pair_tabs(user, set())},
        )
    prepare_curriculum(user)

    # Every pair's conversations, to mark the other pairs where it's the learner's turn.
    conversations = list_conversations(user.id)
    last_messages = get_last_messages([c.id for c in conversations])
    personas = {persona_id: get_persona(persona_id) for persona_id in {c.persona_id for c in conversations}}
    current_ids = {c.id for c in list_conversations(user.id, (user.native_lang, user.target_lang))}
    waiting_pairs: set[tuple[str, str]] = set()
    rows = []
    for conversation in conversations:
        persona = personas.get(conversation.persona_id)
        last = last_messages.get(conversation.id)
        if persona is None or conversation.id not in current_ids:
            if persona is not None and last is not None and last.role == "assistant":
                waiting_pairs.add((conversation.native_lang, persona.target_lang))
            continue
        if conversation.reply_status == "pending":
            preview = "typing…"
        elif last is None:
            preview = ""
        else:
            preview = ("You: " if last.role == "user" else "") + (last.text or "📷 Photo")
        since = elapsed_since(last.created_at if last is not None else conversation.started_at)
        is_teacher = persona is not None and persona.is_beginner_teacher
        rows.append(
            {
                "id": conversation.id,
                "persona_name": _persona_name(persona),
                "avatar": _avatar(persona),
                "is_teacher": is_teacher,
                "available": persona is not None and not is_teacher and is_free_now(persona),
                # The persona wrote last: the learner's turn.
                "waiting": conversation.reply_status != "pending" and last is not None and last.role == "assistant",
                "pending": conversation.reply_status == "pending",
                "preview": preview if len(preview) <= _PREVIEW_LENGTH else preview[: _PREVIEW_LENGTH - 1] + "…",
                "when": format_elapsed(since) if since is not None else "",
            }
        )

    friends = [
        p
        for p in (personas.get(c.persona_id) for c in conversations if c.id in current_ids)
        if p is not None and not p.is_beginner_teacher
    ]
    friends = list({p.id: p for p in friends}.values())
    return templates.TemplateResponse(
        request,
        "chat_index.html",
        {
            "rows": rows,
            "pairs": pair_tabs(user, waiting_pairs),
            "language": language_name(user.target_lang),
            "refresh_soon": any(row["pending"] for row in rows),
            "available_now": sorted(p.name for p in friends if is_free_now(p)),
            "probably_busy": sorted(p.name for p in friends if not is_free_now(p)),
        },
    )


@router.post("/chat/new")
def chat_new(user: User = Depends(require_user)) -> RedirectResponse:
    if not ensure_regular_roster(user.target_lang):
        return _redirect("/chat")
    conversation = open_conversation(user, select_persona(user))
    schedule_reply(conversation.id)
    return _redirect(f"/chat/{conversation.id}")


@router.post("/chat/teacher")
def chat_teacher(user: User = Depends(require_user)) -> RedirectResponse:
    """The beginner-teacher is a standing thread: reopen it rather than starting a new one each time."""
    if not ensure_beginner_teacher(user.target_lang):
        return _redirect("/chat")
    teacher = get_beginner_teacher_persona(user.target_lang)
    if teacher is None:
        return _redirect("/chat")
    existing = get_most_recent_conversation_with_persona(user.id, teacher.id, native_lang=user.native_lang)
    if existing is not None:
        return _redirect(f"/chat/{existing.id}")
    conversation = open_conversation(user, teacher)
    schedule_reply(conversation.id)
    return _redirect(f"/chat/{conversation.id}")


def _persona_status(persona: Persona | None) -> str:
    if persona is None:
        return ""
    if persona.is_beginner_teacher:
        return "your teacher"
    return "around now" if is_free_now(persona) else "probably busy"


def _learner(user: User, conversation: Conversation, persona: Persona | None) -> User:
    """The user as a learner of the conversation's pair (its reading help, ...)."""
    if persona is None or (conversation.native_lang, persona.target_lang) == (user.native_lang, user.target_lang):
        return user
    return get_user_for_pair(user.id, conversation.native_lang, persona.target_lang) or user


def _thread_context(conversation: Conversation, user: User, persona: Persona | None) -> dict[str, object]:
    learner = _learner(user, conversation, persona)
    help_option, readings_pending = request_readings(conversation, learner)
    messages = get_messages(conversation.id, help_option.key if help_option is not None else None)
    return {
        "conversation": conversation,
        "entries": thread_entries(messages, user.timezone),
        "persona_name": _persona_name(persona),
        "readings_pending": readings_pending,
        "photos_pending": request_photos(conversation),
    }


@router.get("/chat/{conversation_id}")
def chat_view(request: Request, conversation_id: int, user: User = Depends(require_user)) -> Response:
    conversation = _owned_conversation(conversation_id, user)
    if conversation is None:
        return _redirect("/chat")
    persona = get_persona(conversation.persona_id)
    if persona is not None and (conversation.native_lang, persona.target_lang) != (user.native_lang, user.target_lang):
        # Opened from elsewhere (a link, the back button): going back leads to this pair's list.
        switch_pair(user.id, conversation.native_lang, persona.target_lang)
    return templates.TemplateResponse(
        request,
        "chat.html",
        {
            **_thread_context(conversation, user, persona),
            "avatar": _avatar(persona),
            "persona_status": _persona_status(persona),
            "max_length": MAX_MESSAGE_LENGTH,
            "levels": PROFICIENCY_LEVELS,
            "own_level": PROFICIENCY_LEVELS[_learner(user, conversation, persona).proficiency],
        },
    )


@router.get("/chat/{conversation_id}/thread")
def chat_thread(request: Request, conversation_id: int, user: User = Depends(require_user)) -> Response:
    """The message list alone - polled by the chat page while a reply is on its way."""
    conversation = _owned_conversation(conversation_id, user)
    if conversation is None:
        return Response(status_code=404)
    return templates.TemplateResponse(
        request, "_thread.html", _thread_context(conversation, user, get_persona(conversation.persona_id))
    )


@router.post("/chat/{conversation_id}/message")
def chat_send(
    request: Request, conversation_id: int, text: str = Form(""), user: User = Depends(require_user)
) -> Response:
    conversation = _owned_conversation(conversation_id, user)
    if conversation is None:
        return Response(status_code=404) if _is_fetch(request) else _redirect("/chat")
    text = text.strip()[:MAX_MESSAGE_LENGTH]
    if text:
        add_message(conversation_id, "user", text)
        schedule_reply(conversation_id)
    return Response(status_code=204) if _is_fetch(request) else _redirect(f"/chat/{conversation_id}")


@router.post("/chat/{conversation_id}/retry")
def chat_retry(request: Request, conversation_id: int, user: User = Depends(require_user)) -> Response:
    conversation = _owned_conversation(conversation_id, user)
    if conversation is None:
        return Response(status_code=404) if _is_fetch(request) else _redirect("/chat")
    if conversation.reply_status == "failed":
        schedule_reply(conversation_id)
    return Response(status_code=204) if _is_fetch(request) else _redirect(f"/chat/{conversation_id}")


@router.post("/chat/{conversation_id}/level")
def chat_level(conversation_id: int, proficiency: str = Form(""), user: User = Depends(require_user)) -> Response:
    """Sets a level for this conversation alone; an empty value puts it back on the learner's own."""
    conversation = _owned_conversation(conversation_id, user)
    if conversation is None:
        return _redirect("/chat")
    level = parse_proficiency(proficiency)
    if proficiency and level is None:
        return _redirect(f"/chat/{conversation_id}")
    if level != conversation.proficiency:
        change_conversation_level(conversation, level)
    return _redirect(f"/chat/{conversation_id}")


@router.get("/chat/{conversation_id}/delete")
def chat_delete_confirm(request: Request, conversation_id: int, user: User = Depends(require_user)) -> Response:
    conversation = _owned_conversation(conversation_id, user)
    if conversation is None:
        return _redirect("/chat")
    persona = get_persona(conversation.persona_id)
    return templates.TemplateResponse(
        request,
        "delete_conversation.html",
        {
            "conversation": conversation,
            "persona_name": _persona_name(persona),
            "avatar": _avatar(persona),
            "is_teacher": persona is not None and persona.is_beginner_teacher,
        },
    )


@router.post("/chat/{conversation_id}/delete")
def chat_delete(conversation_id: int, forget: bool = Form(False), user: User = Depends(require_user)) -> Response:
    """Deletes the conversation; the learner's progress stays. With `forget`, the persona's memory of
    the learner is emptied too."""
    conversation = _owned_conversation(conversation_id, user)
    if conversation is None:
        return _redirect("/chat")
    delete_conversation(conversation.id)
    persona = get_persona(conversation.persona_id)
    if persona is not None:
        delete_chat_photos(user.id, conversation.native_lang, persona)
    if forget:
        forget_learner(user.id, conversation.persona_id)
    log.info(
        "user %s deleted conversation %s with persona %s%s",
        user.id,
        conversation.id,
        conversation.persona_id,
        " and made the persona forget them" if forget else "",
    )
    return _redirect("/chat")
