from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.templating import Jinja2Templates
from starlette.responses import RedirectResponse, Response

from app.auth.dependencies import require_user
from app.conversation.prompt import format_elapsed
from app.conversation.replies import elapsed_since, open_conversation, schedule_reply
from app.conversation.session_plan import prepare_curriculum
from app.db.conversations import (
    add_message,
    get_conversation,
    get_last_messages,
    get_messages,
    get_most_recent_conversation_with_persona,
    list_conversations,
)
from app.db.models import Conversation, Persona, User
from app.db.personas import get_beginner_teacher_persona, get_persona
from app.persona.availability import ensure_beginner_teacher, ensure_regular_roster
from app.persona.selection import is_free_now, select_persona
from app.readings.fill import request_readings
from app.routes.display import avatar_for, thread_entries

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


@router.get("/chat")
def chat_index(request: Request, user: User = Depends(require_user)) -> Response:
    if not ensure_regular_roster(user.target_lang):
        return templates.TemplateResponse(request, "generating.html", {})
    prepare_curriculum(user)

    conversations = list_conversations(user.id)
    last_messages = get_last_messages([c.id for c in conversations])
    personas = {persona_id: get_persona(persona_id) for persona_id in {c.persona_id for c in conversations}}
    rows = []
    for conversation in conversations:
        persona = personas.get(conversation.persona_id)
        last = last_messages.get(conversation.id)
        if conversation.reply_status == "pending":
            preview = "typing…"
        elif last is None:
            preview = ""
        else:
            preview = ("You: " if last.role == "user" else "") + last.text
        since = elapsed_since(last.created_at if last is not None else conversation.started_at)
        is_teacher = persona is not None and persona.is_beginner_teacher
        rows.append(
            {
                "id": conversation.id,
                "persona_name": _persona_name(persona),
                "avatar": avatar_for(_persona_name(persona)),
                "is_teacher": is_teacher,
                "available": persona is not None and not is_teacher and is_free_now(persona),
                # The persona wrote last: the learner's turn.
                "waiting": conversation.reply_status != "pending" and last is not None and last.role == "assistant",
                "pending": conversation.reply_status == "pending",
                "preview": preview if len(preview) <= _PREVIEW_LENGTH else preview[: _PREVIEW_LENGTH - 1] + "…",
                "when": format_elapsed(since) if since is not None else "",
            }
        )

    friends = [p for p in personas.values() if p is not None and not p.is_beginner_teacher]
    return templates.TemplateResponse(
        request,
        "chat_index.html",
        {
            "rows": rows,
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
    existing = get_most_recent_conversation_with_persona(user.id, teacher.id)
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


def _thread_context(conversation: Conversation, user: User) -> dict[str, object]:
    help_option, readings_pending = request_readings(conversation, user)
    messages = get_messages(conversation.id, help_option.key if help_option is not None else None)
    return {
        "conversation": conversation,
        "entries": thread_entries(messages, user.timezone),
        "persona_name": _persona_name(get_persona(conversation.persona_id)),
        "readings_pending": readings_pending,
    }


@router.get("/chat/{conversation_id}")
def chat_view(request: Request, conversation_id: int, user: User = Depends(require_user)) -> Response:
    conversation = _owned_conversation(conversation_id, user)
    if conversation is None:
        return _redirect("/chat")
    persona = get_persona(conversation.persona_id)
    return templates.TemplateResponse(
        request,
        "chat.html",
        {
            **_thread_context(conversation, user),
            "avatar": avatar_for(_persona_name(persona)),
            "persona_status": _persona_status(persona),
            "max_length": MAX_MESSAGE_LENGTH,
        },
    )


@router.get("/chat/{conversation_id}/thread")
def chat_thread(request: Request, conversation_id: int, user: User = Depends(require_user)) -> Response:
    """The message list alone - polled by the chat page while a reply is on its way."""
    conversation = _owned_conversation(conversation_id, user)
    if conversation is None:
        return Response(status_code=404)
    return templates.TemplateResponse(request, "_thread.html", _thread_context(conversation, user))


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
