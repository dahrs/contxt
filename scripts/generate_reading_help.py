from __future__ import annotations

import argparse
import sys

from app.db.connection import init_db
from app.languages import language_name
from app.logging import configure_logging, get_logger
from app.readings.options import generate_help_options

log = get_logger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Generate (or regenerate) the reading-help options offered for one language pair - the app also "
            "does this on first need. Learners who picked an option that disappears get the new default."
        )
    )
    parser.add_argument("native_lang", help="ISO 639-3 code, e.g. eng")
    parser.add_argument("target_lang", help="ISO 639-3 code, e.g. jpn")
    args = parser.parse_args()
    configure_logging()

    try:
        language_name(args.native_lang)
        language_name(args.target_lang)
        init_db()
        options = generate_help_options(args.native_lang, args.target_lang)
    except Exception:
        log.exception("failed to generate reading help for %s->%s", args.native_lang, args.target_lang)
        print(
            f"Failed to generate reading help for {args.native_lang}->{args.target_lang} - see logs/contxt.log",
            file=sys.stderr,
        )
        return 1

    for option in options:
        default = " (default)" if option.is_default else ""
        print(f"  [{option.key}]{default} {option.label}: {option.example}")
        print(f"      {option.description}")
    if not options:
        print("  No reading help is useful for this pair.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
