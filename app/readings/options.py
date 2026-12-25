"""Which kinds of reading help a learner can pick from, per language pair - generated once by the model.

What's useful depends on both languages: a Japanese learner may want kana over kanji, romaji or IPA; a
Russian learner stress marks, a transliteration or IPA - but no transliteration if their own language
is already written in Cyrillic. The model lists what fits the pair; the learner picks one in Settings.
"""

from __future__ import annotations

import re
from datetime import timedelta

from pydantic import BaseModel

from app.background import ensure_generated
from app.db.models import READING_HELP_OFF, ReadingHelpDisplay, ReadingHelpOption, ReadingHelpTarget, User
from app.db.reading_help import list_help_options, save_help_options
from app.languages import language_name
from app.llm import get_llm_client
from app.logging import get_logger
from app.readings.refine import request_refinement

log = get_logger(__name__)

MAX_OPTIONS = 6
# A failed generation isn't retried on every page view: the chat page polls every few seconds.
_RETRY_AFTER = timedelta(minutes=10)
_KEY = re.compile(r"[^a-z0-9]+")
# The app's own "no help" choice; the model is told not to list one, but may anyway.
_NO_HELP_KEYS = {READING_HELP_OFF, "none", "no-help"}


class _GeneratedOption(BaseModel):
    key: str = ""
    label: str = ""
    description: str = ""
    example: str = ""
    instructions: str = ""
    applies_to: ReadingHelpTarget = "words"
    display: ReadingHelpDisplay = "above"


class _GeneratedOptions(BaseModel):
    options: list[_GeneratedOption] = []
    default_key: str = ""


def _prompt(native: str, target: str) -> str:
    return f"""\
A native {native} speaker is learning {target} by texting with native speakers. Under each {target} \
message the app can show one kind of reading help, which the learner picks in their settings. List the \
kinds of reading help that are genuinely useful for this learner, most useful first, at most {MAX_OPTIONS}. \
Include everything worthwhile; the app adds "none" itself, so don't list it.

Kinds to consider, keeping only those that make sense for {target} read by a {native} speaker:
- Readings for characters whose pronunciation isn't spelled out: kana over kanji (Japanese), pinyin or \
zhuyin over hanzi (Chinese).
- Marks that {target}'s ordinary spelling leaves out: stress accents (Russian, Ukrainian), short vowels / \
harakat (Arabic, Persian), niqqud (Hebrew), tone or vowel-length marks.
- The standard romanization of {target}, if it isn't written in Latin letters (Hepburn romaji, pinyin, \
Revised Romanization of Korean, ISO 9 or BGN for Cyrillic, IAST for Devanagari, ...), and any widely used \
informal one (Arabizi for Arabic).
- A transliteration into the script of {native}, following {native} spelling habits, when that differs \
from a plain romanization: e.g. Japanese for a Russian speaker in Cyrillic (Polivanov), Korean for a \
Japanese speaker in katakana, or "sounds like" spellings of French for a Spanish speaker. Never a \
transliteration into the script {target} is already written in (no Cyrillic transliteration of Russian \
for a Ukrainian speaker, no romanization of Spanish for an English speaker).
- IPA, for any language.

For each kind:
- key: a short lowercase slug, e.g. "kana", "romaji", "stress", "ipa".
- label: a short name for the settings page, in English, e.g. "Kana over kanji", "Stress marks".
- description: one sentence in English saying what it shows and why it helps this learner.
- example: one short {target} word or phrase with the help applied, e.g. "写真 → しゃしん" or \
"молоко → молоко́".
- instructions: precise instructions for annotating one piece of a {target} message with this help \
(which system or conventions to follow, what to do with numbers or foreign words). Another model \
follows them without seeing this list.
- applies_to: "logographs" if the help goes only over Han characters (kana over kanji, pinyin over hanzi); \
otherwise "words" (every word gets it).
- display: "inline" if the help only adds marks to the original letters without changing them (stress \
accents, vowel marks, niqqud), so the text itself is shown with the marks; otherwise "above" (shown \
small above the words).

default_key: the key of the kind a typical {native}-speaking learner of {target} should see until they \
choose, or "" if {target} is comfortably readable for them without help."""


def _clean(generated: _GeneratedOptions) -> list[ReadingHelpOption]:
    options: list[ReadingHelpOption] = []
    default_key = _KEY.sub("-", generated.default_key.lower()).strip("-")
    for option in generated.options:
        key = _KEY.sub("-", option.key.lower()).strip("-")
        if not key or key in _NO_HELP_KEYS or key in {o.key for o in options}:
            continue
        if not (option.label.strip() and option.instructions.strip()):
            continue
        options.append(
            ReadingHelpOption(
                key=key,
                label=option.label.strip(),
                description=option.description.strip(),
                example=option.example.strip(),
                instructions=option.instructions.strip(),
                applies_to=option.applies_to,
                # Marks over Han characters aren't a thing: logograph help always goes above.
                display="above" if option.applies_to == "logographs" else option.display,
                is_default=key == default_key,
            )
        )
        if len(options) == MAX_OPTIONS:
            break
    return options


def generate_help_options(native_lang: str, target_lang: str) -> list[ReadingHelpOption]:
    """Asks the model for the pair's options and stores them. Raises LLMError if the call fails."""
    native, target = language_name(native_lang), language_name(target_lang)
    generated = get_llm_client().judge(
        _prompt(native, target),
        f"Native language: {native}. Learning: {target}.",
        _GeneratedOptions,
        effort="medium",
    )
    options = _clean(generated)
    save_help_options(native_lang, target_lang, options)
    log.info("reading help for %s->%s: %s", native_lang, target_lang, [o.key for o in options] or "none useful")
    return options


def ensure_help_options(native_lang: str, target_lang: str) -> list[ReadingHelpOption] | None:
    """The pair's options, or None while they're being generated (started here if needed)."""
    options = list_help_options(native_lang, target_lang)
    if options is None:
        ensure_generated(
            f"reading_help:{native_lang}:{target_lang}",
            done=False,
            generate=lambda: _generate(native_lang, target_lang),
            retry_after=_RETRY_AFTER,
        )
        options = list_help_options(native_lang, target_lang)  # a synchronous run (tests) is already done
    if options:
        request_refinement(native_lang, target_lang, options)
    return options


def _generate(native_lang: str, target_lang: str) -> None:
    generate_help_options(native_lang, target_lang)


def chosen_help(user: User, options: list[ReadingHelpOption]) -> ReadingHelpOption | None:
    """The help to show this learner: their pick, or the pair's default until they pick (also if the
    option they picked no longer exists). None when it's off."""
    if user.reading_help == READING_HELP_OFF:
        return None
    by_key = {option.key: option for option in options}
    if user.reading_help in by_key:
        return by_key[user.reading_help]
    return next((option for option in options if option.is_default), None)
