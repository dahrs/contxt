from __future__ import annotations

import sqlite3

from app.config import settings
from app.db.connection import get_connection
from app.db.models import Proficiency, User, UserPair, UserSettings

# A new user has no conversation history yet to infer real interests from (see
# app.persona.memory.sync_after_conversation, the only other writer of interests) - select_topic
# requires a non-empty set, so every user starts with this generic, broadly-applicable seed. Real
# engagement signal takes over and reweights/extends it from their first conversation onward.
_DEFAULT_INTERESTS: dict[str, float] = {"travel": 1.0, "food": 1.0, "movies": 1.0, "music": 1.0, "daily life": 1.0}


# A user row joined with one of their language pairs: the one they're on, or a given one.
_USER_AS_LEARNER = (
    "SELECT u.*, l.native_lang AS learning_native, l.target_lang AS learning_target, l.proficiency, "
    "l.reading_help, l.strictness FROM users u JOIN user_pairs l ON l.user_id = u.id"
)
_CURRENT_PAIR = " AND l.native_lang = u.native_lang AND l.target_lang = u.target_lang"


def _row_to_user(row: sqlite3.Row) -> User:
    return User(
        id=row["id"],
        username=row["username"],
        password_hash=row["password_hash"],
        display_name=row["display_name"],
        native_lang=row["learning_native"],
        target_lang=row["learning_target"],
        proficiency=row["proficiency"],
        email=row["email"],
        last_proactive_sent_at=row["last_proactive_sent_at"],
        reading_help=row["reading_help"],
        strictness=row["strictness"],
        reminder_enabled=bool(row["reminder_enabled"]),
        reminder_time=row["reminder_time"],
        timezone=row["timezone"] or settings.resolved_default_timezone,
        last_reminder_on=row["last_reminder_on"],
        created_at=row["created_at"],
    )


def create_user(
    username: str,
    password_hash: str,
    display_name: str,
    native_lang: str,
    target_lang: str,
    proficiency: Proficiency = "beginner",
    email: str | None = None,
) -> User:
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO users (username, password_hash, display_name, native_lang, target_lang, email) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (username, password_hash, display_name, native_lang, target_lang, email),
        )
        user_id = cur.lastrowid
        if user_id is None:
            raise RuntimeError("insert into users did not return a row id")
        conn.execute(
            "INSERT INTO user_pairs (user_id, native_lang, target_lang, proficiency) VALUES (?, ?, ?, ?)",
            (user_id, native_lang, target_lang, proficiency),
        )
    user = get_user_by_id(user_id)
    if user is None:
        raise RuntimeError(f"failed to read back newly created user {user_id}")
    set_interests(user_id, _DEFAULT_INTERESTS)
    return user


def get_user_by_username(username: str) -> User | None:
    with get_connection() as conn:
        row = conn.execute(f"{_USER_AS_LEARNER}{_CURRENT_PAIR} WHERE u.username = ?", (username,)).fetchone()
    return _row_to_user(row) if row is not None else None


def get_user_by_id(user_id: int) -> User | None:
    """The learner as a learner of the pair they're on."""
    with get_connection() as conn:
        row = conn.execute(f"{_USER_AS_LEARNER}{_CURRENT_PAIR} WHERE u.id = ?", (user_id,)).fetchone()
    return _row_to_user(row) if row is not None else None


def get_user_for_pair(user_id: int, native_lang: str, target_lang: str) -> User | None:
    """The learner as a learner of that pair, whichever pair they're on - for work on a conversation in
    it. None if they don't learn it."""
    with get_connection() as conn:
        row = conn.execute(
            f"{_USER_AS_LEARNER} AND l.native_lang = ? AND l.target_lang = ? WHERE u.id = ?",
            (native_lang, target_lang, user_id),
        ).fetchone()
    return _row_to_user(row) if row is not None else None


