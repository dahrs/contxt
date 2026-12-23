from __future__ import annotations

import argparse
import sys

from app.auth.security import hash_password
from app.curriculum.levels import DEFAULT_PROFICIENCY, PROFICIENCY_LEVELS
from app.db.connection import init_db
from app.db.users import create_user, get_user_by_username
from app.languages import language_name
from app.logging import configure_logging, get_logger

log = get_logger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a contxt account without going through invite-code signup.")
    parser.add_argument("username")
    parser.add_argument("password")
    parser.add_argument("display_name")
    parser.add_argument("native_lang", help="ISO 639-3 code, e.g. eng")
    parser.add_argument("target_lang", help="ISO 639-3 code, e.g. fra")
    parser.add_argument(
        "--level",
        choices=list(PROFICIENCY_LEVELS),
        default=DEFAULT_PROFICIENCY,
        help="their level in the language (complete_beginner: first conversation with the beginner-teacher)",
    )
    parser.add_argument("--email", default=None, help="optional, only used for proactive-message notifications")
    args = parser.parse_args()
    configure_logging()

    try:
        language_name(args.native_lang)
        language_name(args.target_lang)
        init_db()
        if get_user_by_username(args.username) is not None:
            print(f"User {args.username!r} already exists.", file=sys.stderr)
            return 1
        user = create_user(
            args.username,
            hash_password(args.password),
            args.display_name,
            args.native_lang,
            args.target_lang,
            proficiency=args.level,
            email=args.email,
        )
    except Exception:
        log.exception("failed to create user %r", args.username)
        print(f"Failed to create user {args.username!r} - see logs/contxt.log", file=sys.stderr)
        return 1

    print(f"Created user {user.username!r} (id={user.id}). Personas and content are generated on first use.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
