from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from functools import partial

from app.background import run_in_background, start_concurrently
from app.config import settings
from app.conversation.correction import MAX_EARLIER_NOTES, check_message
from app.conversation.mistakes import MistakeFocus, choose_focus, record_check, record_focus, tracked_mistakes
from app.conversation.prompt import (
    OPENING_KICKOFF,
    PromptContext,
    build_proactive_kickoff_message,
    build_resume_kickoff_message,
    build_system_prompt,
    build_turn_reminder,
    photo_offer,
)
from app.conversation.review import review_reply
from app.conversation.session_plan import assess_learner, plan_session, select_target_items
from app.conversation.signals import TurnAssessment, apply_outcomes, assess_turn, record_exposures
from app.curriculum.levels import conversation_scope, fixed_scope, pair_scope
from app.db.conversations import (
    add_conversation_targets,
    claim_reply,
    count_user_messages,
    create_conversation,
    fail_reply,
    get_conversation,
    get_judged_item_ids,
    get_last_messages,
    get_message_correction,
    get_messages,
    get_most_recent_conversation_with_persona,
    get_shown_item_ids,
    get_unanswered_user_messages,
    list_pending_reply_conversation_ids,
    record_opening_message,
    record_reply,
    release_reply_if_caught_up,
    restart_conversation,
    set_conversation_level,
    set_conversation_topic,
    set_message_correction,
)
from app.db.engagement import get_engagement_topics
from app.db.memory import get_introduced_item_ids
from app.db.milestones import get_milestone
from app.db.models import (
    Conversation,
    Correction,
    LearnerMistake,
    Message,
    Milestone,
    Persona,
    Proficiency,
    SkillItem,
    User,
)
from app.db.personas import get_persona
from app.db.skills import get_skill_items
from app.db.users import get_interests, get_user_for_pair
from app.images.photos import attach_photo, photo_welcome, request_photos, split_photo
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


# Messages of a thread picked back up that the persona's new session starts from.
_RESUME_CONTEXT_MESSAGES = 12


def open_conversation(user: User, persona: Persona, *, is_proactive: bool = False) -> Conversation:
    """The learner's thread with this persona in the pair they're on, given a new brief: created on first
    contact, picked back up otherwise. The opening message comes from the reply job. A thread with a reply
    already on its way is returned as it is."""
    existing = get_most_recent_conversation_with_persona(user.id, persona.id, native_lang=user.native_lang)
    if existing is not None:
        brief = plan_session(user, conversation_scope(user, existing))
        restarted = restart_conversation(
            existing.id,
            brief.topic,
            brief.target_item_ids,
            brief.engagement_topic_ids,
            is_proactive=is_proactive,
        )
        if not restarted:
            log.info("conversation %d already has a reply on its way; not picking it back up", existing.id)
        return get_conversation(existing.id) or existing
    brief = plan_session(user, pair_scope(user.proficiency))
    return create_conversation(
        user.id,
        persona.id,
        brief.topic,
        brief.target_item_ids,
        engagement_topic_ids=brief.engagement_topic_ids,
        is_proactive=is_proactive,
        native_lang=user.native_lang,
    )


def change_conversation_level(conversation: Conversation, proficiency: Proficiency | None) -> None:
    """Sets a level for this conversation alone (None: back to the learner's own) and re-picks what it
    practises to suit it - from the same record of what they've seen and have due, shared by every
    conversation in the pair. Takes effect from the persona's next message."""
    user, _ = _participants(conversation)
    scope = fixed_scope(proficiency) if proficiency is not None else pair_scope(user.proficiency)
    targets = select_target_items(
        user,
        exclude_ids=set(),
        max_due=settings.max_due_items_per_session,
        max_new=settings.new_items_per_session,
        scope=scope,
    )
    set_conversation_level(conversation.id, proficiency, targets)
    log.info("conversation %d: level set to %s; targets %s", conversation.id, proficiency or "the learner's", targets)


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
                # Reading help and photos follow in the background: the message itself shouldn't wait for them.
                request_readings(conversation, _participants(conversation)[0])
                request_photos(conversation)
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
    earlier = get_messages(conversation.id)
    last_contact: str | None
    if earlier:
        last_contact = earlier[-1].created_at
    else:  # first contact in this pair: maybe they've talked in another of the learner's pairs
        previous = get_most_recent_conversation_with_persona(
            user.id, persona.id, exclude_conversation_id=conversation.id
        )
        last_contact = _last_activity(previous) if previous is not None else None
    context = PromptContext(
        user=user,
        persona=persona,
        learner=assess_learner(user, conversation_scope(user, conversation)),
        topic=conversation.topic,
        new_items=new_items,
        review_items=review_items,
        goals=_goals(new_items or review_items),
        engagement_topics=get_engagement_topics(conversation.engagement_topic_ids),
        shared_interest=shared_interest(persona, get_interests(user.id)),
        relationship_summary=relationship_summary,
        time_since_last_contact=elapsed_since(last_contact),
    )

    if earlier:
        kickoff = build_resume_kickoff_message(
            persona,
            user,
            earlier[-_RESUME_CONTEXT_MESSAGES:],
            is_proactive=conversation.is_proactive,
            gap=context.time_since_last_contact,
        )
    elif conversation.is_proactive:
        kickoff = build_proactive_kickoff_message()
    else:
        kickoff = OPENING_KICKOFF
    offer = photo_welcome(conversation)
    if offer:
        kickoff = f"{kickoff}\n({photo_offer()})"
    draft, session_id = _generate(llm, build_system_prompt(context), None, kickoff)
    text, photo = _take_photo(conversation, draft, offered=offer)
    text = review_reply(llm, persona, user, context.learner.level, text) if text else text
    message = record_opening_message(conversation.id, session_id, text)
    if message is None:
        log.info("conversation %d already had an opening message; dropped a duplicate", conversation.id)
    elif photo is not None:
        attach_photo(message.id, photo)


