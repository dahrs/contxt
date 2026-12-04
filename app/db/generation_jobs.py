from __future__ import annotations

import sqlite3

from app.db.connection import get_connection
from app.db.models import GenerationJob


def _row_to_job(row: sqlite3.Row) -> GenerationJob:
    return GenerationJob(key=row["key"], status=row["status"], started_at=row["started_at"], error=row["error"])


def start_job(key: str) -> bool:
    """Atomically claims `key`: True if this caller should run the generation (nothing running for it),
    False if one already is. A previously failed job is claimable again."""
    with get_connection() as conn:
        cur = conn.execute(
            """
            INSERT INTO generation_jobs (key, status) VALUES (?, 'running')
            ON CONFLICT (key) DO UPDATE SET
                status = 'running', started_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), error = NULL
            WHERE generation_jobs.status != 'running'
            """,
            (key,),
        )
    return cur.rowcount > 0


def get_job(key: str) -> GenerationJob | None:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM generation_jobs WHERE key = ?", (key,)).fetchone()
    return _row_to_job(row) if row is not None else None


def finish_job(key: str) -> None:
    with get_connection() as conn:
        conn.execute("DELETE FROM generation_jobs WHERE key = ?", (key,))


def fail_job(key: str, error: str) -> None:
    with get_connection() as conn:
        conn.execute("UPDATE generation_jobs SET status = 'failed', error = ? WHERE key = ?", (error, key))


def fail_interrupted_jobs() -> int:
    """At startup, any job still 'running' belonged to a process that's gone - mark it failed so the
    next request can claim it again instead of waiting on it forever."""
    with get_connection() as conn:
        cur = conn.execute(
            "UPDATE generation_jobs SET status = 'failed', error = 'interrupted by a restart' WHERE status = 'running'"
        )
    return cur.rowcount
