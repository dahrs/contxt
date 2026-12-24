from __future__ import annotations

import json
import sqlite3

from app.db.connection import get_connection
from app.db.models import (
    Conversation,
    Correction,
    ItemOutcome,
    Message,
    MessagePhoto,
    MessageRole,
    Proficiency,
    ReadingSpan,
)


def _row_to_conversation(row: sqlite3.Row) -> Conversation:
    return Conversation(
        id=row["id"],
        user_id=row["user_id"],
        persona_id=row["persona_id"],
        native_lang=row["native_lang"],
        topic=row["topic"],
        claude_session_id=row["claude_session_id"],
        target_item_ids=json.loads(row["target_item_ids_json"]),
        engagement_topic_ids=json.loads(row["engagement_topic_ids_json"]),
        is_proactive=bool(row["is_proactive"]),
        reply_status=row["reply_status"],
        reply_error=row["reply_error"],
        answered_through_message_id=row["answered_through_message_id"],
        started_at=row["started_at"],
        proficiency=row["proficiency"],
    )


def _row_to_message(row: sqlite3.Row) -> Message:
    return Message(
        id=row["id"],
        conversation_id=row["conversation_id"],
        role=row["role"],
        text=row["text"],
        readings=_spans_from_json(row["spans_json"]) if "spans_json" in row.keys() else None,
        created_at=row["created_at"],
        correction=Correction(kind=row["correction_kind"], corrected=row["corrected"], explanation=row["explanation"])
        if "correction_kind" in row.keys() and row["correction_kind"] is not None
        else None,
        photo=MessagePhoto(
            message_id=row["id"],
            description=row["photo_description"],
            status=row["photo_status"],
            file=row["photo_file"],
        )
        if "photo_status" in row.keys() and row["photo_status"] is not None
        else None,
    )


def _spans_from_json(spans_json: str | None) -> list[ReadingSpan] | None:
    if spans_json is None:
        return None
    return [ReadingSpan.model_validate(span) for span in json.loads(spans_json)]


def create_conversation(
    user_id: int,
    persona_id: int,
    topic: str,
    target_item_ids: list[int],
    engagement_topic_ids: list[int] | None = None,
    is_proactive: bool = False,
    native_lang: str | None = None,
) -> Conversation:
    """`native_lang`: of the learner's pair the conversation belongs to - the pair they're on if not given."""
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO conversations (user_id, persona_id, native_lang, topic, target_item_ids_json, "
            "engagement_topic_ids_json, is_proactive) "
            "VALUES (?, ?, COALESCE(?, (SELECT native_lang FROM users WHERE id = ?)), ?, ?, ?, ?)",
            (
                user_id,
                persona_id,
                native_lang,
                user_id,
                topic,
                json.dumps(target_item_ids),
                json.dumps(engagement_topic_ids or []),
                is_proactive,
            ),
        )
        conversation_id = cur.lastrowid
        if conversation_id is None:
            raise RuntimeError("insert into conversations did not return a row id")
        row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    return _row_to_conversation(row)


def get_conversation(conversation_id: int) -> Conversation | None:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
    return _row_to_conversation(row) if row is not None else None


