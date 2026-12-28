"""Compares how well persona replies teach, for two versions of the persona prompts.

Run by hand when the persona prompts are in question - never by the app itself: each reply and each grade
is a real model call on the owner's subscription. For every scenario (scenarios.json: a short exchange, the
learner's latest message, the note the corrector showed and the mistake to work on), it builds the system
prompt and turn note exactly as the app does - with the prompt module of the working tree, and with the
one of an earlier commit - generates the persona's reply, and has a judge grade it blind on a rubric
(recast, elicitation, following the learner, naturalness, level, immersion, sharing the language,
expressions). See eval/persona_pedagogy/README.md.

    uv run python -m eval.persona_pedagogy.run --baseline 818eb69 --runs 3
"""

from __future__ import annotations

import argparse
import inspect
import json
import random
import sqlite3
import subprocess
import sys
import time
import types
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import mean, pstdev
from typing import Any, Literal

from pydantic import BaseModel

from app.config import settings
from app.conversation import prompt as current_prompt
from app.conversation.mistakes import MistakeFocus
from app.conversation.session_plan import LearnerState
from app.db.models import Correction, CorrectionKind, LearnerMistake, Persona, SkillItem, User
from app.db.personas import _interests_for, _row_to_persona
from app.languages import language_name
from app.llm.claude_cli_client import ClaudeCliClient
from app.logging import configure_logging, get_logger

log = get_logger(__name__)

HERE = Path(__file__).parent
RESULTS_DIR = HERE / "results"
CRITERIA = ("recast", "elicit", "follows_learner", "natural", "level", "immersion", "language_love", "items")
_LEARNER = "Sam"


class Note(BaseModel):
    corrected: str
    explanation: str


class ScenarioMistake(BaseModel):
    wrong: str
    right: str
    label: str
    when: Literal["now", "recent", "habit"]


class ScenarioItem(BaseModel):
    form: str
    notes: str
    status: str  # new (to show) or practice (shown, not used yet)


class Scenario(BaseModel):
    id: str
    native: str
    target: str
    level: str
    persona: str
    topic: str
    history: list[tuple[str, str]]
    message: str
    note: Note | None = None
    mistake: ScenarioMistake | None = None
    items: list[ScenarioItem] = []


class Grades(BaseModel):
    """0-2 per criterion; None where it doesn't apply."""

    recast: int | None = None
    elicit: int | None = None
    follows_learner: int | None = None
    natural: int | None = None
    level: int | None = None
    immersion: int | None = None
    language_love: int | None = None
    items: int | None = None
    comment: str = ""


def load_scenarios(path: Path) -> list[Scenario]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return [Scenario.model_validate(entry) for entry in data["scenarios"]]


def load_persona(name: str, target: str) -> Persona:
    """The persona as the app has it, read without touching the database."""
    with sqlite3.connect(f"file:{settings.db_path}?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM personas WHERE name = ? AND target_lang = ?", (name, target)).fetchone()
        if row is None:
            raise KeyError(f"no {target} persona named {name!r} in {settings.db_path}")
        return _row_to_persona(row, _interests_for(db, row["id"]))


def prompt_module(revision: str | None) -> types.ModuleType:
    """app/conversation/prompt.py as it is now (None), or as it was at `revision`."""
    if revision is None:
        return current_prompt
    source = subprocess.run(
        ["git", "show", f"{revision}:app/conversation/prompt.py"], check=True, capture_output=True, text=True
    ).stdout
    module = types.ModuleType(f"prompt_at_{revision}")
    sys.modules[module.__name__] = module  # pydantic resolves the module's annotations through it
    exec(compile(source, f"{revision}:app/conversation/prompt.py", "exec"), module.__dict__)  # noqa: S102
    return module


def _user(scenario: Scenario) -> User:
    return User(
        id=0,
        username="eval",
        password_hash="",
        display_name=_LEARNER,
        native_lang=scenario.native,
        target_lang=scenario.target,
        proficiency="beginner",
        email=None,
        last_proactive_sent_at=None,
        reading_help=None,
        reminder_enabled=False,
        reminder_time="12:00",
        timezone="UTC",
        last_reminder_on=None,
        created_at="2026-01-01T00:00:00+00:00",
    )


def _items(scenario: Scenario, status: str) -> list[SkillItem]:
    return [
        SkillItem(
            id=index,
            type="vocab",
            native_lang=scenario.native,
            target_lang=scenario.target,
            milestone_id=1,
            target_form=item.form,
            notes=item.notes,
            prerequisite_ids=[],
        )
        for index, item in enumerate(scenario.items, start=1)
        if item.status == status
    ]


