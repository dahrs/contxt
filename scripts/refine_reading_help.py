from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.db.connection import init_db
from app.db.reading_help import list_help_options, set_refined_instructions
from app.languages import language_name
from app.llm import get_llm_client
from app.logging import configure_logging, get_logger
from app.readings.refine import refine_option

log = get_logger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Refine a language pair's reading-help instructions into full rulebooks now (the app also does "
            "this in the background once a pair's options exist), or store hand-checked instructions for "
            "one option. Either way, help already given with the old instructions is given again."
        )
    )
    parser.add_argument("native_lang", help="ISO 639-3 code, e.g. eng")
    parser.add_argument("target_lang", help="ISO 639-3 code, e.g. fra")
    parser.add_argument("--key", help="only this option (e.g. liaison)")
    parser.add_argument("--redo", action="store_true", help="also refine options already refined")
    parser.add_argument("--instructions-file", type=Path, help="store this file's text as --key's instructions")
    args = parser.parse_args()
    configure_logging()
    if args.instructions_file and not args.key:
        parser.error("--instructions-file needs --key")

    try:
        language_name(args.native_lang)
        language_name(args.target_lang)
        init_db()
        if args.instructions_file:
            text = args.instructions_file.read_text(encoding="utf-8").strip()
            set_refined_instructions(args.native_lang, args.target_lang, args.key, text)
            print(f"  [{args.key}] stored {len(text)} characters of instructions")
            return 0
        options = list_help_options(args.native_lang, args.target_lang)
        if options is None:
            print("  This pair has no reading-help options yet - run generate_reading_help.py first.")
            return 1
        for option in options:
            if (args.key and option.key != args.key) or (option.refined and not args.redo):
                continue
            refine_option(get_llm_client(), args.native_lang, args.target_lang, option)
            print(f"  [{option.key}] refined")
    except Exception:
        log.exception("failed to refine reading help for %s->%s", args.native_lang, args.target_lang)
        print(
            f"Failed to refine reading help for {args.native_lang}->{args.target_lang} - see logs/contxt.log",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
