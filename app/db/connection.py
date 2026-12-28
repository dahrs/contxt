from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from importlib import resources

from app.config import settings
from app.logging import get_logger

log = get_logger(__name__)

# Migration N upgrades a database at user_version N-1 to N. Version 0 is any database created before
# versioning existed. A brand-new database skips these and gets schema.sql at SCHEMA_VERSION directly.
_MIGRATIONS: list[str] = [
    """
    PRAGMA foreign_keys = OFF;
    BEGIN;
    DROP TABLE IF EXISTS persona_generation_jobs;
    CREATE TABLE IF NOT EXISTS generation_jobs (
        key TEXT PRIMARY KEY,
        status TEXT NOT NULL CHECK (status IN ('running', 'failed')),
        started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        error TEXT
    );

    -- v0 skill items were native-language explanations; nothing learner-facing survives the change.
    DELETE FROM message_item_events;
    DELETE FROM user_item_state;
    DROP TABLE IF EXISTS skill_item_prerequisites;
    DROP TABLE IF EXISTS skill_items;
    CREATE TABLE skill_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        type TEXT NOT NULL CHECK (type IN ('vocab', 'grammar', 'syntax', 'phonetic', 'register')),
        native_lang TEXT NOT NULL,
        target_lang TEXT NOT NULL,
        milestone_id INTEGER NOT NULL REFERENCES milestones(id),
        target_form TEXT NOT NULL,
        notes TEXT NOT NULL
    );
    CREATE TABLE skill_item_prerequisites (
        item_id INTEGER NOT NULL REFERENCES skill_items(id) ON DELETE CASCADE,
        prerequisite_id INTEGER NOT NULL REFERENCES skill_items(id) ON DELETE CASCADE,
        PRIMARY KEY (item_id, prerequisite_id)
    );
    CREATE INDEX idx_skill_items_pair ON skill_items (native_lang, target_lang, milestone_id);

    ALTER TABLE conversations ADD COLUMN engagement_topic_ids_json TEXT NOT NULL DEFAULT '[]';
    ALTER TABLE conversations ADD COLUMN reply_status TEXT NOT NULL DEFAULT 'idle'
        CHECK (reply_status IN ('idle', 'pending', 'failed'));
    ALTER TABLE conversations ADD COLUMN reply_error TEXT;
    ALTER TABLE conversations ADD COLUMN answered_through_message_id INTEGER NOT NULL DEFAULT 0;

    -- Conversations whose opening message never arrived (the old synchronous flow failed mid-way).
    DELETE FROM conversations
    WHERE NOT EXISTS (SELECT 1 FROM messages m WHERE m.conversation_id = conversations.id);

    UPDATE conversations SET
        target_item_ids_json = '[]',
        answered_through_message_id = COALESCE((
            SELECT MAX(u.id) FROM messages u
            WHERE u.conversation_id = conversations.id AND u.role = 'user'
              AND EXISTS (
                  SELECT 1 FROM messages a
                  WHERE a.conversation_id = conversations.id AND a.role = 'assistant' AND a.id > u.id
              )
        ), 0);
    UPDATE conversations SET reply_status = 'pending'
    WHERE EXISTS (
        SELECT 1 FROM messages m
        WHERE m.conversation_id = conversations.id AND m.role = 'user'
          AND m.id > conversations.answered_through_message_id
    );

    DROP INDEX IF EXISTS idx_messages_conversation;
    CREATE INDEX idx_messages_conversation ON messages (conversation_id, id);
    CREATE INDEX IF NOT EXISTS idx_conversations_user ON conversations (user_id, started_at);
    PRAGMA user_version = 1;
    COMMIT;
    PRAGMA foreign_keys = ON;
    """,
    """
    BEGIN;
    CREATE TABLE IF NOT EXISTS message_item_exposures (
        message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
        item_id INTEGER NOT NULL REFERENCES skill_items(id) ON DELETE CASCADE,
        PRIMARY KEY (message_id, item_id)
    );
    PRAGMA user_version = 2;
    COMMIT;
    """,
    """
    BEGIN;
    ALTER TABLE messages ADD COLUMN readings_json TEXT;
    ALTER TABLE users ADD COLUMN show_readings INTEGER NOT NULL DEFAULT 1;
    PRAGMA user_version = 3;
    COMMIT;
    """,
    """
    BEGIN;
    ALTER TABLE users ADD COLUMN reminder_enabled INTEGER NOT NULL DEFAULT 1;
    ALTER TABLE users ADD COLUMN reminder_time TEXT NOT NULL DEFAULT '12:00';
    ALTER TABLE users ADD COLUMN timezone TEXT;
    ALTER TABLE users ADD COLUMN last_reminder_on TEXT;
    PRAGMA user_version = 4;
    COMMIT;
    """,
    """
    BEGIN;
    CREATE TABLE IF NOT EXISTS reading_help_pairs (
        native_lang TEXT NOT NULL,
        target_lang TEXT NOT NULL,
        generated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        PRIMARY KEY (native_lang, target_lang)
    );
    CREATE TABLE IF NOT EXISTS reading_help_options (
        native_lang TEXT NOT NULL,
        target_lang TEXT NOT NULL,
        key TEXT NOT NULL,
        position INTEGER NOT NULL,
        label TEXT NOT NULL,
        description TEXT NOT NULL,
        example TEXT NOT NULL,
        instructions TEXT NOT NULL,
        applies_to TEXT NOT NULL CHECK (applies_to IN ('logographs', 'words')),
        display TEXT NOT NULL CHECK (display IN ('above', 'inline')),
        is_default INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (native_lang, target_lang, key),
        FOREIGN KEY (native_lang, target_lang) REFERENCES reading_help_pairs (native_lang, target_lang)
            ON DELETE CASCADE
    );
    CREATE TABLE IF NOT EXISTS message_readings (
        message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
        help_key TEXT NOT NULL,
        spans_json TEXT,
        PRIMARY KEY (message_id, help_key)
    );
    -- Readings become a per-pair choice; the old furigana spans are regenerated on demand.
    ALTER TABLE users ADD COLUMN reading_help TEXT;
    UPDATE users SET reading_help = 'off' WHERE show_readings = 0;
    ALTER TABLE users DROP COLUMN show_readings;
    ALTER TABLE messages DROP COLUMN readings_json;
    PRAGMA user_version = 5;
    COMMIT;
    """,
    """
    BEGIN;
    -- A learner can learn several languages: per-language settings move to user_languages, and
    -- users.target_lang becomes the language they're currently on.
    CREATE TABLE IF NOT EXISTS user_languages (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        target_lang TEXT NOT NULL,
        is_absolute_beginner INTEGER NOT NULL DEFAULT 0,
        reading_help TEXT,
        added_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        PRIMARY KEY (user_id, target_lang)
    );
    INSERT INTO user_languages (user_id, target_lang, is_absolute_beginner, reading_help, added_at)
        SELECT id, target_lang, is_absolute_beginner, reading_help, created_at FROM users;
    ALTER TABLE users DROP COLUMN is_absolute_beginner;
    ALTER TABLE users DROP COLUMN reading_help;
    PRAGMA user_version = 6;
    COMMIT;
    """,
    """
    BEGIN;
    -- What a learner learns is a language pair, not just a target: French -> Japanese and English ->
    -- Japanese are two profiles. Conversations record the pair's native language (the target is the
    -- persona's), and users.native_lang/target_lang become the pair they're on.
    CREATE TABLE IF NOT EXISTS user_pairs (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        native_lang TEXT NOT NULL,
        target_lang TEXT NOT NULL,
        is_absolute_beginner INTEGER NOT NULL DEFAULT 0,
        reading_help TEXT,
        added_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        PRIMARY KEY (user_id, native_lang, target_lang)
    );
    INSERT INTO user_pairs (user_id, native_lang, target_lang, is_absolute_beginner, reading_help, added_at)
        SELECT l.user_id, u.native_lang, l.target_lang, l.is_absolute_beginner, l.reading_help, l.added_at
        FROM user_languages l JOIN users u ON u.id = l.user_id;
    DROP TABLE user_languages;
    ALTER TABLE conversations ADD COLUMN native_lang TEXT NOT NULL DEFAULT '';
    UPDATE conversations SET native_lang = (SELECT native_lang FROM users WHERE users.id = conversations.user_id);
    PRAGMA user_version = 7;
    COMMIT;
    """,
    """
    BEGIN;
    -- One thread per persona per pair: earlier conversations with the same persona are merged into the
    -- latest one (message ids are chronological, so the merged thread stays in order).
    CREATE TEMP TABLE thread_keep AS
        SELECT user_id, persona_id, native_lang, MAX(id) AS keep_id,
               MAX(answered_through_message_id) AS answered_through
        FROM conversations GROUP BY user_id, persona_id, native_lang HAVING COUNT(*) > 1;
    CREATE TEMP TABLE thread_merge AS
        SELECT c.id AS old_id, k.keep_id, k.answered_through FROM conversations c
        JOIN thread_keep k USING (user_id, persona_id, native_lang) WHERE c.id != k.keep_id;
    UPDATE messages SET conversation_id = (SELECT keep_id FROM thread_merge WHERE old_id = messages.conversation_id)
        WHERE conversation_id IN (SELECT old_id FROM thread_merge);
    UPDATE conversations
        SET answered_through_message_id = (SELECT answered_through FROM thread_keep WHERE keep_id = conversations.id)
        WHERE id IN (SELECT keep_id FROM thread_keep);
    DELETE FROM conversations WHERE id IN (SELECT old_id FROM thread_merge);
    DROP TABLE thread_merge;
    DROP TABLE thread_keep;
    CREATE UNIQUE INDEX IF NOT EXISTS idx_conversations_thread ON conversations (user_id, persona_id, native_lang);
    CREATE TABLE IF NOT EXISTS message_corrections (
        message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
        kind TEXT NOT NULL CHECK (kind IN ('none', 'fix', 'better', 'praise')),
        corrected TEXT NOT NULL DEFAULT '',
        explanation TEXT NOT NULL DEFAULT ''
    );
    PRAGMA user_version = 8;
    COMMIT;
    """,
    """
    BEGIN;
    -- The complete-beginner checkbox becomes a level per pair, and a conversation can have its own.
    ALTER TABLE user_pairs ADD COLUMN proficiency TEXT NOT NULL DEFAULT 'beginner'
        CHECK (proficiency IN ('complete_beginner', 'beginner', 'intermediate', 'upper_intermediate', 'advanced'));
    UPDATE user_pairs SET proficiency = 'complete_beginner' WHERE is_absolute_beginner = 1;
    ALTER TABLE user_pairs DROP COLUMN is_absolute_beginner;
    ALTER TABLE conversations ADD COLUMN proficiency TEXT
        CHECK (proficiency IN ('complete_beginner', 'beginner', 'intermediate', 'upper_intermediate', 'advanced'));
    PRAGMA user_version = 9;
    COMMIT;
    """,
    """
    BEGIN;
    -- Persona avatars, and photos personas send with their messages.
    ALTER TABLE personas ADD COLUMN avatar_file TEXT;
    ALTER TABLE personas ADD COLUMN avatar_kind TEXT CHECK (avatar_kind IN ('selfie', 'hobby', 'random'));
    CREATE TABLE IF NOT EXISTS message_photos (
        message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
        description TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'ready', 'failed')),
        file TEXT,
        error TEXT,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
    );
    CREATE INDEX IF NOT EXISTS idx_message_photos_created ON message_photos (created_at);
    PRAGMA user_version = 10;
    COMMIT;
    """,
    """
    BEGIN;
    -- Reading-help instructions get refined into a full rulebook after their quick first draft.
    ALTER TABLE reading_help_options ADD COLUMN refined_at TEXT;
    PRAGMA user_version = 11;
    COMMIT;
    """,
    """
    BEGIN;
    -- Learners' recurring mistakes, worked on by the personas, and how picky the corrector is per pair.
    ALTER TABLE user_pairs ADD COLUMN strictness TEXT NOT NULL DEFAULT 'relaxed'
        CHECK (strictness IN ('relaxed', 'standard', 'strict'));
    -- A kind of mistake a learner makes in one language pair (app/conversation/mistakes.py), shared by all
    -- its conversations and personas. fsrs_card_json/due_at schedule working on it again, like a skill item.
    CREATE TABLE IF NOT EXISTS learner_mistakes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        native_lang TEXT NOT NULL,
        target_lang TEXT NOT NULL,
        label TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT '',
        wrong TEXT NOT NULL DEFAULT '',
        "right" TEXT NOT NULL DEFAULT '',
        stage TEXT NOT NULL DEFAULT 'short' CHECK (stage IN ('short', 'long', 'learned')),
        times_wrong INTEGER NOT NULL DEFAULT 0,
        times_right INTEGER NOT NULL DEFAULT 0,
        fsrs_card_json TEXT NOT NULL,
        due_at TEXT NOT NULL,
        first_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        last_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
    );
    CREATE INDEX IF NOT EXISTS idx_learner_mistakes_pair ON learner_mistakes (user_id, native_lang, target_lang, stage);

    -- A learner message that got one of their mistakes wrong again, or right.
    CREATE TABLE IF NOT EXISTS learner_mistake_events (
        message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
        mistake_id INTEGER NOT NULL REFERENCES learner_mistakes(id) ON DELETE CASCADE,
        outcome TEXT NOT NULL CHECK (outcome IN ('wrong', 'right')),
        PRIMARY KEY (message_id, mistake_id)
    );

    -- The persona was asked to work on this mistake in its reply to this learner message.
    CREATE TABLE IF NOT EXISTS learner_mistake_prompts (
        message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
        mistake_id INTEGER NOT NULL REFERENCES learner_mistakes(id) ON DELETE CASCADE,
        PRIMARY KEY (message_id, mistake_id)
    );
    PRAGMA user_version = 12;
    COMMIT;
    """,
]

SCHEMA_VERSION = len(_MIGRATIONS)


def init_db() -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(settings.db_path)) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        version: int = conn.execute("PRAGMA user_version").fetchone()[0]
        is_fresh = (
            conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'users'").fetchone() is None
        )
        if is_fresh:
            conn.executescript(resources.files("app.db").joinpath("schema.sql").read_text())
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            return
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"database is at schema version {version}, newer than this code ({SCHEMA_VERSION})")
        if version == SCHEMA_VERSION:
            return
        backup_path = _backup(conn, version)
        log.info("backed up database to %s before migrating", backup_path)
        for migration_index in range(version, SCHEMA_VERSION):
            conn.executescript(_MIGRATIONS[migration_index])
            log.info("migrated database to schema version %d", migration_index + 1)


def _backup(conn: sqlite3.Connection, version: int) -> str:
    backup_dir = settings.data_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = backup_dir / f"contxt-v{version}-{stamp}.sqlite3"
    with closing(sqlite3.connect(path)) as target:
        conn.backup(target)
    return str(path)


@contextmanager
def get_connection() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(settings.db_path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
