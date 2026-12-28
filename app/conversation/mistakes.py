"""A learner's recurring mistakes, shared by every conversation and persona of a language pair.

The corrector (conversation/correction.py) reports every mistake in a learner message, at the pair's
strictness, and whether the message gets right one the learner has made before. Each kind of mistake
has a record with an FSRS card: wrong is a failed recall, right a good one.

- short: seen once. The persona's replies to the next few learner messages are built around it: use the
  right form, and ask something whose natural answer needs it - until the learner gets it right.
- long: seen again. When nothing fresher needs working on, a persona works on one that's due, at most
  once every few learner messages.
- learned: right often enough, spaced out, that FSRS expects it to stay right for weeks. Getting it wrong
  again puts it back to long.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel

from app.config import settings
from app.db.mistakes import (
    add_mistake_event,
    add_mistake_prompt,
    create_mistake,
    find_mistake_by_label,
    get_mistakes,
    get_prompted_mistake_id,
    get_recent_mistake_events,
    list_mistakes,
    update_mistake,
    user_messages_since_last_prompt,
)
from app.db.models import LearnerMistake, Strictness, User
from app.logging import get_logger
from app.srs.scheduler import new_card, review_card, stability_days

log = get_logger(__name__)

_MAX_LABEL_LENGTH = 80
_MAX_EXAMPLE_LENGTH = 120


class StrictnessLevel(BaseModel):
    label: str
    description: str  # for the learner, on the Settings page
    rule: str  # for the corrector: what counts as a mistake


STRICTNESS_LEVELS: dict[Strictness, StrictnessLevel] = {
    "relaxed": StrictnessLevel(
        label="Relaxed",
        description="Only real mistakes: wrong words, forms, agreement, word order, or a meaning that comes out "
        "wrong. Accents, capitals, punctuation and typos are let go.",
        rule="Count only real mistakes: a wrong word, form, agreement or word order, a meaning that comes out "
        "wrong, or a part written in another language. Ignore everything casual texting gets away with: missing "
        "capitals, accents or other marks, punctuation, and typos that don't change the word.",
    ),
    "standard": StrictnessLevel(
        label="Standard",
        description="Also spelling and accents when they change the word (a/à, ou/où, mes/mais), and typos that "
        "make a different word.",
        rule="Count real mistakes (a wrong word, form, agreement or word order, a meaning that comes out wrong, a "
        "part written in another language) and also spelling, accents or other marks, or a wrong character, that "
        "make it a different word or a wrong form - including sound-alike mix-ups. Ignore capitals, punctuation, "
        "and a missing mark or typo that still leaves the same word.",
    ),
    "strict": StrictnessLevel(
        label="Strict",
        description="Everything a careful native writer would fix: every accent, spelling, capital and "
        "punctuation mark.",
        rule="Count everything a careful native writer would fix: every wrong or missing accent or other mark, "
        "every misspelling or wrong character, capitals, and the language's punctuation conventions, as well as "
        "real mistakes in words, forms, agreement, word order and meaning.",
    ),
}


class FoundMistake(BaseModel):
    """One mistake the corrector found in a learner message."""

    tracked_id: int | None = None  # the learner's earlier mistake this one repeats, if any
    label: str = ""  # the general pattern, in English
    category: str = ""
    wrong: str = ""  # the part as they wrote it
    right: str = ""  # as a native would write it


class MistakeFocus(BaseModel):
    """The mistake a persona's next reply works on. `when`: 'now' - in the message being answered;
    'recent' - in one of the few before it, and not right since; 'habit' - a recurring one that's due."""

    mistake: LearnerMistake
    when: Literal["now", "recent", "habit"]


def _pair(user: User) -> tuple[str, str]:
    return user.native_lang, user.target_lang


def _active(conversation_id: int) -> list[tuple[int, int]]:
    """(mistake id, message id) for the mistakes the conversation's last few learner messages got wrong
    and haven't got right since, the most recent first."""
    latest: dict[int, tuple[int, str]] = {}
    for message_id, mistake_id, outcome in get_recent_mistake_events(
        conversation_id, settings.mistake_short_term_messages
    ):
        latest[mistake_id] = (message_id, outcome)
    wrong = [(message_id, mistake_id) for mistake_id, (message_id, outcome) in latest.items() if outcome == "wrong"]
    return [(mistake_id, message_id) for message_id, mistake_id in sorted(wrong, reverse=True)]


def tracked_mistakes(user: User, conversation_id: int) -> list[LearnerMistake]:
    """What the corrector checks a learner message against: what this conversation is working on, then
    the recurring ones, then other recent ones."""
    active = get_mistakes([mistake_id for mistake_id, _ in _active(conversation_id)])
    open_mistakes = list_mistakes(user.id, _pair(user))
    recurring = sorted((m for m in open_mistakes if m.stage == "long"), key=lambda m: m.due_at)
    others = [m for m in open_mistakes if m.stage == "short"]
    seen: set[int] = set()
    tracked: list[LearnerMistake] = []
    for mistake in active + recurring + others:
        if mistake.id not in seen:
            seen.add(mistake.id)
            tracked.append(mistake)
    return tracked[: settings.max_tracked_mistakes]


