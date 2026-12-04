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
