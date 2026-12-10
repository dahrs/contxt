from __future__ import annotations

import sqlite3

import pytest

from app.db.conversations import (
    add_conversation_targets,
    add_item_event,
    add_item_exposures,
    add_message,
    claim_reply,
    count_user_messages,
    create_conversation,
    delete_conversation,
    fail_reply,
    get_conversation,
    get_judged_item_ids,
    get_last_messages,
    get_last_user_message_at,
    get_message_correction,
    get_messages,
    get_messages_missing_readings,
    get_messages_with_persona_after,
    get_most_recent_conversation_with_persona,
    get_most_recent_persona_id,
    get_persona_engagement_token_counts,
    get_personas_awaiting_reply,
    get_recent_target_item_ids,
    get_recent_topics,
    get_shown_item_ids,
    get_thread_activity,
    get_unanswered_user_messages,
    list_conversations,
    list_pending_reply_conversation_ids,
    record_opening_message,
    record_reply,
    release_reply_if_caught_up,
    restart_conversation,
    set_conversation_topic,
    set_message_correction,
    set_message_readings,
)
from app.db.milestones import create_milestone
from app.db.models import Correction, ReadingSpan
from app.db.skills import create_skill_item
from app.db.users import create_user
from test.factories import make_persona as _make_persona


def _milestone_id() -> int:
    return create_milestone("Greetings", "Can greet someone", "A1").id


def test__create_conversation_roundtrip() -> None:
    user = create_user("alice", "pw", "Alice", "eng", "fra")
    persona = _make_persona()
    item = create_skill_item("vocab", "eng", "fra", _milestone_id(), "bonjour", "notes")

    conversation = create_conversation(user.id, persona.id, "travel", [item.id])

    assert conversation.user_id == user.id
    assert conversation.persona_id == persona.id
    assert conversation.target_item_ids == [item.id]
    assert get_conversation(conversation.id) == conversation


def test__get_conversation_missing_returns_none() -> None:
    assert get_conversation(999) is None


def test__add_message_and_get_messages_in_order() -> None:
    user = create_user("alice", "pw", "Alice", "eng", "fra")
    conversation = create_conversation(user.id, _make_persona().id, "travel", [])

    add_message(conversation.id, "assistant", "bonjour!")
    add_message(conversation.id, "user", "salut")

    texts = [m.text for m in get_messages(conversation.id)]
    assert texts == ["bonjour!", "salut"]


def test__get_judged_item_ids_reflects_recorded_events() -> None:
    user = create_user("alice", "pw", "Alice", "eng", "fra")
    item = create_skill_item("vocab", "eng", "fra", _milestone_id(), "bonjour", "notes")
    conversation = create_conversation(user.id, _make_persona().id, "travel", [item.id])
    message = add_message(conversation.id, "user", "bonjour")

    assert get_judged_item_ids(conversation.id) == set()

    add_item_event(message.id, item.id, "correct")

    assert get_judged_item_ids(conversation.id) == {item.id}


def test__get_most_recent_persona_id_picks_latest_conversation() -> None:
    user = create_user("alice", "pw", "Alice", "eng", "fra")
    first = _make_persona()
    second = _make_persona()
    create_conversation(user.id, first.id, "travel", [])
    create_conversation(user.id, second.id, "cooking", [])

    assert get_most_recent_persona_id(user.id) == second.id


def test__get_most_recent_persona_id_none_when_no_conversations() -> None:
    user = create_user("alice", "pw", "Alice", "eng", "fra")

    assert get_most_recent_persona_id(user.id) is None


def test__get_messages_with_persona_after_only_returns_newer_messages_with_that_persona() -> None:
    user = create_user("alice", "pw", "Alice", "eng", "fra")
    persona_a = _make_persona()
    persona_b = _make_persona()
    conv_a = create_conversation(user.id, persona_a.id, "travel", [])
    conv_b = create_conversation(user.id, persona_b.id, "cooking", [])
    add_message(conv_a.id, "user", "to persona a")
    second = add_message(conv_a.id, "assistant", "reply from a")
    add_message(conv_b.id, "user", "to persona b")

    newer = get_messages_with_persona_after(user.id, persona_a.id, after_message_id=0)
    assert [m.text for m in newer] == ["to persona a", "reply from a"]

    only_after_first = get_messages_with_persona_after(user.id, persona_a.id, after_message_id=second.id - 1)
    assert [m.id for m in only_after_first] == [second.id]


