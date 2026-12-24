from __future__ import annotations

from datetime import UTC, datetime

from app.background import wait_for_background
from app.config import settings
from app.conversation.replies import elapsed_since, open_conversation, run_reply_job
from app.db.connection import init_db
from app.db.conversations import (
    claim_reply,
    get_conversation,
    get_last_user_message_at,
    get_most_recent_conversation_with_persona,
    list_conversations,
)
from app.db.models import User
from app.db.users import get_user_for_pair, list_all_users, set_last_proactive_sent_at
from app.logging import configure_logging, get_logger
from app.persona.selection import select_proactive_persona

log = get_logger(__name__)

# Reading help and photos for the messages just sent are made in the background; give them time to finish.
_BACKGROUND_WAIT_SECONDS = 300


def _due_for_outreach(user: User) -> bool:
    if not list_conversations(user.id):
        return False  # nothing to rekindle for someone who's never talked to anyone
    if user.last_proactive_sent_at is not None:
        last_written = get_last_user_message_at(user.id)
        if last_written is None or datetime.fromisoformat(last_written) < datetime.fromisoformat(
            user.last_proactive_sent_at
        ):
            return False  # they haven't written to anyone since the last one: don't pile up messages
    gap = elapsed_since(user.last_proactive_sent_at)
    return gap is None or gap.total_seconds() / 3600 >= settings.proactive_min_gap_hours


def _reach_out(user: User) -> bool:
    persona = select_proactive_persona(user)
    if persona is None:
        return False  # nobody in their top circle is free this hour - expected
    # The persona may belong to another of the learner's pairs than the one they're on: the one they
    # last talked in.
    last = get_most_recent_conversation_with_persona(user.id, persona.id)
    learner = get_user_for_pair(user.id, last.native_lang, persona.target_lang) if last is not None else None
    if learner is None:
        raise LookupError(f"user {user.id} has no pair to talk to persona {persona.id} in")
    conversation = open_conversation(learner, persona, is_proactive=True)  # their thread, picked back up
    if not claim_reply(conversation.id):
        return False  # a reply is already on its way in that thread
    run_reply_job(conversation.id)
    delivered = get_conversation(conversation.id)
    if delivered is None or delivered.reply_status == "failed":
        log.warning("proactive opener for user %s failed; the conversation shows a retry", user.id)
        return False
    set_last_proactive_sent_at(user.id, datetime.now(UTC).isoformat())
    log.info("sent proactive message from persona %s to user %s", persona.id, user.id)
    return True


def main() -> int:
    configure_logging()
    init_db()
    sent = 0
    for user in list_all_users():
        try:
            if _due_for_outreach(user) and _reach_out(user):
                sent += 1
        except Exception:
            # One user's failure must not abort the batch.
            log.exception("failed to process proactive outreach for user %s", user.id)
    wait_for_background(_BACKGROUND_WAIT_SECONDS)
    print(f"Sent {sent} proactive message(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
