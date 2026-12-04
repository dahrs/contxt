from __future__ import annotations

import argparse
import sys

from app.db.connection import init_db
from app.db.personas import get_beginner_teacher_persona, list_personas
from app.languages import language_name
from app.logging import configure_logging, get_logger
from app.persona.generation import fill_persona_roster

log = get_logger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Fill the persona roster for one target language (the app also does this on first need)."
    )
    parser.add_argument("target_lang", help="ISO 639-3 code, e.g. fra")
    args = parser.parse_args()
    configure_logging()

    try:
        language_name(args.target_lang)
        init_db()
        created = fill_persona_roster(args.target_lang)
    except Exception:
        log.exception("failed to generate personas for target_lang=%r", args.target_lang)
        print(f"Failed to generate personas for {args.target_lang!r} - see logs/contxt.log", file=sys.stderr)
        return 1

    for persona in list_personas(args.target_lang):
        print(f"  [{persona.id}] {persona.name}, {persona.age}, {persona.origin} - interests: {persona.interests}")
    teacher = get_beginner_teacher_persona(args.target_lang)
    if teacher is not None:
        print(f"  [{teacher.id}] {teacher.name}, {teacher.age}, {teacher.origin} (beginner-teacher)")
    print(f"Created {created} persona(s) for {args.target_lang!r}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
