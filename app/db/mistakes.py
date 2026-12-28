"""A learner's recurring mistakes, per language pair (see app/conversation/mistakes.py for how they're used)."""

from __future__ import annotations

import sqlite3

from app.db.connection import get_connection
from app.db.models import LearnerMistake, MistakeOutcome, MistakeStage


def _row_to_mistake(row: sqlite3.Row) -> LearnerMistake:
    return LearnerMistake(
        id=row["id"],
        user_id=row["user_id"],
        native_lang=row["native_lang"],
        target_lang=row["target_lang"],
        label=row["label"],
        category=row["category"],
        wrong=row["wrong"],
        right=row["right"],
        stage=row["stage"],
        times_wrong=row["times_wrong"],
        times_right=row["times_right"],
        fsrs_card_json=row["fsrs_card_json"],
        due_at=row["due_at"],
        first_seen_at=row["first_seen_at"],
        last_seen_at=row["last_seen_at"],
    )


def create_mistake(
    user_id: int,
    pair: tuple[str, str],
    *,
    label: str,
    category: str,
    wrong: str,
    right: str,
    fsrs_card_json: str,
    due_at: str,
) -> LearnerMistake:
    with get_connection() as conn:
        row = conn.execute(
            'INSERT INTO learner_mistakes (user_id, native_lang, target_lang, label, category, wrong, "right", '
            "fsrs_card_json, due_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING *",
            (user_id, pair[0], pair[1], label, category, wrong, right, fsrs_card_json, due_at),
        ).fetchone()
    return _row_to_mistake(row)


def update_mistake(mistake: LearnerMistake) -> None:
    """Stores the mistake's changing fields (examples, stage, counts, schedule), marking it seen now."""
    with get_connection() as conn:
        conn.execute(
            'UPDATE learner_mistakes SET wrong = ?, "right" = ?, stage = ?, times_wrong = ?, times_right = ?, '
            "fsrs_card_json = ?, due_at = ?, last_seen_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
            (
                mistake.wrong,
                mistake.right,
                mistake.stage,
                mistake.times_wrong,
                mistake.times_right,
                mistake.fsrs_card_json,
                mistake.due_at,
                mistake.id,
            ),
        )


def list_mistakes(
    user_id: int, pair: tuple[str, str], stages: tuple[MistakeStage, ...] = ("short", "long")
) -> list[LearnerMistake]:
    """The pair's mistakes at these stages, most recently seen first."""
    placeholders = ", ".join("?" for _ in stages)
    with get_connection() as conn:
        rows = conn.execute(
            f"SELECT * FROM learner_mistakes WHERE user_id = ? AND native_lang = ? AND target_lang = ? "
            f"AND stage IN ({placeholders}) ORDER BY last_seen_at DESC, id DESC",
            (user_id, pair[0], pair[1], *stages),
        ).fetchall()
    return [_row_to_mistake(row) for row in rows]


def find_mistake_by_label(user_id: int, pair: tuple[str, str], label: str) -> LearnerMistake | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM learner_mistakes WHERE user_id = ? AND native_lang = ? AND target_lang = ? "
            "AND lower(label) = lower(?) ORDER BY id LIMIT 1",
            (user_id, pair[0], pair[1], label),
        ).fetchone()
    return _row_to_mistake(row) if row is not None else None


def get_mistakes(mistake_ids: list[int]) -> list[LearnerMistake]:
    """In the order given; unknown ids are skipped."""
    if not mistake_ids:
        return []
    placeholders = ", ".join("?" for _ in mistake_ids)
    with get_connection() as conn:
        rows = conn.execute(f"SELECT * FROM learner_mistakes WHERE id IN ({placeholders})", mistake_ids).fetchall()
    by_id = {row["id"]: _row_to_mistake(row) for row in rows}
    return [by_id[mistake_id] for mistake_id in mistake_ids if mistake_id in by_id]


def add_mistake_event(message_id: int, mistake_id: int, outcome: MistakeOutcome) -> bool:
    """Records what a learner message showed about a mistake; False if it was already recorded."""
    with get_connection() as conn:
        cursor = conn.execute(
            "INSERT OR IGNORE INTO learner_mistake_events (message_id, mistake_id, outcome) VALUES (?, ?, ?)",
            (message_id, mistake_id, outcome),
        )
    return cursor.rowcount > 0


def get_recent_mistake_events(conversation_id: int, user_messages: int) -> list[tuple[int, int, MistakeOutcome]]:
    """(message id, mistake id, outcome) for the conversation's latest `user_messages` learner messages,
    oldest first."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT e.message_id, e.mistake_id, e.outcome FROM learner_mistake_events e
            WHERE e.message_id IN (
                SELECT id FROM messages WHERE conversation_id = ? AND role = 'user' ORDER BY id DESC LIMIT ?
            )
            ORDER BY e.message_id, e.mistake_id
            """,
            (conversation_id, user_messages),
        ).fetchall()
    return [(row["message_id"], row["mistake_id"], row["outcome"]) for row in rows]


def add_mistake_prompt(message_id: int, mistake_id: int) -> None:
    with get_connection() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO learner_mistake_prompts (message_id, mistake_id) VALUES (?, ?)",
            (message_id, mistake_id),
        )


def user_messages_since_last_prompt(conversation_id: int) -> int | None:
    """Learner messages in the conversation after the last one whose reply worked on a mistake (that one
    included: 1 means the persona's latest reply did); None if no reply in it ever has."""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT MAX(p.message_id) AS last_id FROM learner_mistake_prompts p
            JOIN messages m ON m.id = p.message_id WHERE m.conversation_id = ?
            """,
            (conversation_id,),
        ).fetchone()
        if row["last_id"] is None:
            return None
        count: int = conn.execute(
            "SELECT COUNT(*) FROM messages WHERE conversation_id = ? AND role = 'user' AND id >= ?",
            (conversation_id, row["last_id"]),
        ).fetchone()[0]
    return count


def get_prompted_mistake_id(message_id: int) -> int | None:
    """The mistake the reply to this learner message was asked to work on, if any."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT mistake_id FROM learner_mistake_prompts WHERE message_id = ? LIMIT 1", (message_id,)
        ).fetchone()
    return int(row["mistake_id"]) if row is not None else None