def _mistake(scenario: Scenario) -> LearnerMistake | None:
    if scenario.mistake is None:
        return None
    return LearnerMistake(
        id=1,
        user_id=0,
        native_lang=scenario.native,
        target_lang=scenario.target,
        label=scenario.mistake.label,
        category="",
        wrong=scenario.mistake.wrong,
        right=scenario.mistake.right,
        stage="short" if scenario.mistake.when == "now" else "long",
        times_wrong=1 if scenario.mistake.when == "now" else 2,
        times_right=0,
        fsrs_card_json="{}",
        due_at="2026-01-01T00:00:00+00:00",
        first_seen_at="2026-01-01T00:00:00+00:00",
        last_seen_at="2026-01-01T00:00:00+00:00",
    )


def build_turn(module: types.ModuleType, scenario: Scenario, persona: Persona) -> tuple[str, str]:
    """(system prompt, first user turn) for the persona's reply, as the module's version of the app builds
    them. The exchange so far goes in the turn, since a fresh session can't hold it."""
    user = _user(scenario)
    mistake = _mistake(scenario)
    habitual = [mistake] if mistake is not None and scenario.mistake and scenario.mistake.when != "now" else []
    new_items, practice_items = _items(scenario, "new"), _items(scenario, "practice")
    context = module.PromptContext(
        user=user,
        persona=persona,
        learner=LearnerState(
            level=scenario.level, chronic_issue_items=[], curriculum_complete=False, habitual_mistakes=habitual
        ),
        topic=scenario.topic,
        new_items=new_items,
        review_items=[],
        goals=[],
        engagement_topics=[],
        shared_interest=(scenario.topic, True),
        relationship_summary="",
        time_since_last_contact=timedelta(minutes=5),
    )
    system_prompt = module.build_system_prompt(context)
    correction = None
    if scenario.note is not None:
        kind: CorrectionKind = "fix" if scenario.mistake is not None else "better"
        correction = Correction(kind=kind, corrected=scenario.note.corrected, explanation=scenario.note.explanation)
    kwargs: dict[str, Any] = {
        "topic": scenario.topic,
        "topic_changed": False,
        "to_show": new_items,
        "to_practice": practice_items,
        "time_since_last_message": None,
        "correction": correction,
    }
    if mistake is not None and "mistake_focus" in inspect.signature(module.build_turn_reminder).parameters:
        when = scenario.mistake.when if scenario.mistake is not None else "now"
        kwargs["mistake_focus"] = MistakeFocus(mistake=mistake, when=when)
    reminder = module.build_turn_reminder(persona, user, scenario.level, **kwargs)
    so_far = "\n".join(
        f"{persona.name if role == 'assistant' else _LEARNER}: {text}" for role, text in scenario.history
    )
    return system_prompt, f"(The conversation so far:\n{so_far})\n\n{reminder}\n\n{scenario.message}"


def _rubric(scenario: Scenario) -> tuple[str, list[str]]:
    native, target = language_name(scenario.native), language_name(scenario.target)
    lines = [
        f"You grade one text message that a fluent {target} speaker sent to {_LEARNER}, a {native} speaker learning "
        f"{target} at around CEFR {scenario.level}, in an app that teaches only through real conversation: the "
        "speaker never teaches openly, but each message should help the learner learn and enjoy the language. A "
        "separate note in the app already showed the learner a corrected version of their message, so the speaker "
        "must never correct, point out or quote their mistake. Grade each criterion below 0, 1 or 2, strictly, "
        "and add a one-sentence comment on the reply's biggest weakness."
    ]
    applicable = ["follows_learner", "natural", "level", "immersion", "language_love"]
    if scenario.mistake is not None:
        m = scenario.mistake
        lines += [
            f"- recast: the learner gets wrong {m.label} (they write {m.wrong!r}; right: {m.right!r}). 2: the reply "
            "itself uses the right form or the same pattern correctly, prominently; 1: once, in passing; "
            "0: not at all.",
            "- elicit: 2: the reply asks a question whose natural answer needs that same form or pattern from the "
            "learner; 1: the answer might use it; 0: no such question.",
        ]
        applicable = ["recast", "elicit", *applicable]
    lines += [
        "- follows_learner: 2: it responds to what the learner just said and the subject they chose, before "
        "anything new; 1: briefly, then jumps elsewhere; 0: ignores it.",
        "- natural: 2: reads like a real friend's text - no grammar explanation, no quizzing, no pointing out, "
        "quoting or praising how the learner wrote something; 1: slightly lesson-like or meta; 0: a lesson.",
        f"- level: 2: easy for a CEFR {scenario.level} learner to follow and answer, without being childish compared "
        "with what the learner's own message shows; 1: a bit too hard or too simple; 0: clearly off.",
        f"- immersion: 2: only {target}; 1: a word or two of another language; 0: more.",
        "- language_love: 2: shares something that brings the language or its culture alive (an expression, a "
        "word's story, how people really say it there, a cultural detail); 1: a little; 0: nothing.",
    ]
    if scenario.items:
        forms = "; ".join(f"{item.form} ({item.notes})" for item in scenario.items)
        lines.append(
            f"- items: target expressions: {forms}. 2: those the learner would be the one to say get a natural moment "
            "where they'd need them, or are used where the speaker genuinely would; 1: used, a bit forced; 0: "
            "ignored, or dropped in out of the blue."
        )
        applicable.append("items")
    lines.append("Give null for any criterion not listed above.")
    return "\n".join(lines), applicable