def test__list_conversations_orders_newest_first() -> None:
    user = create_user("alice", "pw", "Alice", "eng", "fra")
    create_conversation(user.id, _make_persona().id, "first", [])
    create_conversation(user.id, _make_persona().id, "second", [])

    topics = [c.topic for c in list_conversations(user.id)]
    assert topics == ["second", "first"]


def test__get_recent_topics_respects_limit() -> None:
    user = create_user("alice", "pw", "Alice", "eng", "fra")
    for topic in ("a", "b", "c"):
        create_conversation(user.id, _make_persona().id, topic, [])

    assert get_recent_topics(user.id, limit=2) == ["c", "b"]


def test__get_persona_engagement_token_counts_counts_user_messages_only() -> None:
    user = create_user("alice", "pw", "Alice", "eng", "fra")
    persona = _make_persona()
    conversation = create_conversation(user.id, persona.id, "travel", [])
    add_message(conversation.id, "user", "one two three")
    add_message(conversation.id, "assistant", "this is a much longer reply with many more words")
    add_message(conversation.id, "user", "four five")

    counts = get_persona_engagement_token_counts(user.id)

    assert counts == {persona.id: 5}  # 3 + 2 user-sent tokens, the assistant's words never count


def test__get_persona_engagement_token_counts_excludes_beginner_teacher() -> None:
    user = create_user("alice", "pw", "Alice", "eng", "fra")
    teacher = _make_persona(is_beginner_teacher=True)
    conversation = create_conversation(user.id, teacher.id, "help", [])
    add_message(conversation.id, "user", "lots and lots of words here to the teacher")

    assert get_persona_engagement_token_counts(user.id) == {}


def test__get_persona_engagement_token_counts_sums_across_multiple_conversations() -> None:
    user = create_user("alice", "pw", "Alice", "eng", "fra")
    persona = _make_persona()
    first = create_conversation(user.id, persona.id, "travel", [])
    second = create_conversation(user.id, persona.id, "cooking", [], native_lang="spa")  # another pair's thread
    add_message(first.id, "user", "one two")
    add_message(second.id, "user", "three four five")

    assert get_persona_engagement_token_counts(user.id) == {persona.id: 5}


def test__get_most_recent_conversation_with_persona_found_and_missing() -> None:
    user = create_user("alice", "pw", "Alice", "eng", "fra")
    persona_a = _make_persona()
    persona_b = _make_persona()
    create_conversation(user.id, persona_a.id, "first", [], native_lang="spa")
    latest = create_conversation(user.id, persona_a.id, "second", [])

    assert get_most_recent_conversation_with_persona(user.id, persona_a.id) == latest
    assert get_most_recent_conversation_with_persona(user.id, persona_b.id) is None


def _conversation() -> int:
    user = create_user("bob", "pw", "Bob", "eng", "fra")
    return create_conversation(user.id, _make_persona().id, "travel", []).id


def test__create_conversation_starts_idle_with_nothing_answered() -> None:
    conversation = get_conversation(_conversation())

    assert conversation is not None
    assert conversation.reply_status == "idle"
    assert conversation.answered_through_message_id == 0
    assert conversation.engagement_topic_ids == []


def test__claim_reply_succeeds_once_until_released() -> None:
    conversation_id = _conversation()

    assert claim_reply(conversation_id) is True
    assert claim_reply(conversation_id) is False
    assert get_conversation(conversation_id).reply_status == "pending"  # type: ignore[union-attr]


def test__claim_reply_is_possible_again_after_a_failure() -> None:
    conversation_id = _conversation()
    claim_reply(conversation_id)
    fail_reply(conversation_id, "boom")

    assert claim_reply(conversation_id) is True
    assert get_conversation(conversation_id).reply_error is None  # type: ignore[union-attr]


def test__release_reply_refuses_before_the_opening_message_exists() -> None:
    conversation_id = _conversation()
    claim_reply(conversation_id)

    assert release_reply_if_caught_up(conversation_id) is False


def test__release_reply_succeeds_once_every_user_message_is_answered() -> None:
    conversation_id = _conversation()
    claim_reply(conversation_id)
    record_opening_message(conversation_id, "session-1", "hi!")
    question = add_message(conversation_id, "user", "how are you?")

    assert release_reply_if_caught_up(conversation_id) is False  # the question is still unanswered

    record_reply(conversation_id, "great, you?", answered_through_message_id=question.id)

    assert release_reply_if_caught_up(conversation_id) is True
    assert get_conversation(conversation_id).reply_status == "idle"  # type: ignore[union-attr]


