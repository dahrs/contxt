from __future__ import annotations

from pydantic import BaseModel

from app.db.models import Persona, User
from app.languages import language_name
from app.llm.client import LLMClient, LLMError
from app.logging import get_logger

log = get_logger(__name__)


class _Review(BaseModel):
    problems: list[str] = []
    rewritten_reply: str | None = None


def _review_prompt(persona: Persona, user: User, level: str) -> str:
    native = language_name(user.native_lang)
    target = language_name(user.target_lang)
    return (
        f"You check one text message that {persona.name}, a fluent {target} speaker, is about to send to "
        f"{user.display_name}, a {native} speaker learning {target} at around CEFR {level}. The app is pure "
        "immersion, so the message must follow three rules:\n"
        f"1. Every word is {target}: nothing in {native} or any other language, no translations, no readings or "
        "romanization in brackets. Names, emoji and loanwords normally written that way in "
        f"{target} are fine.\n"
        "2. It reads like a real person's text, not a lesson: no explaining grammar, no teacher-style "
        "quizzing (asking them to translate, conjugate, repeat or fix something), no announcing what's being "
        "practiced. Ordinary questions about their life are fine, even ones that invite a particular word or form, "
        f"and so is the speaker using a form again that the learner got wrong, or saying in {target} what a word, "
        "a dish or an expression from their culture means, the way a native would to a visitor: leave those as they "
        "are.\n"
        f"3. A CEFR {level} learner can follow it: short sentences and common words, in a script they can read.\n"
        "If it follows all three, return an empty problems list and no rewrite. Otherwise list each problem "
        "briefly and give rewritten_reply: the same message in the same voice, changed only as much as needed to "
        "follow all three - drop explanations rather than translating them."
    )


def review_reply(llm: LLMClient, persona: Persona, user: User, level: str, draft: str) -> str:
    """Returns the draft, or a fixed version if it breaks immersion. The beginner-teacher is exempt
    (explaining in the native language is its job). Never raises LLMError: a failed review is logged
    and the draft goes out as written."""
    if persona.is_beginner_teacher:
        return draft
    try:
        review = llm.judge(_review_prompt(persona, user, level), f"Message:\n{draft}", _Review)
    except LLMError as exc:
        log.warning("reply review failed, sending the draft unreviewed: %s", exc)
        return draft
    if review.problems and review.rewritten_reply and review.rewritten_reply.strip():
        log.info("reply rewritten by review (persona %s): %s", persona.id, review.problems)
        return review.rewritten_reply.strip()
    return draft
