from __future__ import annotations

import sqlite3

from app.db.connection import get_connection
from app.db.models import MessagePhoto


def _row_to_photo(row: sqlite3.Row) -> MessagePhoto:
    return MessagePhoto(
        message_id=row["message_id"], description=row["description"], status=row["status"], file=row["file"]
    )


def create_message_photo(message_id: int, description: str) -> MessagePhoto:
    """A photo on its way for this persona message (status pending)."""
    with get_connection() as conn:
        conn.execute("INSERT INTO message_photos (message_id, description) VALUES (?, ?)", (message_id, description))
    return MessagePhoto(message_id=message_id, description=description, status="pending", file=None)


def get_message_photo(message_id: int) -> MessagePhoto | None:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM message_photos WHERE message_id = ?", (message_id,)).fetchone()
    return _row_to_photo(row) if row is not None else None


def set_photo_ready(message_id: int, file: str) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE message_photos SET status = 'ready', file = ?, error = NULL WHERE message_id = ?",
            (file, message_id),
        )


def set_photo_failed(message_id: int, error: str) -> None:
    with get_connection() as conn:
        conn.execute("UPDATE message_photos SET status = 'failed', error = ? WHERE message_id = ?", (error, message_id))


def list_pending_photos(conversation_id: int) -> list[MessagePhoto]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT p.* FROM message_photos p JOIN messages m ON m.id = p.message_id
            WHERE m.conversation_id = ? AND p.status = 'pending' ORDER BY p.message_id
            """,
            (conversation_id,),
        ).fetchall()
    return [_row_to_photo(row) for row in rows]


def count_user_photos_since(user_id: int, since: str) -> int:
    """Photos sent to this learner since `since` (ISO timestamp), in all their conversations - the
    failed ones aside, which cost nothing worth counting."""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) FROM message_photos p
            JOIN messages m ON m.id = p.message_id JOIN conversations c ON c.id = m.conversation_id
            WHERE c.user_id = ? AND p.status != 'failed' AND p.created_at >= ?
            """,
            (user_id, since),
        ).fetchone()
    count: int = row[0]
    return count


def persona_messages_since_last_photo(conversation_id: int) -> int | None:
    """How many persona messages the conversation has had since its last photo; None if it never had one."""
    with get_connection() as conn:
        last = conn.execute(
            """
            SELECT MAX(p.message_id) FROM message_photos p JOIN messages m ON m.id = p.message_id
            WHERE m.conversation_id = ? AND p.status != 'failed'
            """,
            (conversation_id,),
        ).fetchone()[0]
        if last is None:
            return None
        row = conn.execute(
            "SELECT COUNT(*) FROM messages WHERE conversation_id = ? AND role = 'assistant' AND id > ?",
            (conversation_id, last),
        ).fetchone()
    count: int = row[0]
    return count


def get_photo_owner(message_id: int) -> int | None:
    """The learner whose conversation the photo is in."""
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT c.user_id FROM message_photos p
            JOIN messages m ON m.id = p.message_id JOIN conversations c ON c.id = m.conversation_id
            WHERE p.message_id = ?
            """,
            (message_id,),
        ).fetchone()
    return int(row[0]) if row is not None else None
