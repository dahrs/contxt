from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from functools import partial

from app.background import run_in_background
from app.config import settings
from app.conversation.prompt import (
    OPENING_KICKOFF,
    PromptContext,
    build_proactive_kickoff_message,
    build_system_prompt,
    build_turn_reminder,
)
from app.conversation.review import review_reply
from app.conversation.session_plan import assess_learner, plan_session, select_target_items
from app.conversation.signals import apply_outcomes, assess_turn, record_exposures
from app.db.conversations import (
    add_conversation_targets,
    claim_reply,
    count_user_messages,
    create_conversation,
    fail_reply,
    get_conversation,
    get_judged_item_ids,
    get_last_messages,
    get_messages,
    get_most_recent_conversation_with_persona,
    get_shown_item_ids,
    get_unanswered_user_messages,
    list_pending_reply_conversation_ids,
    record_opening_message,
    record_reply,
    release_reply_if_caught_up,
    set_conversation_topic,
)
from app.db.engagement import get_engagement_topics
from app.db.memory import get_introduced_item_ids
from app.db.milestones import get_milestone
from app.db.models import Conversation, Message, Milestone, Persona, SkillItem, User
from app.db.personas import get_persona
from app.db.skills import get_skill_items
from app.db.users import get_interests, get_user_for_pair
from app.llm import get_llm_client
from app.llm.client import LLMClient, LLMError
from app.logging import get_logger
from app.persona.memory import sync_after_conversation
from app.persona.selection import shared_interest
from app.readings.fill import request_readings

log = get_logger(__name__)

# A job keeps going while new user messages keep arriving; this only stops a runaway loop.
_MAX_ROUNDS = 20
_RETRY_DELAY_SECONDS = 10
# A conversation takes on more target items only once every current one has been shown or used, and
# the learner has written at least this many messages per target item - time for them to sink in.
_USER_MESSAGES_PER_TARGET = 3
# Reviews added mid-conversation, on top of settings.new_items_per_session new items.
_TOP_UP_MAX_DUE = 1
# Milestones named in a new conversation's prompt as what the learner is working toward.
_MAX_GOALS = 2


def elapsed_since(timestamp: str | None, now: datetime | None = None) -> timedelta | None:
    if timestamp is None:
        return None
    return (now or datetime.now(UTC)) - datetime.fromisoformat(timestamp)


def open_conversation(user: User, persona: Persona, *, is_proactive: bool = False) -> Conversation:
    """Creates the conversation with its brief; the opening message comes from the reply job."""
    brief = plan_session(user)
    return create_conversation(
        user.id,
        persona.id,
        brief.topic,
        brief.target_item_ids,
        engagement_topic_ids=brief.engagement_topic_ids,
        is_proactive=is_proactive,
        native_lang=user.native_lang,
    )


def schedule_reply(conversation_id: int) -> None:
    """Starts a background reply job unless one is already pending (it will see the new message)."""
    if claim_reply(conversation_id):
        run_in_background(f"reply-{conversation_id}", partial(run_reply_job, conversation_id))


def resume_pending_replies() -> int:
    """At startup: restart reply jobs that a previous process left pending."""
    conversation_ids = list_pending_reply_conversation_ids()
    for conversation_id in conversation_ids:
        run_in_background(f"reply-{conversation_id}", partial(run_reply_job, conversation_id))
    return len(conversation_ids)


def run_reply_job(conversation_id: int) -> None:
    """Delivers the opening message and/or answers every unanswered user message, until caught up.
    The caller must hold the conversation's claim (claim_reply). Runs outside any request, so it's a
    boundary: any failure is logged and recorded on the conversation for the UI to offer a retry."""
    try:
        for _ in range(_MAX_ROUNDS):
            conversation = get_conversation(conversation_id)
            if conversation is None or conversation.reply_status != "pending":
                return  # deleted, or another job already finished or failed it
            if conversation.claude_session_id is None:
                _deliver_opening(conversation)
            else:
                unanswered = get_unanswered_user_messages(conversation_id)
                if unanswered:
                    _deliver_reply(conversation, unanswered)
            if release_reply_if_caught_up(conversation_id):
                # Reading help follows in the background: the message itself shouldn't wait for it.
                request_readings(conversation, _participants(conversation)[0])
                return
        raise RuntimeError(f"reply job still not caught up after {_MAX_ROUNDS} rounds")
    except Exception as exc:
        log.exception("reply job for conversation %d failed", conversation_id)
        fail_reply(conversation_id, f"{type(exc).__name__}: {exc}"[:500])


def _participants(conversation: Conversation) -> tuple[User, Persona]:
    """The learner as a learner of the conversation's pair - not necessarily the one they're on now."""
    persona = get_persona(conversation.persona_id)
    if persona is None:
        raise LookupError(f"conversation {conversation.id} references a missing persona")
    user = get_user_for_pair(conversation.user_id, conversation.native_lang, persona.target_lang)
    if user is None:
        raise LookupError(
            f"user {conversation.user_id} of conversation {conversation.id} doesn't learn "
            f"{conversation.native_lang!r} -> {persona.target_lang!r}"
        )
    return user, persona


def _generate(llm: LLMClient, system_prompt: str, session_id: str | None, message: str) -> tuple[str, str]:
    """generate() with a couple of retries - a slow or flaky CLI call shouldn't cost the user their reply."""
    for attempt in range(1, settings.reply_attempts + 1):
        try:
            return llm.generate(system_prompt, session_id, message)
        except LLMError as exc:
            if attempt == settings.reply_attempts:
                raise
            log.warning("reply generation attempt %d/%d failed, retrying: %s", attempt, settings.reply_attempts, exc)
            time.sleep(_RETRY_DELAY_SECONDS)
    raise AssertionError("unreachable")


