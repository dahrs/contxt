"""Proficiency levels: how well a learner says they know a language, and the level a conversation can be
set to. Both pick which part of the curriculum a conversation works in (a LevelScope), while what the
learner has seen, practised and has due for review stays one record per language pair, shared by every
conversation in it."""

from __future__ import annotations

from dataclasses import dataclass

from app.db.models import Conversation, Milestone, Proficiency, User

CEFR_LEVELS = ("A1", "A2", "B1", "B2", "C1", "C2")
DEFAULT_PROFICIENCY: Proficiency = "beginner"


@dataclass(frozen=True)
class ProficiencyLevel:
    key: Proficiency
    label: str
    description: str
    floor: str  # CEFR: milestones below it are taken as already known
    ceiling: str  # CEFR: a conversation set to this level stays at or below it


PROFICIENCY_LEVELS: dict[Proficiency, ProficiencyLevel] = {
    level.key: level
    for level in (
        ProficiencyLevel(
            "complete_beginner",
            "Complete beginner",
            "I know almost nothing yet - start with a teacher who can explain things in my language.",
            "A1",
            "A1",
        ),
        ProficiencyLevel("beginner", "Beginner (A1-A2)", "Simple sentences about everyday things.", "A1", "A2"),
        ProficiencyLevel("intermediate", "Intermediate (B1)", "I can get by in most conversations.", "B1", "B1"),
        ProficiencyLevel("upper_intermediate", "Upper intermediate (B2)", "Comfortable, with some gaps.", "B2", "B2"),
        ProficiencyLevel("advanced", "Advanced (C1-C2)", "Fluent - here to polish.", "C1", "C2"),
    )
}


def parse_proficiency(value: str) -> Proficiency | None:
    """The level a form sent, or None if it isn't one."""
    return next((key for key in PROFICIENCY_LEVELS if key == value), None)


def cefr_rank(level: str) -> int:
    """Raises ValueError for anything that isn't a CEFR level."""
    return CEFR_LEVELS.index(level)


@dataclass(frozen=True)
class LevelScope:
    """The part of the curriculum a conversation works in: milestones below `floor` count as already known
    (nothing new from them, and they don't hold back the milestones after them); with a `ceiling`,
    milestones above it are left out entirely - no new items from them and no reviews of their items."""

    floor: str
    ceiling: str | None = None

    def takes_as_known(self, milestone: Milestone) -> bool:
        return cefr_rank(milestone.cefr_level) < cefr_rank(self.floor)

    def leaves_out(self, milestone: Milestone) -> bool:
        return self.ceiling is not None and cefr_rank(milestone.cefr_level) > cefr_rank(self.ceiling)

    def resting_level(self, milestones: list[Milestone]) -> str:
        """The CEFR level to talk at when nothing in scope is left to learn: the highest the curriculum
        reaches within the scope, but never below the floor."""
        reached = [m.cefr_level for m in milestones if not self.leaves_out(m)]
        top = max(reached, key=cefr_rank) if reached else self.floor
        return max(top, self.floor, key=cefr_rank)


def pair_scope(proficiency: Proficiency) -> LevelScope:
    """The learner's own level: a starting point - their progress takes them past it."""
    return LevelScope(floor=PROFICIENCY_LEVELS[proficiency].floor)


def fixed_scope(proficiency: Proficiency) -> LevelScope:
    """A level set for one conversation: it stays there, however far the learner gets elsewhere."""
    level = PROFICIENCY_LEVELS[proficiency]
    return LevelScope(floor=level.floor, ceiling=level.ceiling)


def conversation_scope(user: User, conversation: Conversation | None) -> LevelScope:
    """The conversation's own level if one is set, otherwise the learner's level in that pair (`user` is
    the learner as a learner of the conversation's pair)."""
    if conversation is not None and conversation.proficiency is not None:
        return fixed_scope(conversation.proficiency)
    return pair_scope(user.proficiency)