def _take_photo(conversation: Conversation, draft: str, *, offered: bool) -> tuple[str, str | None]:
    """The message without its photo marker, and the photo to send with it: only if one was offered -
    or if the message is nothing but a photo, which would otherwise be lost."""
    text, photo = split_photo(draft)
    if photo is not None and not offered and text:
        log.info("conversation %d: dropped a photo that wasn't offered: %s", conversation.id, photo)
        return text, None
    return text, photo


def _top_up_targets(
    conversation: Conversation, user: User, targets: list[SkillItem], covered: set[int]
) -> list[SkillItem]:
    """Keeps a long conversation (or the teacher's standing thread) teaching: once every target item has
    been shown or used and the learner has had time with them, adds the next ones from their curriculum."""
    if any(item.id not in covered for item in targets):
        return targets
    if count_user_messages(conversation.id) < _USER_MESSAGES_PER_TARGET * len(targets):
        return targets
    added_ids = select_target_items(
        user,
        exclude_ids={item.id for item in targets},
        max_due=_TOP_UP_MAX_DUE,
        max_new=settings.new_items_per_session,
        scope=conversation_scope(user, conversation),
    )
    if not added_ids:
        return targets
    add_conversation_targets(conversation.id, added_ids)
    log.info("conversation %d: added target items %s", conversation.id, added_ids)
    return targets + get_skill_items(added_ids)


def _deliver_reply(conversation: Conversation, unanswered: list[Message]) -> None:
    if conversation.claude_session_id is None:
        raise ValueError(f"conversation {conversation.id} has no session to reply in")
    user, persona = _participants(conversation)
    llm = get_llm_client()
    level = assess_learner(user, conversation_scope(user, conversation)).level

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
    # The corrector and the turn assessment are independent model calls: run them side by side.
    wait_for_correction = start_concurrently(
        f"correction-{conversation.id}",
        partial(_correction_for, llm, user, persona, level, conversation, earlier, previous, unanswered[-1].id, text),
    )
    assessment = _assess(llm, user, level, conversation, targets, shown, judged, previous, text)
    correction, focus = wait_for_correction()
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

    targets = _top_up_targets(conversation, user, targets, shown | judged)
    offer = photo_welcome(conversation, requested=assessment.asks_for_photo)
    if assessment.asks_for_photo:
        log.info("conversation %d: the learner asked for a photo%s", conversation.id, "" if offer else " (cap reached)")
    reminder = build_turn_reminder(
        persona,
        user,
        level,
        topic=topic,
        topic_changed=assessment.new_topic is not None,
        to_show=[item for item in targets if item.id not in shown | judged],
        to_practice=[item for item in targets if item.id in shown and item.id not in judged],
        time_since_last_message=gap,
        correction=correction,
        mistake_focus=focus,
        offer_photo=offer,
        photo_requested=assessment.asks_for_photo,
    )
    draft, _ = _generate(llm, "", conversation.claude_session_id, f"{reminder}\n\n{text}")
    reply, photo = _take_photo(conversation, draft, offered=offer)
    reply = review_reply(llm, persona, user, level, reply) if reply else reply
    message = record_reply(conversation.id, reply, answered_through_message_id=unanswered[-1].id)
    if message is None:
        log.info("conversation %d: messages through %d were already answered", conversation.id, unanswered[-1].id)
    elif photo is not None:
        attach_photo(message.id, photo)


def _assess(
    llm: LLMClient,
    user: User,
    level: str,
    conversation: Conversation,
    targets: list[SkillItem],
    shown: set[int],
    judged: set[int],
    previous: Message | None,
    text: str,
) -> TurnAssessment:
    return assess_turn(
        llm,
        user,
        level,
        topic=conversation.topic,
        unshown=[item for item in targets if item.id not in shown | judged] if previous is not None else [],
        unjudged=[item for item in targets if item.id not in judged],
        previous_message=previous.text if previous is not None else None,
        message=text,
    )


def _correction_for(
    llm: LLMClient,
    user: User,
    persona: Persona,
    level: str,
    conversation: Conversation,
    earlier: list[Message],
    previous: Message | None,
    message_id: int,
    text: str,
) -> tuple[Correction | None, MistakeFocus | None]:
    """The corrector's note on the learner's latest message(s), recorded on the last one so it shows
    while the persona is still replying, and the mistake the reply should work on. The mistakes it
    finds are recorded too. In the teacher's thread the message is checked but gets no note: correcting
    is the teacher's job, so the teacher is told the mistake instead."""
    correction = get_message_correction(message_id)
    made: list[LearnerMistake] = []
    if correction is None:  # not a retry: check the message
        tracked = tracked_mistakes(user, conversation.id)
        notes = [m.correction for m in earlier if m.correction is not None and m.correction.kind in ("fix", "better")]
        check = check_message(
            llm,
            user,
            level,
            previous_message=previous.text if previous is not None else None,
            message=text,
            earlier_notes=notes[-MAX_EARLIER_NOTES:],
            tracked=tracked,
        )
        correction = Correction(kind="none") if persona.is_beginner_teacher else check.correction
        set_message_correction(message_id, correction)
        if correction.kind != "none":
            log.info("conversation note (%s) on message %d", correction.kind, message_id)
        made = record_check(user, message_id, check.mistakes, check.right_ids, tracked)
    focus = choose_focus(user, conversation.id, message_id, made)
    record_focus(message_id, focus)
    if focus is not None:
        log.info("conversation %d: reply works on mistake %d (%s)", conversation.id, focus.mistake.id, focus.when)
    return (None if persona.is_beginner_teacher else correction), focus