def _last_activity(conversation: Conversation) -> str:
    last = get_last_messages([conversation.id]).get(conversation.id)
    return last.created_at if last is not None else conversation.started_at


def _goals(items: list[SkillItem]) -> list[Milestone]:
    milestone_ids = list(dict.fromkeys(item.milestone_id for item in items))[:_MAX_GOALS]
    milestones = [get_milestone(milestone_id) for milestone_id in milestone_ids]
    return [milestone for milestone in milestones if milestone is not None]


def _deliver_opening(conversation: Conversation) -> None:
    user, persona = _participants(conversation)
    llm = get_llm_client()
    relationship_summary = sync_after_conversation(llm, user, persona)
    persona = get_persona(persona.id) or persona  # the sync may have just updated their character sheet

    items = get_skill_items(conversation.target_item_ids)
    introduced_ids = get_introduced_item_ids(user.id)
    new_items = [item for item in items if item.id not in introduced_ids]
    review_items = [item for item in items if item.id in introduced_ids]
    previous = get_most_recent_conversation_with_persona(user.id, persona.id, exclude_conversation_id=conversation.id)
    context = PromptContext(
        user=user,
        persona=persona,
        learner=assess_learner(user),
        topic=conversation.topic,
        new_items=new_items,
        review_items=review_items,
        goals=_goals(new_items or review_items),
        engagement_topics=get_engagement_topics(conversation.engagement_topic_ids),
        shared_interest=shared_interest(persona, get_interests(user.id)),
        relationship_summary=relationship_summary,
        time_since_last_contact=elapsed_since(_last_activity(previous)) if previous is not None else None,
    )

    kickoff = build_proactive_kickoff_message() if conversation.is_proactive else OPENING_KICKOFF
    draft, session_id = _generate(llm, build_system_prompt(context), None, kickoff)
    text = review_reply(llm, persona, user, context.learner.level, draft)
    if record_opening_message(conversation.id, session_id, text) is None:
        log.info("conversation %d already had an opening message; dropped a duplicate", conversation.id)


def _top_up_targets(conversation_id: int, user: User, targets: list[SkillItem], covered: set[int]) -> list[SkillItem]:
    """Keeps a long conversation (or the teacher's standing thread) teaching: once every target item has
    been shown or used and the learner has had time with them, adds the next ones from their curriculum."""
    if any(item.id not in covered for item in targets):
        return targets
    if count_user_messages(conversation_id) < _USER_MESSAGES_PER_TARGET * len(targets):
        return targets
    added_ids = select_target_items(
        user,
        exclude_ids={item.id for item in targets},
        max_due=_TOP_UP_MAX_DUE,
        max_new=settings.new_items_per_session,
    )
    if not added_ids:
        return targets
    add_conversation_targets(conversation_id, added_ids)
    log.info("conversation %d: added target items %s", conversation_id, added_ids)
    return targets + get_skill_items(added_ids)


def _deliver_reply(conversation: Conversation, unanswered: list[Message]) -> None:
    if conversation.claude_session_id is None:
        raise ValueError(f"conversation {conversation.id} has no session to reply in")
    user, persona = _participants(conversation)
    llm = get_llm_client()
    level = assess_learner(user).level

    earlier = [m for m in get_messages(conversation.id) if m.id < unanswered[0].id]
    previous = next((m for m in reversed(earlier) if m.role == "assistant"), None)
    gap = (
        elapsed_since(earlier[-1].created_at, now=datetime.fromisoformat(unanswered[0].created_at)) if earlier else None
    )
    text = "\n".join(m.text for m in unanswered)

    # What the exchange showed is recorded before replying, so a retry after a failed reply doesn't re-judge it.
    targets = get_skill_items(conversation.target_item_ids)
    shown = get_shown_item_ids(conversation.id)
    judged = get_judged_item_ids(conversation.id)
    assessment = assess_turn(
        llm,
        user,
        level,
        topic=conversation.topic,
        unshown=[item for item in targets if item.id not in shown | judged] if previous is not None else [],
        unjudged=[item for item in targets if item.id not in judged],
        previous_message=previous.text if previous is not None else None,
        message=text,
    )
    if assessment.shown_item_ids or assessment.outcomes:
        log.info(
            "conversation %d: persona showed %s; learner outcomes %s",
            conversation.id,
            assessment.shown_item_ids,
            [(o.item_id, o.outcome) for o in assessment.outcomes],
        )
    if previous is not None and assessment.shown_item_ids:
        record_exposures(user.id, previous.id, [item for item in targets if item.id in assessment.shown_item_ids])
    apply_outcomes(user.id, unanswered[-1].id, assessment.outcomes)
    topic = assessment.new_topic or conversation.topic
    if assessment.new_topic is not None:
        set_conversation_topic(conversation.id, assessment.new_topic)
        log.info("conversation %d: subject moved from %r to %r", conversation.id, conversation.topic, topic)
    shown |= set(assessment.shown_item_ids)
    judged |= {outcome.item_id for outcome in assessment.outcomes}

    targets = _top_up_targets(conversation.id, user, targets, shown | judged)
    reminder = build_turn_reminder(
        persona,
        user,
        level,
        topic=topic,
        topic_changed=assessment.new_topic is not None,
        to_show=[item for item in targets if item.id not in shown | judged],
        to_practice=[item for item in targets if item.id in shown and item.id not in judged],
        time_since_last_message=gap,
    )
    draft, _ = _generate(llm, "", conversation.claude_session_id, f"{reminder}\n\n{text}")
    reply = review_reply(llm, persona, user, level, draft)
    if record_reply(conversation.id, reply, answered_through_message_id=unanswered[-1].id) is None:
        log.info("conversation %d: messages through %d were already answered", conversation.id, unanswered[-1].id)
