from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import BaseModel

from app.config import settings
from app.curriculum.availability import ensure_milestone_items
from app.curriculum.selection import compute_unlocked_milestones, select_frontier_items, select_topic
from app.db.conversations import get_recent_target_item_ids, get_recent_topics
from app.db.engagement import get_unsurfaced_engagement_topics, mark_engagement_topics_surfaced
from app.db.memory import get_chronic_issue_states, get_due_items, get_introduced_item_ids
from app.db.milestones import list_milestones
from app.db.models import Milestone, SkillItem, User
from app.db.skills import list_skill_items
from app.db.users import get_interests

_DEFAULT_LEVEL = "A1"
# Due reviews targeted by this many of the learner's latest conversations go to the back of the queue,
# so items they keep not using can't take every review slot while the rest of the backlog waits.
_ROTATION_CONVERSATIONS = 2


class LearnerState(BaseModel):
    """Where the learner stands right now, derived from stored progress."""

    level: str
    chronic_issue_items: list[SkillItem]
    curriculum_complete: bool


class SessionBrief(BaseModel):
    """What a new conversation is about - fixed when it opens."""

    topic: str
    target_item_ids: list[int]
    engagement_topic_ids: list[int]


@dataclass(frozen=True)
class _Progress:
    items: list[SkillItem]
    milestones: list[Milestone]
    introduced_ids: set[int]
    total_counts: dict[int, int]
    introduced_counts: dict[int, int]
    unlocked_ids: set[int]

    def in_progress(self, milestone: Milestone) -> bool:
        """Unlocked and not fully introduced - including a milestone whose content isn't generated yet."""
        total = self.total_counts.get(milestone.id)
        return milestone.id in self.unlocked_ids and (
            total is None or self.introduced_counts.get(milestone.id, 0) < total
        )


def _progress(user: User) -> _Progress:
    items = list_skill_items(user.native_lang, user.target_lang)
    milestones = list_milestones()
    introduced_ids = get_introduced_item_ids(user.id)
    total_counts: dict[int, int] = {}
    introduced_counts: dict[int, int] = {}
    for item in items:
        total_counts[item.milestone_id] = total_counts.get(item.milestone_id, 0) + 1
        if item.id in introduced_ids:
            introduced_counts[item.milestone_id] = introduced_counts.get(item.milestone_id, 0) + 1
    unlocked_ids = compute_unlocked_milestones(
        milestones, introduced_counts, total_counts, settings.milestone_unlock_threshold
    )
    return _Progress(items, milestones, introduced_ids, total_counts, introduced_counts, unlocked_ids)


def assess_learner(user: User) -> LearnerState:
    progress = _progress(user)
    in_progress = [m for m in progress.milestones if progress.in_progress(m)]
    if in_progress:
        level = in_progress[0].cefr_level
    elif progress.milestones:
        level = progress.milestones[-1].cefr_level
    else:
        level = _DEFAULT_LEVEL

    items_by_id = {item.id: item for item in progress.items}
    chronic = [items_by_id[s.item_id] for s in get_chronic_issue_states(user.id) if s.item_id in items_by_id]
    return LearnerState(
        level=level,
        chronic_issue_items=chronic[: settings.max_chronic_items_shown],
        curriculum_complete=bool(progress.milestones) and not in_progress,
    )


def prepare_curriculum(user: User) -> None:
    """Starts generating content for the earliest unlocked milestone that has none yet for this pair.
    One at a time: content arrives just ahead of the learner, never all up front."""
    progress = _progress(user)
    for milestone in progress.milestones:
        if milestone.id in progress.unlocked_ids and milestone.id not in progress.total_counts:
            ensure_milestone_items(user.native_lang, user.target_lang, milestone)
            return


def select_target_items(user: User, *, exclude_ids: set[int], max_due: int, max_new: int) -> list[int]:
    """Due reviews first (oldest due first, but rotated - see _ROTATION_CONVERSATIONS), then new items
    from the frontier. Starts generating the next milestone's content if it's needed."""
    prepare_curriculum(user)
    progress = _progress(user)
    items_by_id = {item.id: item for item in progress.items}
    recently_targeted = get_recent_target_item_ids(
        user.id, (user.native_lang, user.target_lang), _ROTATION_CONVERSATIONS
    )
    due_ids = [
        state.item_id
        for state in get_due_items(user.id, datetime.now(UTC).isoformat())
        if state.item_id in items_by_id and state.item_id not in exclude_ids
    ]
    due_ids.sort(key=lambda item_id: item_id in recently_targeted)  # stable: keeps due order within each group
    candidates = [item for item in progress.items if item.id not in exclude_ids]
    new_items = select_frontier_items(candidates, progress.introduced_ids, progress.unlocked_ids, max_new=max_new)
    return due_ids[:max_due] + [item.id for item in new_items]


def plan_session(user: User) -> SessionBrief:
    """Picks a new conversation's topic, target items and engagement topics. Engagement topics are
    marked surfaced here ("offer once")."""
    target_item_ids = select_target_items(
        user,
        exclude_ids=set(),
        max_due=settings.max_due_items_per_session,
        max_new=settings.new_items_per_session,
    )
    topic = select_topic(get_interests(user.id), get_recent_topics(user.id))
    engagement_topics = get_unsurfaced_engagement_topics(user.id, settings.max_engagement_topics_shown)
    mark_engagement_topics_surfaced([t.id for t in engagement_topics])
    return SessionBrief(
        topic=topic, target_item_ids=target_item_ids, engagement_topic_ids=[t.id for t in engagement_topics]
    )
