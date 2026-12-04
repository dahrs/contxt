from __future__ import annotations

import sqlite3

from app.db.connection import get_connection
from app.db.models import Milestone


def _row_to_milestone(row: sqlite3.Row, prerequisite_ids: list[int]) -> Milestone:
    return Milestone(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        cefr_level=row["cefr_level"],
        prerequisite_ids=prerequisite_ids,
    )


def _prerequisite_ids(conn: sqlite3.Connection, milestone_id: int) -> list[int]:
    rows = conn.execute(
        "SELECT prerequisite_id FROM milestone_prerequisites WHERE milestone_id = ?", (milestone_id,)
    ).fetchall()
    return [row["prerequisite_id"] for row in rows]


def create_milestone(
    name: str, description: str, cefr_level: str, prerequisite_ids: list[int] | None = None
) -> Milestone:
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO milestones (name, description, cefr_level) VALUES (?, ?, ?)",
            (name, description, cefr_level),
        )
        milestone_id = cur.lastrowid
        if milestone_id is None:
            raise RuntimeError("insert into milestones did not return a row id")
        conn.executemany(
            "INSERT INTO milestone_prerequisites (milestone_id, prerequisite_id) VALUES (?, ?)",
            [(milestone_id, prereq_id) for prereq_id in (prerequisite_ids or [])],
        )
    milestone = get_milestone(milestone_id)
    if milestone is None:
        raise RuntimeError(f"failed to read back newly created milestone {milestone_id}")
    return milestone


def get_milestone(milestone_id: int) -> Milestone | None:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM milestones WHERE id = ?", (milestone_id,)).fetchone()
        if row is None:
            return None
        return _row_to_milestone(row, _prerequisite_ids(conn, milestone_id))


def list_milestones() -> list[Milestone]:
    """In id order, which is dependency order (see scripts/generate_milestones.py). Language-independent."""
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM milestones ORDER BY id").fetchall()
        return [_row_to_milestone(row, _prerequisite_ids(conn, row["id"])) for row in rows]
