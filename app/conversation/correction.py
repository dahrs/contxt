"""The corrector: a third voice in a conversation, outside it. After a learner message it may add one
tiny note under it - the message as a native speaker would write it plus one short line on a single
point - or, when they get right something an earlier note showed them, a word of encouragement. The
persona doesn't hear it as part of the conversation; it's only told the corrected phrasing, so it can
reuse it and give the learner a chance to use it again."""

from __future__ import annotations

from pydantic import BaseModel

from app.db.models import Correction, CorrectionKind, User
from app.languages import language_name
from app.llm.client import LLMClient, LLMError
from app.logging import get_logger

log = get_logger(__name__)

# Earlier notes the corrector sees, so it can notice the learner reusing one correctly.
MAX_EARLIER_NOTES = 5
_MAX_EXPLANATION_LENGTH = 220


class _Verdict(BaseModel):
    kind: CorrectionKind = "none"
    corrected: str = ""
    explanation: str = ""


def _correction_prompt(user: User, level: str) -> str:
    native = language_name(user.native_lang)
    target = language_name(user.target_lang)
    return (
        f"You quietly coach a {native} speaker learning {target} (around CEFR {level}) while they text with a "
        f"fluent {target} speaker. You're not part of the conversation: you may add one tiny note under the "
        "learner's latest message, and only when it's worth it. Pick one kind:\n"
        "- none: the message is fine for a text message - the usual case. Ignore casual-texting things (missing "
        "capitals, accents or punctuation, a typo that doesn't change the meaning).\n"
        "- fix: there's a real mistake (wrong word, form, agreement, word order, a meaning that comes out "
        f"wrong), or part of it is written in {native} or another language instead of {target}.\n"
        "- better: nothing's wrong, but a native speaker would clearly say it in an easier or more natural way.\n"
        "- praise: the message correctly uses something an earlier note showed them - they've just applied it.\n"
        "For fix and better, `corrected` is their message (or just the sentence concerned, if it's long) as a "
        f"native speaker would text it in {target}: keep their meaning, their words and their tone as far as "
        "possible, and make it entirely correct. If they may not be able to read the script yet at their level, "
        "add the reading in brackets after it.\n"
        f"`explanation` is in {native}, one short line (under 20 words), about one single point - the most useful "
        "one for them right now - never a list: the rule, how natives actually say it, or where the form comes "
        "from (grammar, word order, writing, word origin). If they made several mistakes, pick one: the others "
        "will come up again another time. For praise, `corrected` stays empty and `explanation` is a few warm "
        f"words in {native} naming what they got right."
    )


def _user_prompt(previous_message: str | None, message: str, earlier_notes: list[Correction]) -> str:
    notes = "\n".join(f"- {note.corrected} ({note.explanation})" for note in earlier_notes) or "(none)"
    return (
        f"Earlier notes shown to the learner in this conversation:\n{notes}\n\n"
        f"The fluent speaker's message they're replying to:\n{previous_message or '(none - they wrote first)'}\n\n"
        f"The learner's message:\n{message}"
    )


def check_message(
    llm: LLMClient,
    user: User,
    level: str,
    *,
    previous_message: str | None,
    message: str,
    earlier_notes: list[Correction],
) -> Correction:
    """The note for a learner message (kind 'none' if it needs none). Never raises LLMError: a failed
    check is logged and the message simply gets no note."""
    try:
        verdict = llm.judge(
            _correction_prompt(user, level),
            _user_prompt(previous_message, message, earlier_notes),
            _Verdict,
            effort="medium",  # a wrong correction does more harm than none
        )
    except LLMError as exc:
        log.warning("correction check failed, the message gets no note: %s", exc)
        return Correction(kind="none")
    corrected = verdict.corrected.strip()
    explanation = " ".join(verdict.explanation.split())[:_MAX_EXPLANATION_LENGTH]
    if verdict.kind in ("fix", "better") and (not corrected or corrected == message.strip()):
        return Correction(kind="none")  # nothing to show
    if verdict.kind == "praise" and not explanation:
        return Correction(kind="none")
    if verdict.kind in ("none", "praise"):
        corrected = ""
    return Correction(kind=verdict.kind, corrected=corrected, explanation=explanation)
