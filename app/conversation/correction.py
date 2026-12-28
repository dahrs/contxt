"""The corrector: a third voice in a conversation, outside it. After a learner message it may add one
tiny note under it - the message as a native speaker would write it plus one short line on a single
point - or, when they get right something an earlier note showed them, a word of encouragement. The
persona doesn't hear it as part of the conversation; it's only told the corrected phrasing, so it can
reuse it and give the learner a chance to use it again."""

from __future__ import annotations

from pydantic import BaseModel

from app.conversation.mistakes import STRICTNESS_LEVELS, FoundMistake
from app.db.models import Correction, CorrectionKind, LearnerMistake, User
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
    mistakes: list[FoundMistake] = []
    right_ids: list[int] = []


class MessageCheck(BaseModel):
    """The note to show under the message, every mistake in it, and the learner's earlier mistakes it
    got right."""

    correction: Correction
    mistakes: list[FoundMistake] = []
    right_ids: list[int] = []


def _correction_prompt(user: User, level: str) -> str:
    native = language_name(user.native_lang)
    target = language_name(user.target_lang)
    return (
        f"You quietly coach a {native} speaker learning {target} (around CEFR {level}) while they text with a "
        f"fluent {target} speaker. You're not part of the conversation: you may add one tiny note under the "
        "learner's latest message, and only when it's worth it. Pick one kind:\n"
        f"What counts as a mistake for this learner: {STRICTNESS_LEVELS[user.strictness].rule}\n"
        "- none: the message has no mistake - the usual case. Only count what you're sure a native speaker would "
        "change; if it's acceptable, even if not how you'd put it, it's none (or better).\n"
        f"- fix: there's a mistake, or part of it is written in {native} or another language instead of {target}.\n"
        "- better: nothing's wrong, but a native speaker would clearly say it in an easier or more natural way.\n"
        "- praise: no mistake, and the message correctly uses something an earlier note showed them, or gets right "
        "one of the mistakes they've been making - they've just applied it.\n"
        "For fix and better, `corrected` is their message (or just the sentence concerned, if it's long) as a "
        f"native speaker would text it in {target}: keep their meaning, their words and their tone as far as "
        "possible, and make it entirely correct - and it must make exactly the change your explanation "
        "describes, never contradict it. If they may not be able to read the script yet at their level, "
        "add the reading in brackets after it.\n"
        f"`explanation` is in {native}, one short line (under 20 words), about one single point - the most useful "
        "one for them right now - never a list: the rule, how natives actually say it, or where the form comes "
        "from (grammar, word order, writing, word origin). If they made several mistakes, pick one: the others "
        "will come up again another time. For praise, `corrected` stays empty and `explanation` is a few warm "
        f"words in {native} naming what they got right.\n"
        "`mistakes`: every mistake in the message (not only the one your note is about, which comes first), empty "
        "if there's none. For each: `label`, a short English name for the general pattern, the same whenever it "
        "comes up again, not for this sentence alone (e.g. 'negation: ne ... pas, pas left out', 'passé composé "
        "with être: participle agreement'); `category`, one of grammar, conjugation, agreement, word order, "
        "vocabulary, spelling, accents, script, register, other; `wrong`, the part as they wrote it; `right`, that "
        f"part as a native would write it in {target}; `tracked_id`, the id of their earlier mistake (from the list "
        "you're given) if it's the same pattern, else null.\n"
        "`right_ids`: ids of their earlier mistakes that this message gets right - it uses the very form they "
        "used to get wrong, correctly. Not ones the message simply doesn't touch."
    )


def _user_prompt(
    previous_message: str | None, message: str, earlier_notes: list[Correction], tracked: list[LearnerMistake]
) -> str:
    notes = "\n".join(f"- {note.corrected} ({note.explanation})" for note in earlier_notes) or "(none)"
    mistakes = "\n".join(f"- id {m.id}: {m.label} (e.g. {m.wrong!r} -> {m.right!r})" for m in tracked) or "(none)"
    return (
        f"Mistakes this learner has been making:\n{mistakes}\n\n"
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
    tracked: list[LearnerMistake],
) -> MessageCheck:
    """The note for a learner message (kind 'none' if it needs none) and the mistakes it shows, checked
    against `tracked`, the learner's earlier mistakes. Never raises LLMError: a failed check is logged and
    the message simply gets no note."""
    try:
        verdict = llm.judge(
            _correction_prompt(user, level),
            _user_prompt(previous_message, message, earlier_notes, tracked),
            _Verdict,
            effort="medium",  # a wrong correction does more harm than none
        )
    except LLMError as exc:
        log.warning("correction check failed, the message gets no note: %s", exc)
        return MessageCheck(correction=Correction(kind="none"))
    tracked_ids = {mistake.id for mistake in tracked}
    found = [
        entry.model_copy(update={"tracked_id": entry.tracked_id if entry.tracked_id in tracked_ids else None})
        for entry in verdict.mistakes
        if entry.label.strip()
    ]
    right_ids = [mistake_id for mistake_id in verdict.right_ids if mistake_id in tracked_ids]
    return MessageCheck(
        correction=_note(verdict, message, strict=user.strictness == "strict"), mistakes=found, right_ids=right_ids
    )


def _same_text(a: str, b: str, *, strict: bool) -> bool:
    """Equal but for case and spacing - and punctuation, unless strict: a "correction" that changes
    nothing that counts."""

    def kept(text: str) -> str:
        return "".join(char for char in text.casefold() if char.isalnum() or (strict and not char.isspace()))

    return kept(a) == kept(b)


def _note(verdict: _Verdict, message: str, *, strict: bool) -> Correction:
    corrected = verdict.corrected.strip()
    explanation = " ".join(verdict.explanation.split())[:_MAX_EXPLANATION_LENGTH]
    if verdict.kind in ("fix", "better") and (not corrected or _same_text(corrected, message, strict=strict)):
        return Correction(kind="none")  # nothing to show
    if verdict.kind == "praise" and not explanation:
        return Correction(kind="none")
    if verdict.kind in ("none", "praise"):
        corrected = ""
    return Correction(kind=verdict.kind, corrected=corrected, explanation=explanation)
