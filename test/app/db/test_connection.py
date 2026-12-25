from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from app.config import settings
from app.db.connection import SCHEMA_VERSION, init_db
from app.db.conversations import get_conversation, get_messages, list_conversations
from app.db.skills import list_skill_items
from app.db.users import get_user_by_id, list_user_pairs

_V0_SCHEMA = (Path(__file__).parents[2] / "fixtures" / "schema_v0.sql").read_text()


def _user_version() -> int:
    with closing(sqlite3.connect(settings.db_path)) as conn:
        version: int = conn.execute("PRAGMA user_version").fetchone()[0]
    return version


def _seed_v0_database() -> None:
    """A pre-versioning database like the one deployed before migrations existed."""
    settings.db_path.unlink()
    with closing(sqlite3.connect(settings.db_path)) as conn:
        conn.executescript(_V0_SCHEMA)
        conn.executescript(
            """
            INSERT INTO users (id, username, password_hash, display_name, native_lang, target_lang)
                VALUES (1, 'alice', 'x', 'Alice', 'fra', 'jpn');
            INSERT INTO milestones (id, name, description, cefr_level) VALUES (1, 'Greetings', 'd', 'A1');
            INSERT INTO skill_items (id, type, native_lang, target_lang, content, milestone_id)
                VALUES (1, 'vocab', 'fra', 'jpn', 'Pour dire bonjour, utilise こんにちは', 1);
            INSERT INTO personas (id, target_lang, name, origin, age, background, physical_description,
                psychological_profile, social_habits, explanation_style, teaching_philosophy, correction_style,
                preferred_medium, vocabulary_strictness, cultural_depth, timezone, daily_routine, free_hours_json)
                VALUES (1, 'jpn', 'Kenji', 'Osaka', 30, '', '', '', '', '', '', '', '', '', '', 'Asia/Tokyo', '', '[]');
            INSERT INTO conversations (id, user_id, persona_id, topic, claude_session_id, target_item_ids_json)
                VALUES (1, 1, 1, 'food', 's1', '[1]'),
                       (2, 1, 1, 'music', NULL, '[1]'),
                       (3, 1, 1, 'travel', 's3', '[1]');
            INSERT INTO messages (id, conversation_id, role, text) VALUES
                (1, 1, 'assistant', 'hi'), (2, 1, 'user', 'hello'), (3, 1, 'assistant', 'how are you?'),
                (4, 3, 'assistant', 'hey'), (5, 3, 'user', 'still waiting for a reply');
            """
        )


def test__init_db_creates_a_fresh_database_at_the_current_version() -> None:
    assert _user_version() == SCHEMA_VERSION


def test__init_db_is_idempotent() -> None:
    init_db()
    init_db()

    assert _user_version() == SCHEMA_VERSION


def test__migration_from_v0_reaches_the_current_version_and_backs_up_first() -> None:
    _seed_v0_database()

    init_db()

    assert _user_version() == SCHEMA_VERSION
    backups = list((settings.data_dir / "backups").glob("contxt-v0-*.sqlite3"))
    assert len(backups) == 1


def test__migration_from_v0_drops_old_native_language_content_and_ghost_conversations() -> None:
    _seed_v0_database()

    init_db()

    assert list_skill_items("fra", "jpn") == []
    # #2 never got an opening message; #1 then merged into #3, the latest thread with that persona.
    assert [c.id for c in list_conversations(1)] == [3]
    assert all(c.target_item_ids == [] for c in list_conversations(1))


def test__migration_from_v0_tracks_what_was_already_answered() -> None:
    _seed_v0_database()

    init_db()

    thread = get_conversation(3)  # #1, answered through message 2, merged into #3, waiting on message 5
    assert thread is not None
    assert (thread.answered_through_message_id, thread.reply_status) == (2, "pending")


def test__migration_merges_a_learners_conversations_with_one_persona_into_one_thread() -> None:
    _seed_v0_database()

    init_db()

    assert get_conversation(1) is None
    assert [m.text for m in get_messages(3)] == ["hi", "hello", "how are you?", "hey", "still waiting for a reply"]


def test__migration_turns_the_complete_beginner_flag_into_a_level() -> None:
    _seed_v0_database()
    with closing(sqlite3.connect(settings.db_path)) as conn:
        conn.execute("UPDATE users SET is_absolute_beginner = 1 WHERE id = 1")
        conn.commit()

    init_db()

    assert get_user_by_id(1).proficiency == "complete_beginner"  # type: ignore[union-attr]
    assert all(c.proficiency is None for c in list_conversations(1))


def test__migration_from_v0_keeps_the_learners_pair_as_their_first_and_current_one() -> None:
    _seed_v0_database()

    init_db()

    user = get_user_by_id(1)
    assert user is not None
    assert (user.native_lang, user.target_lang, user.proficiency, user.reading_help) == (
        "fra",
        "jpn",
        "beginner",
        None,
    )
    assert [(pair.native_lang, pair.target_lang) for pair in list_user_pairs(1)] == [("fra", "jpn")]
    assert {c.native_lang for c in list_conversations(1)} == {"fra"}


def test__migration_gives_personas_room_for_an_avatar_and_messages_for_a_photo() -> None:
    _seed_v0_database()

    init_db()

    with closing(sqlite3.connect(settings.db_path)) as conn:
        persona_columns = {row[1] for row in conn.execute("PRAGMA table_info(personas)")}
        photo_columns = {row[1] for row in conn.execute("PRAGMA table_info(message_photos)")}
    assert {"avatar_file", "avatar_kind"} <= persona_columns
    assert {"message_id", "description", "status", "file"} <= photo_columns


def test__migration_lets_reading_help_options_record_their_refinement() -> None:
    _seed_v0_database()

    init_db()

    with closing(sqlite3.connect(settings.db_path)) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(reading_help_options)")}
    assert "refined_at" in columns
