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
            "instructions, applies_to, display, is_default) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                )
                for position, option in enumerate(options)
            ],
        )
