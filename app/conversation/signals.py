from __future__ import annotations

import re
import unicodedata

from pydantic import BaseModel

from app.db.conversations import add_item_event, add_item_exposures
from app.db.memory import get_state, upsert_state
from app.db.models import ItemOutcome, SkillItem, User
from app.languages import language_name
from app.llm.client import LLMClient, LLMError
from app.logging import get_logger
from app.srs.scheduler import MemoryRating, introduce, review

log = get_logger(__name__)

# Both a wrong attempt and sidestepping an obvious need for the item are failed recalls in FSRS terms.
_RATING_BY_OUTCOME: dict[ItemOutcome, MemoryRating] = {
    "correct": "good",
    "hesitant": "hard",
    "incorrect": "again",
    "avoided": "again",
}


class ItemOutcomeEntry(BaseModel):
    item_id: int
    outcome: ItemOutcome


class TurnAssessment(BaseModel):
    """What one exchange showed: which target items the persona's message used (shown_item_ids), how
    the learner's reply used the items they were expected to (outcomes), and the conversation's new
    subject if it changed (new_topic), and whether the learner asked the persona for a photo."""

    shown_item_ids: list[int] = []
    outcomes: list[ItemOutcomeEntry] = []
    new_topic: str | None = None
    asks_for_photo: bool = False


class SpeakerCheck(BaseModel):
    item_id: int
    used: bool


class TurnJudgement(BaseModel):
    """The judge's structured answer. One explicit verdict per speaker item: asking for a yes/no on each
    misses far fewer than asking for "the ones that apply"."""

    speaker_checks: list[SpeakerCheck] = []
    outcomes: list[ItemOutcomeEntry] = []
    topic: str = ""
    asks_for_photo: bool = False


_MAX_TOPIC_LENGTH = 40

# Scripts written without spaces between words - and that personas space out freely for beginners.
_UNSPACED_SCRIPT = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")


def _normalize(text: str) -> str:
    """Casefolded, with punctuation and symbols turned into spaces and runs of whitespace collapsed."""
    kept = (" " if unicodedata.category(char)[0] in "PSZC" else char for char in unicodedata.normalize("NFKC", text))
    return " ".join("".join(kept).casefold().split())


def appears_in(target_form: str, message: str) -> bool:
    """Whether the persona's message contains the item verbatim (ignoring punctuation and spacing) -
    certain enough to skip asking the judge. Space-delimited scripts must match whole words, so a short
    item can't match inside a longer word."""
    form, text = _normalize(target_form), _normalize(message)
    if not form:
        return False
    if _UNSPACED_SCRIPT.search(form):
        return form.replace(" ", "") in text.replace(" ", "")
    return re.search(rf"(?<!\w){re.escape(form)}(?!\w)", text) is not None


def _assessment_prompt(user: User, level: str) -> str:
    native = language_name(user.native_lang)
    target = language_name(user.target_lang)
    return (
        f"You assess one exchange in a casual text conversation between a fluent {target} speaker and a learner of "
        f"{target} (a {native} speaker, around CEFR {level}). You get two lists of target expressions, each with a "
        "private note on what it means.\n"
        "speaker_checks: one entry for every expression in the first list - used is true if the speaker's message "
        "contains it (any spacing, punctuation or politeness/conjugation variant counts) or, for a pattern, a "
        "sentence built on that pattern; false if it's absent or only loosely related.\n"
        "outcomes: for expressions from the second list, what the learner's message shows:\n"
        "- correct: they used it correctly\n"
        "- hesitant: they used it, but with a small slip or only after visible struggle (self-correction, asking "
        "how to say it)\n"
        "- incorrect: they tried to use it and got it wrong\n"
        "- avoided: the message clearly called for it and they worked around it instead (wrote that part in "
        "another language, or used a much clumsier substitute)\n"
        "Leave out every expression the learner's message shows nothing about - usually most of them, so an empty "
        "outcomes list is normal. Only use the ids given.\n"
        "topic: what the conversation is about now, as a short lowercase English label of one to three words "
        "(e.g. 'music', 'japanese history'). Return the current subject you're given, unchanged, unless this "
        "exchange clearly moved to a different subject - the learner asking to talk about something else, or both "
        "of them now talking about something else. A detail within the same subject doesn't count.\n"
        "asks_for_photo: true only if the learner's message asks the speaker to send or show them a photo, picture "
        "or selfie (of anything, in any language); false otherwise."
    )


def _item_lines(items: list[SkillItem]) -> str:
    return "\n".join(f"- id {item.id}: {item.target_form}  ({item.notes})" for item in items) or "(none)"


def assess_turn(
    llm: LLMClient,
    user: User,
    level: str,
    *,
    topic: str,
    unshown: list[SkillItem],
    unjudged: list[SkillItem],
    previous_message: str | None,
    message: str,
) -> TurnAssessment:
    """`unshown`: items to look for in the persona's previous message; `unjudged`: items to look for in
    the learner's message; `topic`: the conversation's current subject. Items the persona's message
    contains verbatim count as shown without asking. Never raises LLMError: a failed judgement is
    logged, and only the verbatim matches are kept."""
    literal_ids = {item.id for item in unshown if previous_message and appears_in(item.target_form, previous_message)}
    to_check = [item for item in unshown if item.id not in literal_ids]
    user_prompt = (
        f"Current subject: {topic}\n\n"
        f"First list - check each against the speaker's message:\n{_item_lines(to_check)}\n\n"
        f"Second list - look for these in the learner's message:\n{_item_lines(unjudged)}\n\n"
        f"The speaker's message:\n{previous_message or '(none)'}\n\n"
        f"The learner's message, replying to it:\n{message}"
    )
    try:
        judgement = llm.judge(_assessment_prompt(user, level), user_prompt, TurnJudgement)
    except LLMError as exc:
        log.warning("turn assessment failed, recording only verbatim exposures for this message: %s", exc)
        return TurnAssessment(shown_item_ids=sorted(literal_ids))

    check_ids = {item.id for item in to_check}
    unjudged_ids = {item.id for item in unjudged}
    shown = literal_ids | {
        check.item_id for check in judgement.speaker_checks if check.used and check.item_id in check_ids
    }
    outcomes: dict[int, ItemOutcomeEntry] = {}
    for entry in judgement.outcomes:
        if entry.item_id in unjudged_ids:
            outcomes.setdefault(entry.item_id, entry)
    new_topic = " ".join(judgement.topic.split()).lower()[:_MAX_TOPIC_LENGTH]
    return TurnAssessment(
        shown_item_ids=sorted(shown),
        outcomes=list(outcomes.values()),
        new_topic=new_topic if new_topic and new_topic != topic.lower() else None,
        asks_for_photo=judgement.asks_for_photo,
    )


def record_exposures(user_id: int, persona_message_id: int, items: list[SkillItem]) -> None:
    """The persona's message used these items: the learner has now seen them, which is what moves
    their frontier forward - whether or not they've produced the items yet."""
    add_item_exposures(persona_message_id, [item.id for item in items])
    for item in items:
        if get_state(user_id, item.id) is None:
            upsert_state(introduce(user_id, item.id))


def apply_outcomes(user_id: int, message_id: int, outcomes: list[ItemOutcomeEntry]) -> None:
    for entry in outcomes:
        add_item_event(message_id, entry.item_id, entry.outcome)
        state = get_state(user_id, entry.item_id) or introduce(user_id, entry.item_id)
        upsert_state(review(state, _RATING_BY_OUTCOME[entry.outcome]))
