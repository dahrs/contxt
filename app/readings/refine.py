"""Turns a reading-help option's quick first-draft instructions into a full rulebook, in the background.

The first draft (app/readings/options.py) comes from one fast call that lists every option for the pair,
so a learner can pick help right away. Its instructions tend to be vague: on a hand-checked French set,
the drafted "liaison & silent letters" instructions got 72-86% of words right whatever the model, while
hand-written rules - an exact notation, every case listed with examples, what never gets marked, which
liaisons are required, optional or forbidden - got 96%. This does the same work, once per pair and
option: draft the rulebook, try it on tricky messages the model writes for it, review the results and
fix the rules that caused mistakes. Learners of the pair all share the result.
"""

from __future__ import annotations

from datetime import timedelta

from pydantic import BaseModel

from app.background import ensure_generated
from app.config import settings
from app.db.models import ReadingHelpOption, ReadingSpan
from app.db.reading_help import list_help_options, set_refined_instructions
from app.languages import language_name
from app.llm import get_llm_client
from app.llm.client import LLMClient, ResponseT
from app.logging import get_logger
from app.readings.annotate import annotate

log = get_logger(__name__)

# A failed refinement is retried later; meanwhile the first draft keeps working.
_RETRY_AFTER = timedelta(hours=1)
_TEST_MESSAGES = 12


class _Rulebook(BaseModel):
    instructions: str = ""


class _TestMessages(BaseModel):
    messages: list[str] = []


class _Revision(BaseModel):
    mistakes: list[str] = []
    instructions: str = ""


def _job_key(native_lang: str, target_lang: str) -> str:
    return f"reading_help_refine:{native_lang}:{target_lang}"


def request_refinement(native_lang: str, target_lang: str, options: list[ReadingHelpOption]) -> None:
    """Starts refining the pair's options that are still first drafts, unless that's under way or failed
    a moment ago."""
    ensure_generated(
        _job_key(native_lang, target_lang),
        done=all(option.refined for option in options),
        generate=lambda: refine_pair(native_lang, target_lang),
        retry_after=_RETRY_AFTER,
    )


def refine_pair(native_lang: str, target_lang: str) -> None:
    """Refines each of the pair's unrefined options, one after the other. Raises LLMError if a call fails
    (options refined before it stay refined)."""
    for option in list_help_options(native_lang, target_lang) or []:
        if not option.refined:
            refine_option(get_llm_client(), native_lang, target_lang, option)


def _call(llm: LLMClient, system_prompt: str, user_prompt: str, response_model: type[ResponseT]) -> ResponseT:
    return llm.judge(
        system_prompt,
        user_prompt,
        response_model,
        timeout_seconds=settings.reading_help_timeout_seconds,
        model=settings.reading_help_model,
        effort=settings.reading_help_effort,
    )


def refine_option(llm: LLMClient, native_lang: str, target_lang: str, option: ReadingHelpOption) -> None:
    native, target = language_name(native_lang), language_name(target_lang)
    about = _describe(option)
    draft = _call(llm, _draft_prompt(native, target, option), about, _Rulebook)
    if not draft.instructions.strip():
        raise ValueError(f"no rulebook drafted for {native_lang}->{target_lang} {option.key}")
    drafted = option.model_copy(update={"instructions": draft.instructions.strip()})

    tests = _call(
        llm, _test_prompt(native, target, option), f"{about}\n\nRules:\n{drafted.instructions}", _TestMessages
    )
    messages = [message.strip() for message in tests.messages if message.strip()][:_TEST_MESSAGES]
    final = drafted.instructions
    if messages:
        results = annotate(llm, native_lang, target_lang, drafted, messages)
        review = _call(
            llm,
            _review_prompt(native, target, option),
            f"{about}\n\nRules:\n{drafted.instructions}\n\nResults:\n{_show(messages, results)}",
            _Revision,
        )
        log.info(
            "reading help %s->%s %s: %d mistake(s) in the trial: %s",
            native_lang,
            target_lang,
            option.key,
            len(review.mistakes),
            review.mistakes,
        )
        if review.instructions.strip():
            final = review.instructions.strip()
    set_refined_instructions(native_lang, target_lang, option.key, final)
    log.info("refined reading help %s->%s %s (%d chars)", native_lang, target_lang, option.key, len(final))


