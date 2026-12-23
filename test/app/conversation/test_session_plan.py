from __future__ import annotations

from app.config import settings
from app.conversation.session_plan import assess_learner, plan_session, prepare_curriculum
from app.curriculum.generation import _GeneratedItem, _GeneratedItems
from app.curriculum.levels import fixed_scope
from app.db.conversations import create_conversation
from app.db.engagement import add_engagement_topic, get_unsurfaced_engagement_topics
from app.db.generation_jobs import get_job, start_job
from app.db.memory import get_state, upsert_state
from app.db.models import SkillItem
from app.db.skills import has_milestone_items
from app.db.users import set_interests
from app.srs.scheduler import introduce
from test.conftest import FakeLLMClient
from test.factories import make_item, make_milestone, make_persona, make_user


def introduce_items(user_id: int, items: list[SkillItem]) -> None:
    for item in items:
        upsert_state(introduce(user_id, item.id))


def test__assess_learner_defaults_to_a1_without_any_curriculum() -> None:
    learner = assess_learner(make_user())

    assert learner.level == "A1"
    assert learner.curriculum_complete is False


def test__assess_learner_level_is_the_earliest_milestone_still_in_progress() -> None:
    user = make_user()
    basics = make_milestone("Basics", cefr_level="A1")
    opinions = make_milestone("Opinions", cefr_level="B1", prerequisite_ids=[basics.id])
    introduce_items(user.id, [make_item(basics, "a"), make_item(basics, "b")])
    make_item(opinions, "c")

    learner = assess_learner(user)

    assert learner.level == "B1"


def test__assess_learner_counts_a_milestone_without_content_as_in_progress() -> None:
    user = make_user()
    make_milestone("Basics", cefr_level="A2")

    learner = assess_learner(user)

    assert learner.level == "A2"
    assert learner.curriculum_complete is False


def test__assess_learner_reports_completion_once_everything_is_introduced() -> None:
    user = make_user()
    milestone = make_milestone(cefr_level="B2")
    introduce_items(user.id, [make_item(milestone)])

    learner = assess_learner(user)

    assert learner.curriculum_complete is True
    assert learner.level == "B2"


def test__assess_learner_lists_chronic_items() -> None:
    user = make_user()
    item = make_item(make_milestone())
    introduce_items(user.id, [item])
    state = get_state(user.id, item.id)
    assert state is not None
    upsert_state(state.model_copy(update={"lapses": 3}))

    assert assess_learner(user).chronic_issue_items == [item]


def test__plan_session_targets_new_frontier_items_up_to_the_cap() -> None:
    user = make_user()
    milestone = make_milestone()
    items = [make_item(milestone, f"w{i}") for i in range(4)]

    brief = plan_session(user)

    assert brief.target_item_ids == [item.id for item in items[: settings.new_items_per_session]]


def test__plan_session_moves_on_once_items_are_introduced() -> None:
    user = make_user()
    milestone = make_milestone()
    first, second, third = make_item(milestone, "a"), make_item(milestone, "b"), make_item(milestone, "c")
    introduce_items(user.id, [first, second])

    brief = plan_session(user)

    # introduced items are due right away (reviewed first), then the next new one
    assert brief.target_item_ids == [first.id, second.id, third.id]


def test__plan_session_puts_reviews_targeted_by_recent_conversations_last() -> None:
    user = make_user()
    milestone = make_milestone()
    stale, fresh = make_item(milestone, "a"), make_item(milestone, "b")
    introduce_items(user.id, [stale, fresh])
    create_conversation(user.id, make_persona().id, "travel", [stale.id])  # they just had `stale` and didn't use it

    assert plan_session(user).target_item_ids == [fresh.id, stale.id]


def test__plan_session_caps_reviews() -> None:
    user = make_user()
    milestone = make_milestone()
    items = [make_item(milestone, f"w{i}") for i in range(settings.max_due_items_per_session + 2)]
    introduce_items(user.id, items)

    assert len(plan_session(user).target_item_ids) == settings.max_due_items_per_session


def test__plan_session_picks_a_topic_from_the_users_interests() -> None:
    user = make_user()
    set_interests(user.id, {"jazz": 1.0})

    assert plan_session(user).topic == "jazz"


def test__plan_session_hands_out_engagement_topics_once() -> None:
    user = make_user()
    add_engagement_topic(user.id, "marathon", "positive", "ask about the race")

    first = plan_session(user)
    second = plan_session(user)

    assert len(first.engagement_topic_ids) == 1
    assert second.engagement_topic_ids == []
    assert get_unsurfaced_engagement_topics(user.id, 5) == []