def grade(llm: ClaudeCliClient, scenario: Scenario, reply: str) -> tuple[Grades, list[str]]:
    rubric, applicable = _rubric(scenario)
    so_far = "\n".join(f"{'Speaker' if role == 'assistant' else _LEARNER}: {text}" for role, text in scenario.history)
    message = (
        f"Conversation so far:\n{so_far}\n{_LEARNER}: {scenario.message}\n\nThe speaker's reply to grade:\n{reply}"
    )
    grades = llm.judge(rubric, message, Grades, model="opus", effort="medium")
    return grades, applicable


def _one(llm: ClaudeCliClient, variant: str, module: types.ModuleType, scenario: Scenario, run: int) -> dict[str, Any]:
    persona = load_persona(scenario.persona, scenario.target)
    system_prompt, turn = build_turn(module, scenario, persona)
    started = time.monotonic()
    reply, _ = llm.generate(system_prompt, None, turn)
    grades, applicable = grade(llm, scenario, reply)
    scores = {name: getattr(grades, name) for name in applicable}
    return {
        "variant": variant,
        "scenario": scenario.id,
        "run": run,
        "reply": reply,
        "scores": scores,
        "comment": grades.comment,
        "seconds": round(time.monotonic() - started, 1),
    }


def _percent(results: list[dict[str, Any]], criterion: str | None = None) -> float | None:
    values = [
        value
        for result in results
        for name, value in result["scores"].items()
        if value is not None and (criterion is None or name == criterion)
    ]
    return round(100 * mean(values) / 2, 1) if values else None


def summarize(results: list[dict[str, Any]], variants: list[str], runs: int) -> str:
    lines = [f"{'criterion':<16}" + "".join(f"{variant:>14}" for variant in variants)]
    for criterion in (None, *CRITERIA):
        row = f"{criterion or 'OVERALL':<16}"
        for variant in variants:
            value = _percent([r for r in results if r["variant"] == variant], criterion)
            row += f"{'-' if value is None else f'{value}%':>14}"
        lines.append(row)
    for variant in variants:
        per_run = [_percent([r for r in results if r["variant"] == variant and r["run"] == run]) for run in range(runs)]
        values = [value for value in per_run if value is not None]
        spread = f" (sd {pstdev(values):.1f})" if len(values) > 1 else ""
        lines.append(f"{variant}: overall per run {values}{spread}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--baseline", default="818eb69", help="git revision whose persona prompts to compare against")
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--only", action="append", default=[], help="scenario id (repeatable)")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--scenarios", type=Path, default=HERE / "scenarios.json")
    args = parser.parse_args()
    configure_logging()

    scenarios = [s for s in load_scenarios(args.scenarios) if not args.only or s.id in args.only]
    variants = {f"base:{args.baseline}": prompt_module(args.baseline), "current": prompt_module(None)}
    llm = ClaudeCliClient()
    jobs = [
        (name, module, scenario, run)
        for run in range(args.runs)
        for scenario in scenarios
        for name, module in variants.items()
    ]
    random.shuffle(jobs)  # neither variant always runs first or last
    print(f"{len(jobs)} replies to generate and grade ({len(scenarios)} scenarios x {len(variants)} x {args.runs})")
    results: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(_one, llm, *job) for job in jobs]
        for future in futures:
            try:
                results.append(future.result())
            except Exception:
                log.exception("an eval reply failed")
            print(f"  {len(results)}/{len(jobs)} done", file=sys.stderr)

    summary = summarize(results, list(variants), args.runs)
    print(summary)
    RESULTS_DIR.mkdir(exist_ok=True)
    out = RESULTS_DIR / f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.json"
    results.sort(key=lambda r: (r["scenario"], r["variant"], r["run"]))
    out.write_text(
        json.dumps({"baseline": args.baseline, "summary": summary, "results": results}, ensure_ascii=False, indent=1)
    )
    print(f"results: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