def _describe(option: ReadingHelpOption) -> str:
    shown = (
        "inline: the piece itself is shown rewritten with the marks added, so the help may only add marks "
        "around or on its letters and must never add, remove or change a letter"
        if option.display == "inline"
        else "above: the help is shown in small type above the piece"
    )
    pieces = "each run of Han characters" if option.applies_to == "logographs" else "each word"
    return (
        f"Help: {option.label}\nWhat it's for: {option.description}\nExample: {option.example}\n"
        f"Shown: {shown}\nAnnotated: {pieces}, one at a time, with its whole message for context\n"
        f"First-draft instructions:\n{option.instructions}"
    )


def _draft_prompt(native: str, target: str, option: ReadingHelpOption) -> str:
    return f"""\
A native {native} speaker is learning {target} by texting with native speakers. Under each {target} \
message the app shows reading help: "{option.label}". Another model adds it to each piece of every \
message, following only the instructions you write now. A first draft of them exists but it's too vague: \
models following it apply it unevenly and skip whole cases.

Write the instructions as a complete, precise rulebook for {target}, the way an expert phonetician and \
teacher of {target} would. It must:
- Define the notation exactly, one single way of writing each thing - never "X or Y". If a mark joins \
two words (a liaison tie, a sandhi or linking mark), say it goes at the end of the first word only.
- Go through every case where this help has something to show in {target}, systematically (by letter, \
ending, word class, sound change - whatever fits this help), each case with one or two examples of \
everyday words written exactly as the annotation should look. Don't stop at the obvious cases: include \
the ones learners and models most often miss.
- Say just as clearly what never gets marked, so nothing is over-marked (for instance, letters that only \
spell one sound together with others).
- Cover what depends on context: the help shows how the word is said in this sentence in standard \
everyday speech. For a sound change between words, list where it's required, where it's optional (and \
which optional ones to show), and where it's forbidden.
- List the common exceptions by name.
- Say what to do with numerals, names and words from other languages.
Keep every example consistent with every rule. No commentary or headings about the task: only the \
instructions themselves, which the annotating model reads before annotating each piece."""


def _test_prompt(native: str, target: str, option: ReadingHelpOption) -> str:
    return f"""\
You're testing reading-help instructions for {target} ("{option.label}") before a {native}-speaking \
learner relies on them. Write {_TEST_MESSAGES} short, natural {target} chat messages, the kind friends \
text each other, of one or two sentences each. Pack them with the cases that are hardest to get right \
with these rules: exceptions, context-dependent cases, sound changes between words (required, optional \
and forbidden ones), easily over-marked letters, numbers. Vary the topics and the words."""


def _review_prompt(native: str, target: str, option: ReadingHelpOption) -> str:
    return f"""\
You're an expert in {target} pronunciation and spelling, checking reading help ("{option.label}") that \
another model added to {target} chat messages for a {native}-speaking learner, following the rules given. \
Each word is listed with the help it got.

1. In `mistakes`, list every word whose help is wrong or missing, against how a native speaker actually \
says that sentence in standard everyday speech - not against the rules: the rules may be what's wrong. \
One line each: the word, what it got, what it should be, and why.
2. In `instructions`, return the full rules again, fixed so those mistakes can't happen again: add or \
sharpen the rules, cases, exceptions and examples behind them, and remove anything wrong or ambiguous. \
Keep what already works; the notation stays the same unless it caused a mistake. Only the instructions \
themselves, no commentary. If there was no mistake, return the rules unchanged."""


def _words(text: str) -> list[str]:
    return [word for word in (raw.strip('.,!?;:«»"()…') for raw in text.split()) if word]


def _show(messages: list[str], results: list[list[ReadingSpan] | None]) -> str:
    blocks = []
    for number, (message, spans) in enumerate(zip(messages, results, strict=True), 1):
        lines = []
        for span in spans or [ReadingSpan(text=message)]:
            if span.reading:
                lines.append(f"  {span.text.strip()} → {span.reading}")
            else:
                lines += [f"  {word} → (nothing)" for word in _words(span.text)]
        blocks.append(f"[{number}] {message}\n" + "\n".join(lines))
    return "\n\n".join(blocks)