def test__get_unanswered_user_messages_only_returns_messages_after_the_watermark() -> None:
    conversation_id = _conversation()
    record_opening_message(conversation_id, "session-1", "hi!")
    first = add_message(conversation_id, "user", "first")
    record_reply(conversation_id, "reply", answered_through_message_id=first.id)
    second = add_message(conversation_id, "user", "second")
    third = add_message(conversation_id, "user", "third")

    assert [m.id for m in get_unanswered_user_messages(conversation_id)] == [second.id, third.id]


def test__record_opening_message_sets_session_and_stores_the_message_together() -> None:
    conversation_id = _conversation()

    message = record_opening_message(conversation_id, "session-1", "hi!")

    conversation = get_conversation(conversation_id)
    assert conversation is not None
    assert conversation.claude_session_id == "session-1"
    assert get_messages(conversation_id) == [message]


def test__record_opening_message_refuses_a_second_opener() -> None:
    conversation_id = _conversation()
    record_opening_message(conversation_id, "session-1", "hi!")

    assert record_opening_message(conversation_id, "session-2", "hello again!") is None

    assert get_conversation(conversation_id).claude_session_id == "session-1"  # type: ignore[union-attr]
    assert [m.text for m in get_messages(conversation_id)] == ["hi!"]


def test__record_reply_refuses_to_answer_the_same_messages_twice() -> None:
    conversation_id = _conversation()
    record_opening_message(conversation_id, "session-1", "hi!")
    question = add_message(conversation_id, "user", "how are you?")
    record_reply(conversation_id, "great!", answered_through_message_id=question.id)

    assert record_reply(conversation_id, "great, again!", answered_through_message_id=question.id) is None

    assert [m.text for m in get_messages(conversation_id)] == ["hi!", "how are you?", "great!"]


def test__add_conversation_targets_appends_only_new_ids() -> None:
    conversation = get_conversation(_conversation())
    assert conversation is not None
    add_conversation_targets(conversation.id, [1, 2])

    assert add_conversation_targets(conversation.id, [2, 3]) == [1, 2, 3]
    assert get_conversation(conversation.id).target_item_ids == [1, 2, 3]  # type: ignore[union-attr]


def test__get_shown_item_ids_collects_exposures_from_this_conversation_only() -> None:
    milestone = create_milestone("m", "d", "A1")
    first_item = create_skill_item("vocab", "eng", "fra", milestone.id, "bonjour", "hello")
    second_item = create_skill_item("vocab", "eng", "fra", milestone.id, "merci", "thanks")
    here = _conversation()
    elsewhere = create_conversation(1, _make_persona().id, "cooking", []).id
    add_item_exposures(add_message(here, "assistant", "Bonjour !").id, [first_item.id])
    add_item_exposures(add_message(elsewhere, "assistant", "Merci !").id, [second_item.id])

    assert get_shown_item_ids(here) == {first_item.id}


def test__get_recent_target_item_ids_covers_only_the_latest_conversations_of_that_pair() -> None:
    create_user("alice", "pw", "Alice", "eng", "fra")
    persona_id = _make_persona().id
    create_conversation(1, persona_id, "a", [1])
    create_conversation(1, _make_persona().id, "b", [2])
    create_conversation(1, _make_persona().id, "c", [3, 4])
    create_conversation(1, _make_persona(target_lang="jpn").id, "d", [5])
    create_conversation(1, persona_id, "e", [6], native_lang="spa")

    assert get_recent_target_item_ids(1, ("eng", "fra"), 2) == {2, 3, 4}


def test__list_conversations_can_keep_to_one_pair() -> None:
    create_user("alice", "pw", "Alice", "eng", "fra")
    camille = _make_persona()
    french = create_conversation(1, camille.id, "a", []).id
    japanese = create_conversation(1, _make_persona(target_lang="jpn").id, "b", []).id
    french_from_spanish = create_conversation(1, camille.id, "c", [], native_lang="spa").id

    assert [c.id for c in list_conversations(1, ("eng", "fra"))] == [french]
    assert [c.id for c in list_conversations(1, ("eng", "jpn"))] == [japanese]
    assert [c.id for c in list_conversations(1, ("spa", "fra"))] == [french_from_spanish]
    assert {c.id for c in list_conversations(1)} == {french, japanese, french_from_spanish}


def test__create_conversation_belongs_to_the_pair_the_learner_is_on_unless_told() -> None:
    create_user("alice", "pw", "Alice", "eng", "fra")
    persona_id = _make_persona().id

    assert create_conversation(1, persona_id, "a", []).native_lang == "eng"
    assert create_conversation(1, persona_id, "b", [], native_lang="spa").native_lang == "spa"