def list_conversations(user_id: int, pair: tuple[str, str] | None = None) -> list[Conversation]:
    """Most recently active first (latest message, or start time for a conversation with none yet). Only
    those of `pair` (native_lang, target_lang) if given, else of every pair."""
    native_lang, target_lang = pair if pair is not None else (None, None)
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT c.* FROM conversations c JOIN personas p ON p.id = c.persona_id
            WHERE c.user_id = ? AND (? IS NULL OR (c.native_lang = ? AND p.target_lang = ?))
            ORDER BY COALESCE((SELECT MAX(m.id) FROM messages m WHERE m.conversation_id = c.id), 0) DESC, c.id DESC
            """,
            (user_id, native_lang, native_lang, target_lang),
        ).fetchall()
    return [_row_to_conversation(row) for row in rows]


def delete_conversation(conversation_id: int) -> None:
    """Removes the conversation and its messages (with what hangs off them: readings, item events).
    The learner's progress (user_item_state) isn't touched. A reply job still running on it finds it
    gone and drops what it was writing."""
    with get_connection() as conn:
        conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))


def add_message(conversation_id: int, role: MessageRole, text: str) -> Message:
    with get_connection() as conn:
        return _insert_message(conn, conversation_id, role, text)


def _insert_message(conn: sqlite3.Connection, conversation_id: int, role: MessageRole, text: str) -> Message:
    cur = conn.execute(
        "INSERT INTO messages (conversation_id, role, text) VALUES (?, ?, ?)", (conversation_id, role, text)
    )
    message_id = cur.lastrowid
    if message_id is None:
        raise RuntimeError("insert into messages did not return a row id")
    row = conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()
    return _row_to_message(row)


def get_messages(conversation_id: int, help_key: str | None = None) -> list[Message]:
    """The conversation's messages, oldest first, each with its reading help of kind `help_key` if any."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT m.*, r.spans_json, k.kind AS correction_kind, k.corrected, k.explanation,
                   p.description AS photo_description, p.status AS photo_status, p.file AS photo_file
            FROM messages m
            LEFT JOIN message_readings r ON r.message_id = m.id AND r.help_key = ?
            LEFT JOIN message_corrections k ON k.message_id = m.id
            LEFT JOIN message_photos p ON p.message_id = m.id
            WHERE m.conversation_id = ? ORDER BY m.id ASC
            """,
            (help_key, conversation_id),
        ).fetchall()
    return [_row_to_message(row) for row in rows]


def get_message_conversation_id(message_id: int) -> int | None:
    with get_connection() as conn:
        row = conn.execute("SELECT conversation_id FROM messages WHERE id = ?", (message_id,)).fetchone()
    return int(row[0]) if row is not None else None


def get_messages_missing_readings(conversation_id: int, help_key: str, limit: int) -> list[Message]:
    """The conversation's latest persona messages (up to `limit`, newest first) not yet given reading
    help of kind `help_key`."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT m.* FROM messages m
            WHERE m.conversation_id = ? AND m.role = 'assistant'
              AND NOT EXISTS (SELECT 1 FROM message_readings r WHERE r.message_id = m.id AND r.help_key = ?)
            ORDER BY m.id DESC LIMIT ?
            """,
            (conversation_id, help_key, limit),
        ).fetchall()
    return [_row_to_message(row) for row in rows]


def get_last_messages(conversation_ids: list[int]) -> dict[int, Message]:
    if not conversation_ids:
        return {}
    placeholders = ",".join("?" for _ in conversation_ids)
    with get_connection() as conn:
        rows = conn.execute(
            f"""
            SELECT m.* FROM messages m
            WHERE m.id IN (
                SELECT MAX(id) FROM messages WHERE conversation_id IN ({placeholders}) GROUP BY conversation_id
            )
            """,
            conversation_ids,
        ).fetchall()
    return {row["conversation_id"]: _row_to_message(row) for row in rows}


def get_unanswered_user_messages(conversation_id: int) -> list[Message]:
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT m.* FROM messages m JOIN conversations c ON c.id = m.conversation_id
            WHERE m.conversation_id = ? AND m.role = 'user' AND m.id > c.answered_through_message_id
            ORDER BY m.id ASC
            """,
            (conversation_id,),
        ).fetchall()
    return [_row_to_message(row) for row in rows]


def record_opening_message(conversation_id: int, claude_session_id: str, text: str) -> Message | None:
    """Session id and opening message land together, so a crash can't leave a session with no opener.
    None (and nothing written) if the conversation already has one - a second job got there first."""
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE conversations SET claude_session_id = ? WHERE id = ? AND claude_session_id IS NULL",
            (claude_session_id, conversation_id),
        )
        if cur.rowcount != 1:
            return None
        return _insert_message(conn, conversation_id, "assistant", text)


def record_reply(conversation_id: int, text: str, answered_through_message_id: int) -> Message | None:
    """Stores the reply and advances the watermark together. None (and nothing written) if those
    messages were already answered - a second job got there first."""
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE conversations SET answered_through_message_id = ? WHERE id = ? AND answered_through_message_id < ?",
            (answered_through_message_id, conversation_id, answered_through_message_id),
        )
        if cur.rowcount != 1:
            return None
        return _insert_message(conn, conversation_id, "assistant", text)


def set_message_readings(message_id: int, help_key: str, spans: list[ReadingSpan] | None) -> None:
    """Stores a message's reading help of one kind; None records that there's nothing to show."""
    spans_json = json.dumps([span.model_dump() for span in spans], ensure_ascii=False) if spans is not None else None
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO message_readings (message_id, help_key, spans_json) VALUES (?, ?, ?) "
            "ON CONFLICT (message_id, help_key) DO UPDATE SET spans_json = excluded.spans_json",
            (message_id, help_key, spans_json),
        )


def set_message_correction(message_id: int, correction: Correction) -> None:
    """Records the corrector's verdict on a learner message; a message keeps the first one it got."""
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO message_corrections (message_id, kind, corrected, explanation) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (message_id) DO NOTHING",
            (message_id, correction.kind, correction.corrected, correction.explanation),
        )


def get_message_correction(message_id: int) -> Correction | None:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM message_corrections WHERE message_id = ?", (message_id,)).fetchone()
    return Correction(kind=row["kind"], corrected=row["corrected"], explanation=row["explanation"]) if row else None


