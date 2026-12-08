from __future__ import annotations

import threading
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.config import settings
from app.db.conversations import get_last_messages, list_conversations
from app.db.models import User
from app.db.personas import get_persona
from app.db.users import claim_daily_reminder, list_all_users, list_user_pairs
from app.languages import language_name
from app.logging import get_logger
from app.notifications.email import EmailNotConfiguredError, send_notification_email

log = get_logger(__name__)

# A reminder missed while the app was down still goes out when it's back - but not hours later.
_LATE_LIMIT = timedelta(hours=3)
_CHECK_INTERVAL_SECONDS = 60
_MAX_NAMES = 3


def local_now(user: User, now: datetime) -> datetime:
    return now.astimezone(ZoneInfo(user.timezone))


def _reminder_moment(user: User, day: date) -> datetime:
    return datetime.combine(day, time.fromisoformat(user.reminder_time), tzinfo=ZoneInfo(user.timezone))


def reminder_passed_today(user: User, now: datetime) -> bool:
    local = local_now(user, now)
    return local >= _reminder_moment(user, local.date())


def due_reminder_date(user: User, now: datetime) -> date | None:
    """The learner's local date if today's reminder is due now and hasn't gone out yet."""
    if not user.email or not user.reminder_enabled:
        return None
    local = local_now(user, now)
    moment = _reminder_moment(user, local.date())
    if not moment <= local < moment + _LATE_LIMIT or user.last_reminder_on == local.date().isoformat():
        return None
    return local.date()


def _waiting_persona_names(user: User) -> list[str]:
    """Personas whose message is the latest in a conversation - waiting on the learner - newest first,
    in any of their language pairs."""
    conversations = list_conversations(user.id)
    last_messages = get_last_messages([c.id for c in conversations])
    names: list[str] = []
    for conversation in conversations:
        last = last_messages.get(conversation.id)
        if last is None or last.role != "assistant":
            continue
        persona = get_persona(conversation.persona_id)
        if persona is not None and persona.name not in names:
            names.append(persona.name)
    return names


def _join_names(names: list[str]) -> str:
    shown = names[:_MAX_NAMES]
    others = len(names) - len(shown)
    if others:
        return f"{', '.join(shown)} and {others} other{'s' if others > 1 else ''}"
    return shown[0] if len(shown) == 1 else f"{', '.join(shown[:-1])} and {shown[-1]}"


def build_reminder(user: User) -> tuple[str, str]:
    """The email's subject and body."""
    targets = dict.fromkeys(language_name(pair.target_lang) for pair in list_user_pairs(user.id))
    target = " or ".join(targets)
    waiting = _waiting_persona_names(user)
    if waiting:
        who = _join_names(waiting)
        verb = "is" if len(waiting) == 1 else "are"
        subject = f"{who} {verb} waiting for your reply"
        opening = f"{who} {verb} waiting to hear back from you."
    else:
        subject = f"A little {target} today?"
        opening = f"A few messages in {target} a day is all it takes to keep it going."
    base = settings.public_url.rstrip("/")
    body = (
        f"Hi {user.display_name},\n\n"
        f"{opening}\n\n"
        f"{base}/chat\n\n"
        f"You get this reminder every day at {user.reminder_time} ({user.timezone}). To change the time or turn "
        f"it off: {base}/settings\n"
    )
    return subject, body


def send_reminder(user: User) -> None:
    """Raises EmailNotConfiguredError, or the SMTP/network error, if it can't be sent."""
    if not user.email:
        raise ValueError(f"user {user.id} has no email address")
    subject, body = build_reminder(user)
    send_notification_email(user.email, subject, body)


def send_due_reminders(now: datetime) -> int:
    """Sends every reminder due at `now`, each at most once per learner per local day (claimed in the
    database first). A failed send is logged and not retried that day."""
    sent = 0
    for user in list_all_users():
        day = due_reminder_date(user, now)
        if day is None or not claim_daily_reminder(user.id, day.isoformat()):
            continue
        try:
            send_reminder(user)
        except EmailNotConfiguredError:
            log.warning("daily reminder for user %s not sent: SMTP isn't configured (CONTXT_SMTP_* in .env)", user.id)
            continue
        except Exception:
            # One learner's failure (bad address, SMTP hiccup) must not stop the others' reminders.
            log.exception("daily reminder for user %s failed", user.id)
            continue
        sent += 1
        log.info("sent the daily reminder to user %s", user.id)
    return sent


def _run_loop(stop: threading.Event) -> None:
    while not stop.wait(_CHECK_INTERVAL_SECONDS):
        try:
            send_due_reminders(datetime.now().astimezone())
        except Exception:
            log.exception("daily reminder check failed")


def start_reminder_loop() -> threading.Event | None:
    """Checks every minute for reminders that are due, on a daemon thread. Returns the event that
    stops it, or None if the loop is disabled (tests)."""
    if not settings.reminder_loop_enabled:
        return None
    stop = threading.Event()
    threading.Thread(target=_run_loop, args=(stop,), name="daily-reminders", daemon=True).start()
    log.info("daily reminder loop started")
    return stop
