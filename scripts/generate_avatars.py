from __future__ import annotations

import argparse
import sys

from app.config import settings
from app.db.connection import init_db
from app.db.models import AvatarKind, Persona
from app.db.personas import get_beginner_teacher_persona, get_persona, list_personas
from app.images.avatars import make_avatar
from app.logging import configure_logging, get_logger

log = get_logger(__name__)


def _roster(target_lang: str) -> list[Persona]:
    teacher = get_beginner_teacher_persona(target_lang)
    return list_personas(target_lang) + ([teacher] if teacher is not None else [])


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Make the missing persona avatars of a language (the app also does this on first need, when "
        "CONTXT_IMAGES_ENABLED is on). Each one is a paid Gemini image call."
    )
    parser.add_argument("target_lang", nargs="?", help="ISO 639-3 code, e.g. fra")
    parser.add_argument("--persona-id", type=int, action="append", default=[], help="only these personas")
    parser.add_argument("--kind", choices=["selfie", "hobby", "random"], help="force the kind of picture")
    parser.add_argument("--redo", action="store_true", help="replace avatars that already exist")
    parser.add_argument("--limit", type=int, default=0, help="stop after this many (0: no limit)")
    args = parser.parse_args()
    configure_logging()
    if not settings.gemini_api_key:
        print("No Gemini API key: set CONTXT_GEMINI_API_KEY in .env", file=sys.stderr)
        return 1
    if not args.target_lang and not args.persona_id:
        parser.error("give a target language or --persona-id")
    init_db()

    if args.persona_id:
        personas = [p for p in (get_persona(pid) for pid in args.persona_id) if p is not None]
    else:
        personas = _roster(args.target_lang)
    todo = [p for p in personas if args.redo or p.avatar_file is None]
    if args.limit:
        todo = todo[: args.limit]
    kind: AvatarKind | None = args.kind
    made = 0
    for persona in todo:
        try:
            path = make_avatar(persona, kind)
        except Exception:
            log.exception("failed to make the avatar of persona %d", persona.id)
            print(f"  [{persona.id}] {persona.name}: failed - see logs/contxt.log", file=sys.stderr)
            continue
        made += 1
        print(f"  [{persona.id}] {persona.name}: {settings.images_dir / path}")
    print(f"Made {made} of {len(todo)} avatar(s).")
    return 0 if made == len(todo) else 1


if __name__ == "__main__":
    raise SystemExit(main())