def restart_conversation(
    conversation_id: int,
    topic: str,
    target_item_ids: list[int],
    engagement_topic_ids: list[int],
    *,
    is_proactive: bool,
) -> bool:
    """Picks an existing thread back up with a new brief and no model session - its next reply job sends a
    new opening message - as if started now. Everything said so far counts as answered. False (and nothing
    changed) if a reply job is already pending on it."""
    with get_connection() as conn:
        cur = conn.execute(
            """
            UPDATE conversations SET topic = ?, target_item_ids_json = ?, engagement_topic_ids_json = ?,
                is_proactive = ?, claude_session_id = NULL, reply_status = 'idle', reply_error = NULL,
                started_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                answered_through_message_id = COALESCE(
                    (SELECT MAX(id) FROM messages WHERE conversation_id = conversations.id AND role = 'user'),
                    answered_through_message_id)
            WHERE id = ? AND reply_status != 'pending'
            """,
            (topic, json.dumps(target_item_ids), json.dumps(engagement_topic_ids), is_proactive, conversation_id),
        )
    return cur.rowcount == 1


def get_last_user_message_at(user_id: int) -> str | None:
    """When the learner last wrote to anyone, in any pair."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT MAX(m.created_at) AS at FROM messages m JOIN conversations c ON c.id = m.conversation_id "
            "WHERE c.user_id = ? AND m.role = 'user'",
            (user_id,),
        ).fetchone()
    at: str | None = row["at"]
    return at


def set_conversation_level(conversation_id: int, proficiency: Proficiency | None, target_item_ids: list[int]) -> None:
    """Sets the conversation's own level (None: back to the learner's) and its targets for that level - the
    targets only if no reply is being written right now, as that reply job works from the current ones."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE conversations SET proficiency = ?, target_item_ids_json = "
            "CASE WHEN reply_status = 'pending' THEN target_item_ids_json ELSE ? END WHERE id = ?",
            (proficiency, json.dumps(target_item_ids), conversation_id),
        )


def set_conversation_topic(conversation_id: int, topic: str) -> None:
    with get_connection() as conn:
        conn.execute("UPDATE conversations SET topic = ? WHERE id = ?", (topic, conversation_id))


def add_conversation_targets(conversation_id: int, item_ids: list[int]) -> list[int]:
    """Appends items to the conversation's targets (skipping ones already there); returns the full list."""
    with get_connection() as conn:
        row = conn.execute("SELECT target_item_ids_json FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        if row is None:
            raise LookupError(f"conversation {conversation_id} does not exist")
        targets: list[int] = json.loads(row["target_item_ids_json"])
        targets += [item_id for item_id in item_ids if item_id not in targets]
        conn.execute(
            "UPDATE conversations SET target_item_ids_json = ? WHERE id = ?", (json.dumps(targets), conversation_id)
        )
    return targets


def count_user_messages(conversation_id: int) -> int:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM messages WHERE conversation_id = ? AND role = 'user'", (conversation_id,)
        ).fetchone()
    count: int = row["n"]
    return count


def claim_reply(conversation_id: int) -> bool:
    """True if this call moved the conversation to 'pending' and so owns starting its reply job;
    False if a job is already pending/running for it (that job will pick up any new messages)."""
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE conversations SET reply_status = 'pending', reply_error = NULL "
            "WHERE id = ? AND reply_status != 'pending'",
            (conversation_id,),
        )
    return cur.rowcount == 1


def release_reply_if_caught_up(conversation_id: int) -> bool:
    """Atomically marks the reply job done, unless a user message arrived that it hasn't answered yet
    (False: the job must keep going). Pairs with claim_reply so no message is ever left unanswered."""
    with get_connection() as conn:
        cur = conn.execute(
            """
            UPDATE conversations SET reply_status = 'idle'
            WHERE id = ? AND reply_status = 'pending' AND claude_session_id IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM messages m
                  WHERE m.conversation_id = conversations.id AND m.role = 'user'
                    AND m.id > conversations.answered_through_message_id
              )
            """,
            (conversation_id,),
        )
    return cur.rowcount == 1


def fail_reply(conversation_id: int, error: str) -> None:
    with get_connection() as conn:
        conn.execute(
            "UPDATE conversations SET reply_status = 'failed', reply_error = ? WHERE id = ?", (error, conversation_id)
        )


def list_pending_reply_conversation_ids() -> list[int]:
    with get_connection() as conn:
        rows = conn.execute("SELECT id FROM conversations WHERE reply_status = 'pending' ORDER BY id").fetchall()
    return [row["id"] for row in rows]


def get_judged_item_ids(conversation_id: int) -> set[int]:
    """Items that already got an outcome earlier in this conversation - not re-judged later."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT e.item_id
            FROM message_item_events e
            JOIN messages m ON m.id = e.message_id
            WHERE m.conversation_id = ?
            """,
            (conversation_id,),
        ).fetchall()
    return {row["item_id"] for row in rows}