def test__get_most_recent_conversation_with_persona_can_keep_to_one_native_language() -> None:
    create_user("alice", "pw", "Alice", "eng", "fra")
    persona_id = _make_persona().id
    english = create_conversation(1, persona_id, "a", []).id
    spanish = create_conversation(1, persona_id, "b", [], native_lang="spa").id

    assert get_most_recent_conversation_with_persona(1, persona_id).id == spanish  # type: ignore[union-attr]
    found = get_most_recent_conversation_with_persona(1, persona_id, native_lang="eng")
    assert found is not None and found.id == english


def test__delete_conversation_removes_it_and_its_messages_only() -> None:
    doomed = _conversation()
    kept = create_conversation(1, _make_persona().id, "cooking", []).id
    message = add_message(doomed, "assistant", "Salut !")
    set_message_readings(message.id, "ipa", [ReadingSpan(text="Salut", reading="saly")])
    add_message(kept, "assistant", "Coucou")

    delete_conversation(doomed)

    assert get_conversation(doomed) is None
    assert get_messages(doomed) == []
    assert [m.text for m in get_messages(kept)] == ["Coucou"]


def test__a_reply_for_a_deleted_conversation_is_dropped() -> None:
    conversation_id = _conversation()
    question = add_message(conversation_id, "user", "Ça va ?")
    delete_conversation(conversation_id)

    assert record_reply(conversation_id, "Oui !", question.id) is None
    assert record_opening_message(conversation_id, "session", "Salut") is None


def test__count_user_messages_ignores_persona_messages() -> None:
    conversation_id = _conversation()
    add_message(conversation_id, "assistant", "hi")
    add_message(conversation_id, "user", "hey")

    assert count_user_messages(conversation_id) == 1


def test__list_pending_reply_conversation_ids_only_lists_pending() -> None:
    pending = _conversation()
    idle = create_conversation(1, _make_persona().id, "cooking", []).id
    claim_reply(pending)

    assert list_pending_reply_conversation_ids() == [pending]
    assert idle not in list_pending_reply_conversation_ids()


def test__get_last_messages_returns_each_conversations_latest_message() -> None:
    first = _conversation()
    second = create_conversation(1, _make_persona().id, "cooking", []).id
    add_message(first, "assistant", "old")
    latest = add_message(first, "user", "new")

    assert get_last_messages([first, second]) == {first: latest}


def test__list_conversations_orders_by_latest_activity() -> None:
    older = _conversation()
    newer = create_conversation(1, _make_persona().id, "cooking", []).id
    add_message(older, "user", "bumped back to the top")

    assert [c.id for c in list_conversations(1)] == [older, newer]


def test__get_most_recent_conversation_with_persona_can_exclude_one() -> None:
    user = create_user("carol", "pw", "Carol", "eng", "fra")
    persona = _make_persona()
    earlier = create_conversation(user.id, persona.id, "first", [], native_lang="spa")
    current = create_conversation(user.id, persona.id, "second", [])

    found = get_most_recent_conversation_with_persona(user.id, persona.id, exclude_conversation_id=current.id)

    assert found == earlier


def test__messages_come_with_their_readings_of_the_requested_kind_only() -> None:
    conversation_id = _conversation()
    opener = record_opening_message(conversation_id, "s1", "音楽、好き?")
    assert opener is not None
    add_message(conversation_id, "user", "はい")
    kana = [ReadingSpan(text="音楽", reading="おんがく"), ReadingSpan(text="、好き?")]
    set_message_readings(opener.id, "kana", kana)
    set_message_readings(opener.id, "romaji", [ReadingSpan(text="音楽、好き?", reading="ongaku, suki?")])

    with_kana = get_messages(conversation_id, "kana")
    assert [m.readings for m in with_kana] == [kana, None]
    assert [m.readings for m in get_messages(conversation_id)] == [None, None]
    assert get_messages(conversation_id, "ipa")[0].readings is None


def test__set_message_readings_replaces_and_records_when_there_is_nothing_to_show() -> None:
    conversation_id = _conversation()
    opener = record_opening_message(conversation_id, "s1", "Salut")
    assert opener is not None
    set_message_readings(opener.id, "ipa", [ReadingSpan(text="Salut", reading="saly")])
    set_message_readings(opener.id, "ipa", None)

    assert get_messages(conversation_id, "ipa")[0].readings is None
    assert get_messages_missing_readings(conversation_id, "ipa", 10) == []


