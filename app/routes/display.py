"""Small view helpers shared by the page routes: avatars and the shape of a message thread."""

from __future__ import annotations

import zlib
from dataclasses import dataclass
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from app.db.models import Message


@dataclass(frozen=True)
class Avatar:
    initials: str
    hue: int  # 0-359, stable per name, so a persona keeps its colour everywhere
    image_url: str | None = None  # the persona's picture, once made; initials until then


def avatar_for(name: str, image_url: str | None = None) -> Avatar:
    words = [w for w in name.replace("-", " ").split() if w]
    initials = "".join(w[0] for w in words[:2]).upper() or "?"
    return Avatar(initials=initials, hue=zlib.crc32(name.encode()) % 360, image_url=image_url)


@dataclass(frozen=True)
class ThreadEntry:
    message: Message
    day_label: str | None  # set on the first message of each local day
    time: str  # local HH:MM
    starts_group: bool  # first of a run from the same sender
    ends_group: bool  # last of that run - where the time is shown


def _day_label(day: date, today: date) -> str:
    delta = (today - day).days
    if delta == 0:
        return "Today"
    if delta == 1:
        return "Yesterday"
    if 1 < delta < 7:
        return day.strftime("%A")
    return day.strftime("%a %-d %b" if day.year == today.year else "%a %-d %b %Y")


def thread_entries(messages: list[Message], timezone: str, now: datetime | None = None) -> list[ThreadEntry]:
    """Messages with what the page needs around them: day separators, local times, sender runs."""
    zone = ZoneInfo(timezone)
    today = (now or datetime.now(UTC)).astimezone(zone).date()
    moments = [datetime.fromisoformat(m.created_at).astimezone(zone) for m in messages]
    entries: list[ThreadEntry] = []
    for i, (message, moment) in enumerate(zip(messages, moments, strict=True)):
        new_day = i == 0 or moments[i - 1].date() != moment.date()
        next_new_day = i + 1 == len(messages) or moments[i + 1].date() != moment.date()
        entries.append(
            ThreadEntry(
                message=message,
                day_label=_day_label(moment.date(), today) if new_day else None,
                time=moment.strftime("%H:%M"),
                starts_group=new_day or messages[i - 1].role != message.role,
                ends_group=next_new_day or messages[i + 1].role != message.role,
            )
        )
    return entries
