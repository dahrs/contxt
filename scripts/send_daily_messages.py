from __future__ import annotations

from datetime import UTC, datetime

from app.config import settings
from app.conversation.replies import elapsed_since, open_conversation, run_reply_job
from app.db.connection import init_db
from app.db.conversations import claim_reply, get_conversation, list_conversations
from app.db.models import User
from app.db.users import list_all_users, set_last_proactive_sent_at
from app.logging import configure_logging, get_logger
from app.notifications.email import EmailNotConfiguredError, send_notification_email
from app.persona.selection import select_proactive_persona

log = get_logger(__name__)


def _due_for_outreach(user: User) -> bool:
    if not list_conversations(user.id):
        return False  # nothing to rekindle for someone who's never talked to anyone
    gap = elapsed_since(user.last_proactive_sent_at)
    return gap is None or gap.total_seconds() / 3600 >= settings.proactive_min_gap_hours


def _notify_by_email(email: str | None, persona_name: str) -> None:
    if email is None:
        return
    try:
        send_notification_email(
            email, f"{persona_name} sent you a message on contxt", f"{persona_name} just reached out - come say hi!"
        )
    except EmailNotConfiguredError:
        log.debug("skipping email notification - SMTP not configured")


def _reach_out(user: User) -> bool:
    persona = select_proactive_persona(user)
    if persona is None:
        return False  # nobody in their top circle is free this hour - expected
    conversation = open_conversation(user, persona, is_proactive=True)
    if claim_reply(conversation.id):
        run_reply_job(conversation.id)
    delivered = get_conversation(conversation.id)
    if delivered is None or delivered.reply_status == "failed":
        log.warning("proactive opener for user %s failed; the conversation shows a retry", user.id)
        return False
    set_last_proactive_sent_at(user.id, datetime.now(UTC).isoformat())
    _notify_by_email(user.email, persona.name)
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
    print(f"Sent {sent} proactive message(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