def _clip(text: str, limit: int) -> str:
    return " ".join(text.split())[:limit]


def record_check(
    user: User, message_id: int, found: list[FoundMistake], right_ids: list[int], tracked: list[LearnerMistake]
) -> list[LearnerMistake]:
    """Records what the corrector found in a learner message; returns the mistakes it made, in the
    corrector's order (the one its note is about first)."""
    by_id = {mistake.id: mistake for mistake in tracked}
    made: list[LearnerMistake] = []
    for entry in found:
        label = _clip(entry.label, _MAX_LABEL_LENGTH)
        if not label:
            continue
        wrong, right = _clip(entry.wrong, _MAX_EXAMPLE_LENGTH), _clip(entry.right, _MAX_EXAMPLE_LENGTH)
        existing = by_id.get(entry.tracked_id) if entry.tracked_id is not None else None
        existing = existing or find_mistake_by_label(user.id, _pair(user), label)
        if existing is None:
            card, due = new_card()
            card, due = review_card(card, "again")
            mistake = create_mistake(
                user.id,
                _pair(user),
                label=label,
                category=_clip(entry.category, 30),
                wrong=wrong,
                right=right,
                fsrs_card_json=card,
                due_at=due,
            )
            mistake = mistake.model_copy(update={"times_wrong": 1})
            update_mistake(mistake)
            add_mistake_event(message_id, mistake.id, "wrong")
            log.info("user %d: new mistake %d %r (%r -> %r)", user.id, mistake.id, label, wrong, right)
        else:
            if any(m.id == existing.id for m in made) or not add_mistake_event(message_id, existing.id, "wrong"):
                continue
            card, due = review_card(existing.fsrs_card_json, "again")
            mistake = existing.model_copy(
                update={
                    "wrong": wrong or existing.wrong,
                    "right": right or existing.right,
                    "stage": "long",
                    "times_wrong": existing.times_wrong + 1,
                    "fsrs_card_json": card,
                    "due_at": due,
                }
            )
            update_mistake(mistake)
            log.info("user %d: mistake %d %r again (%d times)", user.id, mistake.id, mistake.label, mistake.times_wrong)
        made.append(mistake)

    made_ids = {mistake.id for mistake in made}
    for mistake_id in dict.fromkeys(right_ids):
        practised = by_id.get(mistake_id)
        if practised is None or mistake_id in made_ids or not add_mistake_event(message_id, mistake_id, "right"):
            continue
        card, due = review_card(practised.fsrs_card_json, "good")
        learned = practised.stage == "long" and stability_days(card) >= settings.mistake_learned_stability_days
        updated = practised.model_copy(
            update={
                "times_right": practised.times_right + 1,
                "fsrs_card_json": card,
                "due_at": due,
                "stage": "learned" if learned else practised.stage,
            }
        )
        update_mistake(updated)
        log.info(
            "user %d: mistake %d %r right%s", user.id, mistake_id, practised.label, " - learned" if learned else ""
        )
    return made


def choose_focus(
    user: User,
    conversation_id: int,
    message_id: int,
    made_now: list[LearnerMistake],
    *,
    now: datetime | None = None,
) -> MistakeFocus | None:
    """The one mistake the reply to learner message `message_id` works on, if any: one it just made, else
    one from the few before it that's still not right, else - not every time - a recurring one that's due."""
    if made_now:
        return MistakeFocus(mistake=made_now[0], when="now")
    active = _active(conversation_id)
    already = get_prompted_mistake_id(message_id)  # a retried reply works on what the first try did
    if already is not None:
        mistakes = get_mistakes([already])
        if mistakes:
            seen_in = dict(active).get(already)
            when: Literal["now", "recent", "habit"] = (
                "habit" if seen_in is None else "now" if seen_in == message_id else "recent"
            )
            return MistakeFocus(mistake=mistakes[0], when=when)
    if active:
        mistake_id, seen_in = active[0]
        mistakes = get_mistakes([mistake_id])
        if mistakes:
            return MistakeFocus(mistake=mistakes[0], when="now" if seen_in == message_id else "recent")
    since = user_messages_since_last_prompt(conversation_id)
    if since is not None and since <= settings.mistake_long_term_every:
        return None
    moment = (now or datetime.now(UTC)).isoformat()
    due = sorted(
        (m for m in list_mistakes(user.id, _pair(user), ("long",)) if m.due_at <= moment), key=lambda m: m.due_at
    )
    return MistakeFocus(mistake=due[0], when="habit") if due else None


def record_focus(message_id: int, focus: MistakeFocus | None) -> None:
    """The reply to this learner message is being asked to work on the focus."""
    if focus is not None:
        add_mistake_prompt(message_id, focus.mistake.id)


def habitual_mistakes(user: User) -> list[LearnerMistake]:
    """The pair's recurring mistakes, for a persona's picture of the learner."""
    recurring = list_mistakes(user.id, _pair(user), ("long",))
    return recurring[: settings.max_habitual_mistakes_shown]
