from __future__ import annotations

import sys

from pydantic import BaseModel

from app.db.connection import init_db
from app.db.milestones import create_milestone, list_milestones
from app.llm import get_llm_client
from app.logging import configure_logging, get_logger

log = get_logger(__name__)

_GENERATION_TIMEOUT_SECONDS = 600


class _GeneratedMilestone(BaseModel):
    key: str
    name: str
    description: str
    cefr_level: str
    prerequisite_keys: list[str] = []


class _GeneratedMilestones(BaseModel):
    milestones: list[_GeneratedMilestone]


_SYSTEM_PROMPT = (
    "You design the language-independent skeleton of a communicative curriculum for a conversational "
    "language-learning app: a sequence of milestones every learner works through, whatever language they learn "
    "(the actual content is generated separately per language pair). Generate 15-25 milestones spanning CEFR A1 "
    "to B1/B2, starting from the most basic (phrases needed to keep a conversation going at all - asking someone "
    "to repeat or slow down - then greetings, then simple transactions) and building up (introducing yourself, "
    "daily routines, directions, making plans, opinions, telling stories in the past, and so on). Each milestone: "
    "key (unique snake_case id), name (a few words), description (one sentence naming the concrete communicative "
    "goal, e.g. 'Can order food and ask for the bill'), cefr_level (e.g. 'A1'), prerequisite_keys (milestones "
    "that must come first - empty only for genuinely foundational ones; it's a DAG, not a line). List them so "
    "every prerequisite comes before the milestones that need it."
)


def main() -> int:
    configure_logging()
    try:
        init_db()
        if list_milestones():
            print("Milestones already exist - refusing to create a second sequence.", file=sys.stderr)
            return 1
        batch = get_llm_client().judge(
            _SYSTEM_PROMPT,
            "Generate the milestone sequence.",
            _GeneratedMilestones,
            timeout_seconds=_GENERATION_TIMEOUT_SECONDS,
            effort="medium",
        )
        key_to_id: dict[str, int] = {}
        for generated in batch.milestones:
            missing = [key for key in generated.prerequisite_keys if key not in key_to_id]
            if missing:
                raise ValueError(f"milestone {generated.key!r} lists prerequisites {missing} that don't come before it")
            milestone = create_milestone(
                name=generated.name,
                description=generated.description,
                cefr_level=generated.cefr_level,
                prerequisite_ids=[key_to_id[key] for key in generated.prerequisite_keys],
            )
            key_to_id[generated.key] = milestone.id
            print(f"  [{milestone.id}] {milestone.cefr_level} {milestone.name} - {milestone.description}")
    except Exception:
        log.exception("failed to generate milestones")
        print("Failed to generate milestones - see logs/contxt.log", file=sys.stderr)
        return 1

    print(f"Created {len(key_to_id)} milestones.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