def list_user_pairs(user_id: int) -> list[UserPair]:
    """In the order they were added."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM user_pairs WHERE user_id = ? ORDER BY added_at, rowid", (user_id,)
        ).fetchall()
    return [
        UserPair(
            native_lang=row["native_lang"],
            target_lang=row["target_lang"],
            proficiency=row["proficiency"],
            reading_help=row["reading_help"],
            strictness=row["strictness"],
            added_at=row["added_at"],
        )
        for row in rows
    ]


def add_user_pair(user_id: int, native_lang: str, target_lang: str, *, proficiency: Proficiency) -> None:
    """Raises ValueError if they already learn that pair."""
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO user_pairs (user_id, native_lang, target_lang, proficiency) VALUES (?, ?, ?, ?)",
            (user_id, native_lang, target_lang, proficiency),
        )
        if cur.rowcount != 1:
            raise ValueError(f"user {user_id} already learns {native_lang!r} -> {target_lang!r}")


def switch_pair(user_id: int, native_lang: str, target_lang: str) -> None:
    """Puts the learner on another of their pairs. Raises ValueError if they don't learn it."""
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE users SET native_lang = ?, target_lang = ? WHERE id = ? AND EXISTS "
            "(SELECT 1 FROM user_pairs WHERE user_id = ? AND native_lang = ? AND target_lang = ?)",
            (native_lang, target_lang, user_id, user_id, native_lang, target_lang),
        )
        if cur.rowcount != 1:
            raise ValueError(f"user {user_id} doesn't learn {native_lang!r} -> {target_lang!r}")


def set_interests(user_id: int, topics_with_weight: dict[str, float]) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM interests WHERE user_id = ?", (user_id,))
        conn.executemany(
            "INSERT INTO interests (user_id, topic, weight) VALUES (?, ?, ?)",
            [(user_id, topic, weight) for topic, weight in topics_with_weight.items()],
        )


def get_interests(user_id: int) -> dict[str, float]:
    with get_connection() as conn:
        rows = conn.execute("SELECT topic, weight FROM interests WHERE user_id = ?", (user_id,)).fetchall()
    return {row["topic"]: row["weight"] for row in rows}


def list_all_users() -> list[User]:
    with get_connection() as conn:
        rows = conn.execute(f"{_USER_AS_LEARNER}{_CURRENT_PAIR} ORDER BY u.id").fetchall()
    return [_row_to_user(row) for row in rows]


def set_last_proactive_sent_at(user_id: int, timestamp: str) -> None:
    with get_connection() as conn:
        conn.execute("UPDATE users SET last_proactive_sent_at = ? WHERE id = ?", (timestamp, user_id))


def update_user_settings(user_id: int, changes: UserSettings, *, skip_reminder_on: str | None = None) -> None:
    """Saves what the learner can change in Settings - the reading help, level and strictness for the
    pair they're on.
    `skip_reminder_on` (a local date) marks that day's reminder as done, so a reminder time moved to
    earlier today doesn't fire straight away."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE users SET display_name = ?, email = ?, reminder_enabled = ?, reminder_time = ?, timezone = ?, "
            "last_reminder_on = COALESCE(?, last_reminder_on) WHERE id = ?",
            (
                changes.display_name,
                changes.email,
                changes.reminder_enabled,
                changes.reminder_time,
                changes.timezone,
                skip_reminder_on,
                user_id,
            ),
        )
        conn.execute(
            "UPDATE user_pairs SET reading_help = ?, proficiency = ?, strictness = ? "
            "WHERE user_id = ? AND (native_lang, target_lang) = "
            "(SELECT native_lang, target_lang FROM users WHERE id = ?)",
            (changes.reading_help, changes.proficiency, changes.strictness, user_id, user_id),
        )


def claim_daily_reminder(user_id: int, local_date: str) -> bool:
    """True exactly once per learner and local date: whoever claims it sends that day's reminder."""
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE users SET last_reminder_on = ? "
            "WHERE id = ? AND (last_reminder_on IS NULL OR last_reminder_on != ?)",
            (local_date, user_id, local_date),
        )
        return cur.rowcount == 1
