from __future__ import annotations

import argparse
import sys

from app.curriculum.generation import generate_milestone_items
from app.db.connection import init_db
from app.db.milestones import list_milestones
from app.languages import language_name
from app.llm.client import LLMError
from app.logging import configure_logging, get_logger

log = get_logger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate skill items for every milestone of one language pair, skipping milestones that "
        "already have content (the app otherwise generates them one at a time, as the learner gets there)."
    )
    parser.add_argument("native_lang", help="ISO 639-3 code, e.g. eng")
    parser.add_argument("target_lang", help="ISO 639-3 code, e.g. fra")
    args = parser.parse_args()
    configure_logging()

    try:
        language_name(args.native_lang)
        language_name(args.target_lang)
        init_db()
        milestones = list_milestones()
        created = 0
        failed: list[int] = []
        for milestone in milestones:
            try:
                count = generate_milestone_items(args.native_lang, args.target_lang, milestone)
            except (LLMError, ValueError) as exc:
                log.warning("milestone %d failed: %s", milestone.id, exc)
                print(f"  [{milestone.id}] {milestone.name}: FAILED ({exc})")
                failed.append(milestone.id)
                continue
            created += count
            print(f"  [{milestone.id}] {milestone.name}: {'created ' + str(count) if count else 'already present'}")
    except Exception:
        log.exception("failed to generate skill items for %r -> %r", args.native_lang, args.target_lang)
        print("Failed to generate skill items - see logs/contxt.log", file=sys.stderr)
        return 1

    print(f"Created {created} skill item(s) for {args.native_lang!r} -> {args.target_lang!r}.")
    if failed:
        print(f"Milestones {failed} failed - rerun to retry just those.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