def test__prepare_curriculum_generates_the_first_milestone_lacking_content(use_fake_llm: FakeLLMClient) -> None:
    user = make_user()
    basics = make_milestone("Basics")
    later = make_milestone("Later", prerequisite_ids=[basics.id])
    use_fake_llm.judge_responses[_GeneratedItems] = _GeneratedItems(
        items=[_GeneratedItem(key="hi", type="vocab", target_form="salut", notes="hi")]
    )

    prepare_curriculum(user)

    assert has_milestone_items("eng", "fra", basics.id)
    assert not has_milestone_items("eng", "fra", later.id)  # still locked - generated only when reached


def test__prepare_curriculum_does_nothing_while_that_generation_is_already_running() -> None:
    user = make_user()
    basics = make_milestone("Basics")
    start_job(f"skill_items:eng:fra:{basics.id}")

    prepare_curriculum(user)  # would hit the forbidden real LLM if it started a second job

    assert get_job(f"skill_items:eng:fra:{basics.id}").status == "running"  # type: ignore[union-attr]


def test__plan_session_still_works_when_content_generation_fails(use_fake_llm: FakeLLMClient) -> None:
    from app.llm.client import LLMError

    user = make_user()
    basics = make_milestone("Basics")
    use_fake_llm.judge_responses[_GeneratedItems] = LLMError("down")

    brief = plan_session(user)

    assert brief.target_item_ids == []
    assert get_job(f"skill_items:eng:fra:{basics.id}").status == "failed"  # type: ignore[union-attr]


def _a1_to_b1_curriculum() -> tuple[SkillItem, SkillItem, SkillItem]:
    """One item each at A1, A2 and B1, every milestone requiring the one before."""
    a1 = make_milestone("Basics", cefr_level="A1")
    a2 = make_milestone("Plans", cefr_level="A2", prerequisite_ids=[a1.id])
    b1 = make_milestone("Opinions", cefr_level="B1", prerequisite_ids=[a2.id])
    return make_item(a1, "salut"), make_item(a2, "on se voit"), make_item(b1, "à mon avis")


def test__an_intermediate_learner_starts_past_the_earlier_milestones() -> None:
    user = make_user(proficiency="intermediate")
    _, _, opinion = _a1_to_b1_curriculum()

    assert plan_session(user).target_item_ids == [opinion.id]
    assert assess_learner(user).level == "B1"


def test__prepare_curriculum_skips_milestones_below_the_learners_level(use_fake_llm: FakeLLMClient) -> None:
    user = make_user(proficiency="intermediate")
    basics = make_milestone("Basics", cefr_level="A2")
    opinions = make_milestone("Opinions", cefr_level="B1", prerequisite_ids=[basics.id])
    use_fake_llm.judge_responses[_GeneratedItems] = _GeneratedItems(
        items=[_GeneratedItem(key="avis", type="vocab", target_form="à mon avis", notes="in my opinion")]
    )

    prepare_curriculum(user)

    assert has_milestone_items("eng", "fra", opinions.id)
    assert not has_milestone_items("eng", "fra", basics.id)


def test__an_advanced_learner_gets_nothing_new_and_is_talked_to_at_c1() -> None:
    user = make_user(proficiency="advanced")
    _a1_to_b1_curriculum()

    learner = assess_learner(user)

    assert (learner.level, learner.curriculum_complete) == ("C1", True)
    assert plan_session(user).target_item_ids == []


def test__progress_past_the_starting_level_carries_the_learner_on() -> None:
    user = make_user(proficiency="beginner")
    greeting, plan, opinion = _a1_to_b1_curriculum()
    introduce_items(user.id, [greeting, plan])

    assert assess_learner(user).level == "B1"
    assert opinion.id in plan_session(user).target_item_ids


def test__a_conversation_set_to_a_lower_level_works_on_the_same_progress_within_that_level() -> None:
    user = make_user(proficiency="intermediate")
    greeting, plan, opinion = _a1_to_b1_curriculum()
    introduce_items(user.id, [greeting, opinion])  # due for review now, whatever the conversation

    easy = fixed_scope("beginner")
    assert assess_learner(user, easy).level == "A2"
    # Its reviews leave out the B1 item, and its new item is the A2 one the learner hasn't had.
    assert plan_session(user, easy).target_item_ids == [greeting.id, plan.id]
    # The learner's own level reviews everything they've had and adds nothing below B1.
    assert plan_session(user).target_item_ids == [greeting.id, opinion.id]
