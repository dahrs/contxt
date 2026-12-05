"""Gives persona messages the learner's chosen reading help, in the background.

New messages get it right after they're delivered, without holding up the message. A conversation's
recent messages that lack it (help just switched on or changed, or the options weren't ready yet) are
filled in when the page asks for them. The chat page keeps polling while that's under way.
"""

from __future__ import annotations

from datetime import timedelta

from app.background import ensure_generated, job_running
from app.db.conversations import get_messages_missing_readings, set_message_readings
from app.db.models import Conversation, ReadingHelpOption, User
from app.llm import get_llm_client
from app.logging import get_logger
from app.readings.annotate import annotate
from app.readings.options import chosen_help, ensure_help_options

log = get_logger(__name__)

# How far back a conversation gets help when it's switched on; older messages stay plain.
_RECENT_MESSAGES = 40
_RETRY_AFTER = timedelta(minutes=5)


def _job_key(conversation_id: int) -> str:
    return f"readings:{conversation_id}"


def _options_job_key(user: User) -> str:
    return f"reading_help:{user.native_lang}:{user.target_lang}"


def request_readings(conversation: Conversation, user: User) -> tuple[ReadingHelpOption | None, bool]:
    """The help this learner sees, and whether some of it is still on its way. Starts the work if
    recent persona messages lack it (unless it failed a moment ago)."""
    options = ensure_help_options(user.native_lang, user.target_lang)
    if options is None:
        return None, job_running(_options_job_key(user))
    option = chosen_help(user, options)
    if option is None or not get_messages_missing_readings(conversation.id, option.key, 1):
        return option, False
    key = _job_key(conversation.id)
    ensure_generated(key, done=False, generate=lambda: _fill(conversation.id, user, option), retry_after=_RETRY_AFTER)
    return option, job_running(key)


def _fill(conversation_id: int, user: User, option: ReadingHelpOption) -> None:
    messages = get_messages_missing_readings(conversation_id, option.key, _RECENT_MESSAGES)
    results = annotate(get_llm_client(), user.native_lang, user.target_lang, option, [m.text for m in messages])
    for message, spans in zip(messages, results, strict=True):
        set_message_readings(message.id, option.key, spans)
    log.info("added %s help to %d message(s) in conversation %d", option.key, len(messages), conversation_id)
