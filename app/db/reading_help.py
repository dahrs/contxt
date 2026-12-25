from __future__ import annotations

import sqlite3

from app.db.connection import get_connection
from app.db.models import ReadingHelpOption


def _row_to_option(row: sqlite3.Row) -> ReadingHelpOption:
    return ReadingHelpOption(
        key=row["key"],
        label=row["label"],
        description=row["description"],
        example=row["example"],
        instructions=row["instructions"],
        applies_to=row["applies_to"],
        display=row["display"],
        is_default=bool(row["is_default"]),
        refined=row["refined_at"] is not None,
    )


def list_help_options(native_lang: str, target_lang: str) -> list[ReadingHelpOption] | None:
    """The pair's reading-help options, most useful first; None if they haven't been generated yet."""
    with get_connection() as conn:
        generated = conn.execute(
            "SELECT 1 FROM reading_help_pairs WHERE native_lang = ? AND target_lang = ?", (native_lang, target_lang)
        ).fetchone()
        if generated is None:
            return None
        rows = conn.execute(
            "SELECT * FROM reading_help_options WHERE native_lang = ? AND target_lang = ? ORDER BY position",
            (native_lang, target_lang),
        ).fetchall()
    return [_row_to_option(row) for row in rows]


def save_help_options(native_lang: str, target_lang: str, options: list[ReadingHelpOption]) -> None:
    """Stores the pair's options (replacing any earlier ones), in order. An empty list is stored too:
    it means no reading help is useful for this pair."""
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM reading_help_pairs WHERE native_lang = ? AND target_lang = ?", (native_lang, target_lang)
        )
        conn.execute(
            "INSERT INTO reading_help_pairs (native_lang, target_lang) VALUES (?, ?)", (native_lang, target_lang)
        )
        conn.executemany(
            "INSERT INTO reading_help_options (native_lang, target_lang, key, position, label, description, example, "
            "instructions, applies_to, display, is_default, refined_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
            "CASE WHEN ? THEN strftime('%Y-%m-%dT%H:%M:%fZ', 'now') END)",
            [
                (
                    native_lang,
                    target_lang,
                    option.key,
                    position,
                    option.label,
                    option.description,
                    option.example,
                    option.instructions,
                    option.applies_to,
                    option.display,
                    option.is_default,
                    option.refined,
                )
                for position, option in enumerate(options)
            ],
        )


def set_refined_instructions(native_lang: str, target_lang: str, key: str, instructions: str) -> None:
    """Replaces an option's instructions with their refined version, and drops the help already given
    with the old ones in that pair's conversations, so recent messages get it again from the new ones."""
    with get_connection() as conn:
        updated = conn.execute(
            "UPDATE reading_help_options SET instructions = ?, refined_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
            "WHERE native_lang = ? AND target_lang = ? AND key = ?",
            (instructions, native_lang, target_lang, key),
        ).rowcount
        if not updated:
            raise KeyError(f"no reading help option {key!r} for {native_lang}->{target_lang}")
        conn.execute(
            """
            DELETE FROM message_readings
            WHERE help_key = ? AND message_id IN (
                SELECT m.id FROM messages m
                JOIN conversations c ON c.id = m.conversation_id
                JOIN personas p ON p.id = c.persona_id
                WHERE c.native_lang = ? AND p.target_lang = ?
            )
            """,
            (key, native_lang, target_lang),
        )
