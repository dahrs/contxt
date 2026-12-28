from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fsrs import Card, Rating, Scheduler

from app.db.models import UserItemState

MemoryRating = Literal["again", "hard", "good", "easy"]

_RATING_BY_NAME: dict[MemoryRating, Rating] = {
    "again": Rating.Again,
    "hard": Rating.Hard,
    "good": Rating.Good,
    "easy": Rating.Easy,
}

_scheduler = Scheduler()


def _utc_now() -> datetime:
    return datetime.now(UTC)


def introduce(user_id: int, item_id: int) -> UserItemState:
    """Create the initial memory state for an item the user has never seen before."""
    card = Card()
    return UserItemState(
        user_id=user_id,
        item_id=item_id,
        fsrs_card_json=card.to_json(),
        reps=0,
        lapses=0,
        last_reviewed_at=None,
        due_at=card.due.isoformat(),
    )


def review(state: UserItemState, rating: MemoryRating) -> UserItemState:
    """Apply one review outcome to an item's memory state, advancing its FSRS schedule."""
    card = Card.from_json(state.fsrs_card_json)
    now = _utc_now()
    updated_card, _log = _scheduler.review_card(card, _RATING_BY_NAME[rating], now)
    return state.model_copy(
        update={
            "fsrs_card_json": updated_card.to_json(),
            "reps": state.reps + 1,
            "lapses": state.lapses + (1 if rating == "again" else 0),
            "last_reviewed_at": now.isoformat(),
            "due_at": updated_card.due.isoformat(),
        }
    )


def new_card() -> tuple[str, str]:
    """A fresh FSRS card for something other than a skill item (a learner's mistake): (card json, due)."""
    card = Card()
    return card.to_json(), card.due.isoformat()


def review_card(card_json: str, rating: MemoryRating) -> tuple[str, str]:
    """Applies one outcome to a card: (updated card json, next due)."""
    updated, _log = _scheduler.review_card(Card.from_json(card_json), _RATING_BY_NAME[rating], _utc_now())
    return updated.to_json(), updated.due.isoformat()


def stability_days(card_json: str) -> float:
    """How many days the card is expected to stay remembered (0 for a card never reviewed)."""
    return float(Card.from_json(card_json).stability or 0.0)