def get_recent_topics(user_id: int, limit: int = 5) -> list[str]:
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT topic FROM conversations WHERE user_id = ? ORDER BY started_at DESC, id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [row["topic"] for row in rows]


def get_recent_target_item_ids(user_id: int, pair: tuple[str, str], conversation_limit: int) -> set[int]:
    """Every item targeted by the user's `conversation_limit` most recent conversations of `pair`."""
    native_lang, target_lang = pair
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT c.target_item_ids_json FROM conversations c JOIN personas p ON p.id = c.persona_id "
            "WHERE c.user_id = ? AND c.native_lang = ? AND p.target_lang = ? "
            "ORDER BY c.started_at DESC, c.id DESC LIMIT ?",
            (user_id, native_lang, target_lang, conversation_limit),
        ).fetchall()
    return {item_id for row in rows for item_id in json.loads(row["target_item_ids_json"])}


def add_item_event(message_id: int, item_id: int, outcome: ItemOutcome) -> None:
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO message_item_events (message_id, item_id, outcome) VALUES (?, ?, ?)",
            (message_id, item_id, outcome),
        )


def add_item_exposures(message_id: int, item_ids: list[int]) -> None:
    with get_connection() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO message_item_exposures (message_id, item_id) VALUES (?, ?)",
            [(message_id, item_id) for item_id in item_ids],
        )


def get_shown_item_ids(conversation_id: int) -> set[int]:
    """Items a persona message in this conversation has already used."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT DISTINCT x.item_id
            FROM message_item_exposures x
            JOIN messages m ON m.id = x.message_id
            WHERE m.conversation_id = ?
            """,
            (conversation_id,),
        ).fetchall()
    return {row["item_id"] for row in rows}


def get_most_recent_persona_id(user_id: int) -> int | None:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT persona_id FROM conversations WHERE user_id = ? ORDER BY started_at DESC, id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
    return row["persona_id"] if row is not None else None


def get_persona_engagement_token_counts(user_id: int) -> dict[int, int]:
    """Whitespace-token count of the user's own messages, summed per persona (beginner-teacher excluded) -
    ranks who the user talks to most, for picking a proactive-outreach sender."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT c.persona_id, m.text
            FROM messages m
            JOIN conversations c ON c.id = m.conversation_id
            JOIN personas p ON p.id = c.persona_id
            WHERE c.user_id = ? AND m.role = 'user' AND p.is_beginner_teacher = 0
            """,
            (user_id,),
        ).fetchall()
    counts: dict[int, int] = {}
    for row in rows:
        counts[row["persona_id"]] = counts.get(row["persona_id"], 0) + len(row["text"].split())
    return counts


def get_thread_activity(user_id: int, native_lang: str) -> dict[int, str]:
    """When each of the learner's threads in the pair with this native language was last active (its
    latest message, or its start), by persona id."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT c.persona_id, COALESCE(MAX(m.created_at), c.started_at) AS at
            FROM conversations c LEFT JOIN messages m ON m.conversation_id = c.id
            WHERE c.user_id = ? AND c.native_lang = ? GROUP BY c.id
            """,
            (user_id, native_lang),
        ).fetchall()
    return {row["persona_id"]: row["at"] for row in rows}


def get_personas_awaiting_reply(user_id: int) -> set[int]:
    """Personas with a thread whose latest message is theirs (or still on its way): the learner's turn."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT c.persona_id FROM conversations c
            WHERE c.user_id = ? AND (
                c.reply_status = 'pending'
                OR (SELECT m.role FROM messages m WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1)
                   = 'assistant'
            )
            """,
            (user_id,),
        ).fetchall()
    return {row["persona_id"] for row in rows}


def get_most_recent_conversation_with_persona(
    user_id: int, persona_id: int, exclude_conversation_id: int | None = None, native_lang: str | None = None
) -> Conversation | None:
    """Only of the pair with that native language if `native_lang` is given (a persona speaks one target
    language, but a learner may learn it from two native languages)."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM conversations WHERE user_id = ? AND persona_id = ? AND id != ? "
            "AND (? IS NULL OR native_lang = ?) ORDER BY started_at DESC, id DESC LIMIT 1",
            (user_id, persona_id, exclude_conversation_id or 0, native_lang, native_lang),
        ).fetchone()
    return _row_to_conversation(row) if row is not None else None


def get_messages_with_persona_after(user_id: int, persona_id: int, after_message_id: int) -> list[Message]:
    """Every message from this user's conversations with this persona newer than `after_message_id`."""
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT m.*
            FROM messages m
            JOIN conversations c ON c.id = m.conversation_id
            WHERE c.user_id = ? AND c.persona_id = ? AND m.id > ?
            ORDER BY m.id ASC
            """,
            (user_id, persona_id, after_message_id),
        ).fetchall()
    return [_row_to_message(row) for row in rows]
