from __future__ import annotations

import smtplib
from datetime import datetime

from fastapi import APIRouter, Depends, Form, Request
from pydantic import ValidationError
from starlette.responses import RedirectResponse, Response

from app.auth.dependencies import require_user
from app.conversation.mistakes import STRICTNESS_LEVELS
from app.curriculum.levels import PROFICIENCY_LEVELS, parse_proficiency
from app.db.models import READING_HELP_OFF, ReadingHelpOption, User, UserSettings, timezone_names
from app.db.users import list_user_pairs, update_user_settings
from app.logging import get_logger
from app.notifications.email import EmailNotConfiguredError
from app.notifications.reminders import local_now, reminder_passed_today, send_reminder
from app.readings.options import chosen_help, ensure_help_options
from app.routes.languages import pair_name
from app.routes.templating import templates

log = get_logger(__name__)
router = APIRouter()

_TEST_EMAIL_NOTICES: dict[str, tuple[str, bool]] = {
    "sent": ("Test email sent - check your inbox (and the spam folder, the first time).", False),
    "noemail": ("Add an email address first.", True),
    "notconfigured": ("Email isn't set up on the server yet.", True),
    "failed": ("The test email couldn't be sent. Check the address, or try again in a moment.", True),
}


def _form_values(user: User, options: list[ReadingHelpOption] | None) -> dict[str, object]:
    shown = chosen_help(user, options) if options is not None else None
    return {
        "display_name": user.display_name,
        "email": user.email or "",
        "reminder_enabled": user.reminder_enabled,
        "reminder_time": user.reminder_time,
        "timezone": user.timezone,
        "reading_help": shown.key if shown is not None else READING_HELP_OFF,
        "proficiency": user.proficiency,
        "strictness": user.strictness,
    }


def _page(
    request: Request,
    user: User,
    *,
    form: dict[str, object],
    errors: list[str] | None = None,
    notice: tuple[str, bool] | None = None,
    options: list[ReadingHelpOption] | None,
    status_code: int = 200,
) -> Response:
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "user": user,
            "form": form,
            "errors": errors or [],
            "notice": notice,
            "languages": pair_name(user.native_lang, user.target_lang),
            "learning": [pair_name(pair.native_lang, pair.target_lang) for pair in list_user_pairs(user.id)],
            "reading_options": options,
            "levels": PROFICIENCY_LEVELS,
            "strictness_levels": STRICTNESS_LEVELS,
            "timezones": timezone_names(),
        },
        status_code=status_code,
    )


@router.get("/settings")
def settings_page(
    request: Request, saved: bool = False, test: str = "", user: User = Depends(require_user)
) -> Response:
    notice = ("Saved.", False) if saved else _TEST_EMAIL_NOTICES.get(test)
    options = ensure_help_options(user.native_lang, user.target_lang)
    return _page(request, user, form=_form_values(user, options), notice=notice, options=options)


@router.post("/settings")
def settings_submit(
    request: Request,
    display_name: str = Form(""),
    email: str = Form(""),
    reminder_enabled: bool = Form(False),
    reminder_time: str = Form(""),
    timezone: str = Form(""),
    reading_help: str = Form(""),
    proficiency: str = Form(""),
    strictness: str = Form(""),
    user: User = Depends(require_user),
) -> Response:
    options = ensure_help_options(user.native_lang, user.target_lang)
    errors: list[str] = []
    chosen: str | None = reading_help
    if options is None or not reading_help:
        chosen = user.reading_help  # the options weren't on the page: keep what's stored
    elif reading_help != READING_HELP_OFF and reading_help not in {option.key for option in options}:
        errors.append("Please pick one of the reading help options.")
    level = parse_proficiency(proficiency) if proficiency else user.proficiency
    if level is None:
        errors.append("Please pick your level.")
    picky = strictness or user.strictness
    if picky not in STRICTNESS_LEVELS:
        errors.append("Please pick how strict corrections should be.")
        picky = user.strictness
    form: dict[str, object] = {
        "display_name": display_name,
        "email": email,
        "reminder_enabled": reminder_enabled,
        "reminder_time": reminder_time,
        "timezone": timezone,
        "reading_help": chosen,
        "proficiency": level or user.proficiency,
        "strictness": picky,
    }
    try:
        changes = UserSettings.model_validate(form)
    except ValidationError as exc:
        errors += [str(error["ctx"]["error"]) if "ctx" in error else error["msg"] for error in exc.errors()]
    if errors:
        return _page(request, user, form=form, errors=errors, options=options, status_code=400)

    update_user_settings(user.id, changes, skip_reminder_on=_skip_today(user, changes))
    return RedirectResponse(url="/settings?saved=1", status_code=303)


def _skip_today(user: User, changes: UserSettings) -> str | None:
    """A new reminder schedule takes effect from its next occurrence: if the new time has already
    passed today, today's reminder is marked done rather than firing the moment it's saved."""
    schedule_changed = (changes.reminder_enabled, changes.reminder_time, changes.timezone) != (
        user.reminder_enabled,
        user.reminder_time,
        user.timezone,
    )
    if not schedule_changed or not changes.reminder_enabled:
        return None
    updated = user.model_copy(update={"reminder_time": changes.reminder_time, "timezone": changes.timezone})
    now = datetime.now().astimezone()
    return local_now(updated, now).date().isoformat() if reminder_passed_today(updated, now) else None


@router.post("/settings/test-email")
def settings_test_email(user: User = Depends(require_user)) -> RedirectResponse:
    if not user.email:
        result = "noemail"
    else:
        try:
            send_reminder(user)
            result = "sent"
        except EmailNotConfiguredError:
            log.warning("test email for user %s not sent: SMTP isn't configured", user.id)
            result = "notconfigured"
        except (smtplib.SMTPException, OSError):
            log.exception("test email for user %s failed", user.id)
            result = "failed"
    return RedirectResponse(url=f"/settings?test={result}", status_code=303)