def test__get_messages_missing_readings_lists_recent_persona_messages_newest_first() -> None:
    conversation_id = _conversation()
    first = record_opening_message(conversation_id, "s1", "一")
    assert first is not None
    learner = add_message(conversation_id, "user", "二")
    second = record_reply(conversation_id, "三", answered_through_message_id=learner.id)
    third = add_message(conversation_id, "assistant", "四")
    assert second is not None
    set_message_readings(second.id, "kana", None)

    missing = get_messages_missing_readings(conversation_id, "kana", 10)

    assert [m.id for m in missing] == [third.id, first.id]
    assert [m.id for m in get_messages_missing_readings(conversation_id, "kana", 1)] == [third.id]


def test__set_conversation_topic_changes_only_that_conversation() -> None:
    conversation_id = _conversation()

    set_conversation_topic(conversation_id, "japanese history")

    assert get_conversation(conversation_id).topic == "japanese history"  # type: ignore[union-attr]


def test__a_learner_has_one_thread_per_persona_in_each_pair() -> None:
    create_user("alice", "pw", "Alice", "eng", "fra")
    persona_id = _make_persona().id
    create_conversation(1, persona_id, "a", [])
    create_conversation(1, persona_id, "b", [], native_lang="spa")  # another pair: its own thread

    with pytest.raises(sqlite3.IntegrityError):
        create_conversation(1, persona_id, "c", [])


def test__restart_conversation_gives_the_thread_a_new_brief_and_session() -> None:
    conversation_id = _conversation()
    record_opening_message(conversation_id, "s1", "Salut !")
    asked = add_message(conversation_id, "user", "Ça va ?")
    before = get_conversation(conversation_id)

    assert restart_conversation(conversation_id, "music", [7], [3], is_proactive=True)

    after = get_conversation(conversation_id)
    assert before is not None and after is not None
    assert (after.topic, after.target_item_ids, after.engagement_topic_ids) == ("music", [7], [3])
    assert after.is_proactive and after.claude_session_id is None and after.reply_status == "idle"
    assert after.answered_through_message_id == asked.id  # picked back up: what was said is behind them
    assert after.started_at > before.started_at
    assert [m.text for m in get_messages(conversation_id)] == ["Salut !", "Ça va ?"]  # the thread stays


def test__restart_conversation_leaves_a_thread_with_a_reply_on_its_way() -> None:
    conversation_id = _conversation()
    assert claim_reply(conversation_id)

    assert not restart_conversation(conversation_id, "music", [], [], is_proactive=False)
    assert get_conversation(conversation_id).topic == "travel"  # type: ignore[union-attr]


def test__get_personas_awaiting_reply_are_those_who_wrote_last() -> None:
    create_user("alice", "pw", "Alice", "eng", "fra")
    waiting, answered, typing, silent = (_make_persona().id for _ in range(4))
    add_message(create_conversation(1, waiting, "a", []).id, "assistant", "Tu es là ?")
    answered_id = create_conversation(1, answered, "b", []).id
    add_message(answered_id, "assistant", "Salut")
    add_message(answered_id, "user", "Salut !")
    claim_reply(create_conversation(1, typing, "c", []).id)
    create_conversation(1, silent, "d", [])

    assert get_personas_awaiting_reply(1) == {waiting, typing}


def test__get_thread_activity_is_the_latest_message_or_the_start() -> None:
    create_user("alice", "pw", "Alice", "eng", "fra")
    talked, quiet = _make_persona().id, _make_persona().id
    message = add_message(create_conversation(1, talked, "a", []).id, "user", "Bonjour")
    quiet_thread = create_conversation(1, quiet, "b", [])
    create_conversation(1, _make_persona().id, "c", [], native_lang="spa")  # another pair

    assert get_thread_activity(1, "eng") == {talked: message.created_at, quiet: quiet_thread.started_at}


def test__get_last_user_message_at_spans_every_conversation() -> None:
    create_user("alice", "pw", "Alice", "eng", "fra")
    assert get_last_user_message_at(1) is None
    add_message(create_conversation(1, _make_persona().id, "a", []).id, "user", "Un")
    later = add_message(create_conversation(1, _make_persona().id, "b", []).id, "user", "Deux")
    add_message(create_conversation(1, _make_persona().id, "c", []).id, "assistant", "Trois")

    assert get_last_user_message_at(1) == later.created_at


def test__a_message_keeps_its_first_correction_and_threads_carry_it() -> None:
    conversation_id = _conversation()
    message = add_message(conversation_id, "user", "Je suis allé au magasin hier et j'ai acheté du pain")
    fix = Correction(kind="fix", corrected="Je suis allée", explanation="Avec être, le participe s'accorde.")

    set_message_correction(message.id, fix)
    set_message_correction(message.id, Correction(kind="none"))

    assert get_message_correction(message.id) == fix
    assert get_messages(conversation_id)[0].correction == fix
