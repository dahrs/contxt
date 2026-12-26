"""Measures reading help against an answer key, for one or more model/effort settings.

Run by hand when instructions, models or efforts are in question - never by the app itself (each run is
a few real model calls on the owner's subscription). It annotates the key's messages exactly as the app
does (app/readings/annotate.annotate, with the pair's stored option, or other instructions from a file)
and scores the help shown for each piece. See eval/reading_help/README.md.

    uv run python -m eval.reading_help.run eng fra liaison --config opus:high --config opus:low --runs 3
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from typing import Any

from app.config import Effort, settings
from app.db.models import ReadingHelpOption, ReadingSpan
from app.llm import claude_cli_client
from app.llm.claude_cli_client import ClaudeCliClient
from app.logging import configure_logging, get_logger
from app.readings.annotate import annotate, find_pieces
from eval.reading_help.answer_key import AnswerKey, key_path, load_key
from eval.reading_help.scoring import Score, score_message

log = get_logger(__name__)

RESULTS_DIR = Path(__file__).parent / "results"
_EFFORTS: tuple[Effort, ...] = ("low", "medium", "high")


def stored_option(native_lang: str, target_lang: str, help_key: str) -> ReadingHelpOption:
    """The pair's option as the app has it, read without touching the database."""
    with sqlite3.connect(f"file:{settings.db_path}?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        row = db.execute(
            "SELECT * FROM reading_help_options WHERE native_lang = ? AND target_lang = ? AND key = ?",
            (native_lang, target_lang, help_key),
        ).fetchone()
    if row is None:
        raise KeyError(f"no reading help option {help_key!r} for {native_lang}->{target_lang} in {settings.db_path}")
    return ReadingHelpOption(
        key=row["key"],
        label=row["label"],
        description=row["description"],
        example=row["example"],
        instructions=row["instructions"],
        applies_to=row["applies_to"],
        display=row["display"],
        is_default=bool(row["is_default"]),
    )


def piece_readings(text: str, spans: list[ReadingSpan] | None, option: ReadingHelpOption) -> list[str]:
    """The help shown for each piece the app annotates in `text` (its own text where there's none)."""
    placed: list[tuple[int, int, ReadingSpan]] = []
    offset = 0
    for span in spans or [ReadingSpan(text=text)]:
        placed.append((offset, offset + len(span.text), span))
        offset += len(span.text)
    readings = []
    for start, end in find_pieces(text, option):
        parts = []
        for span_start, span_end, span in placed:
            if span_start < end and span_end > start:
                if span.reading:
                    parts.append(span.reading)
                else:
                    parts.append(text[max(start, span_start) : min(end, span_end)])
        readings.append("".join(parts))
    return readings


def run_once(key: AnswerKey, option: ReadingHelpOption, model: str, effort: Effort) -> dict[str, Any]:
    """One annotation of the whole key with this model and effort, scored. Raises LLMError if a call fails."""
    settings.reading_help_model, settings.reading_help_effort = model, effort
    cost = 0.0
    real_run = claude_cli_client._run

    def counting_run(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal cost
        payload = real_run(*args, **kwargs)
        cost += float(payload.get("total_cost_usd") or 0)
        return payload

    claude_cli_client._run = counting_run  # this process only runs this one job
    started = time.monotonic()
    texts = [message.text for message in key.messages]
    results = annotate(ClaudeCliClient(), key.native_lang, key.target_lang, option, texts)
    seconds = time.monotonic() - started
    total = Score()
    readings = []
    for message, spans in zip(key.messages, results, strict=True):
        given = piece_readings(message.text, spans, option)
        readings.append(given)
        total.add(score_message(message, given, key.scorer))
    return {
        **total.summary(),
        "cost_usd": round(cost, 3),
        "seconds": round(seconds),
        "mistakes": total.mistakes,
        "readings": readings,
    }


def _job(key: AnswerKey, option: ReadingHelpOption, model: str, effort: Effort, run: int, out: Path) -> dict[str, Any]:
    configure_logging()
    try:
        result = run_once(key, option, model, effort)
    except Exception as exc:
        log.exception("reading help eval %s:%s run %d failed", model, effort, run)
        result = {"error": str(exc)[:500]}
    result = {"config": f"{model}:{effort}", "run": run, **result}
    (out / f"{model}-{effort}-run{run}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))
    return result


def _config(value: str) -> tuple[str, Effort]:
    model, _, effort = value.partition(":")
    for allowed in _EFFORTS:
        if effort == allowed and model:
            return model, allowed
    raise argparse.ArgumentTypeError(f"expected model:effort with effort one of {_EFFORTS}, got {value!r}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Score reading help against a hand-checked answer key.")
    parser.add_argument("native_lang", help="ISO 639-3 code, e.g. eng")
    parser.add_argument("target_lang", help="ISO 639-3 code, e.g. fra")
    parser.add_argument("help_key", help="the option's key, e.g. liaison")
    parser.add_argument(
        "--config",
        type=_config,
        action="append",
        help="model:effort to try, repeatable (default: the reading-help settings)",
    )
    parser.add_argument("--runs", type=int, default=1, help="runs per config, to see run-to-run variation")
    parser.add_argument("--instructions", type=Path, help="try these instructions instead of the stored ones")
    parser.add_argument("--key-file", type=Path, help="answer key (default: answer_keys/<native>-<target>-<key>.json)")
    parser.add_argument("--jobs", type=int, default=3, help="runs at a time")
    parser.add_argument("--out", type=Path, help="where to write each run's results (default: a new results/ dir)")
    args = parser.parse_args()
    configure_logging()
    configs: list[tuple[str, Effort]] = args.config or [(settings.reading_help_model, settings.reading_help_effort)]
    out: Path = args.out or RESULTS_DIR / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")

    try:
        option = stored_option(args.native_lang, args.target_lang, args.help_key)
        if args.instructions:
            option = option.model_copy(update={"instructions": args.instructions.read_text(encoding="utf-8").strip()})
        key = load_key(args.key_file or key_path(args.native_lang, args.target_lang, args.help_key), option)
        out.mkdir(parents=True, exist_ok=True)
        jobs = [(model, effort, run) for model, effort in configs for run in range(1, args.runs + 1)]
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            futures = [pool.submit(_job, key, option, model, effort, run, out) for model, effort, run in jobs]
            results = [future.result() for future in futures]
    except Exception:
        log.exception("reading help eval failed")
        print("Reading help eval failed - see logs/contxt.log", file=sys.stderr)
        return 1

    print(f"{key.scorer} scoring, {sum(len(m.pieces) for m in key.messages)} pieces; results in {out}")
    for model, effort in configs:
        runs = [r for r in results if r["config"] == f"{model}:{effort}"]
        done = [r for r in runs if "error" not in r]
        if not done:
            print(f"  {model}:{effort}: failed - {runs[0].get('error')}")
            continue
        accuracy = [r["piece_accuracy"] for r in done]
        spread = f" ({min(accuracy):.1%}-{max(accuracy):.1%})" if len(done) > 1 else ""
        print(
            f"  {model}:{effort}: {mean(accuracy):.1%} of pieces right{spread} over {len(done)} run(s), "
            f"${mean(r['cost_usd'] for r in done):.2f} and {mean(r['seconds'] for r in done):.0f}s a run"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
