from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.db.connection import get_connection
from app.db.conversations import add_message, create_conversation, get_messages, list_conversations
from app.db.users import get_user_by_id, set_last_proactive_sent_at
from app.llm.client import LLMError
from app.persona.memory import ConversationSyncResult
from scripts.send_daily_messages import main
from test.conftest import FakeLLMClient
from test.factories import make_persona, make_user


def _engaged_user(free_now: bool = True, teacher: bool = False) -> tuple[int, int]:
    hour = datetime.now(UTC).hour if free_now else (datetime.now(UTC).hour + 12) % 24
    persona = make_persona(free_hours=[hour], is_beginner_teacher=teacher)
    user = make_user()
    conversation = create_conversation(user.id, persona.id, "travel", [])
    add_message(conversation.id, "user", "hello there, nice to meet you")
    return user.id, persona.id


def test__sends_a_proactive_opener_to_an_engaged_user(
    use_fake_llm: FakeLLMClient, capsys: pytest.CaptureFixture[str]
) -> None:
    user_id, persona_id = _engaged_user()
    use_fake_llm.judge_responses[ConversationSyncResult] = ConversationSyncResult(relationship_summary="Friendly.")
    use_fake_llm.generate_response = ("Coucou, je pensais à toi !", "cli-session-proactive")

    assert main() == 0

    assert "Sent 1 proactive message" in capsys.readouterr().out
    # Into their existing thread, not a new conversation - and the persona's new session knows how it went.
    [thread] = list_conversations(user_id)
    assert thread.is_proactive and thread.persona_id == persona_id
    assert [m.text for m in get_messages(thread.id)] == ["hello there, nice to meet you", "Coucou, je pensais à toi !"]
    kickoff = use_fake_llm.generate_calls[0][2]
    assert "on your own initiative" in kickoff and "hello there, nice to meet you" in kickoff
    assert get_user_by_id(user_id).last_proactive_sent_at is not None  # type: ignore[union-attr]


def test__a_persona_whose_message_is_unanswered_doesnt_write_again(use_fake_llm: FakeLLMClient) -> None:
    user_id, _ = _engaged_user()
    [thread] = list_conversations(user_id)
    add_message(thread.id, "assistant", "Et toi, tu fais quoi ce week-end ?")

    main()

    assert [m.role for m in get_messages(thread.id)] == ["user", "assistant"]
    assert use_fake_llm.generate_calls == []


def test__no_new_outreach_until_the_learner_has_written_since_the_last(use_fake_llm: FakeLLMClient) -> None:
    user_id, _ = _engaged_user()
    with get_connection() as conn:  # the last outreach came after their last message, long enough ago
        conn.execute("UPDATE users SET last_proactive_sent_at = '2020-01-01T00:00:00+00:00' WHERE id = ?", (user_id,))
        conn.execute("UPDATE messages SET created_at = '2019-12-31T00:00:00.000Z'")

    main()

    assert use_fake_llm.generate_calls == []


def test__skips_users_with_no_conversation_history(use_fake_llm: FakeLLMClient) -> None:
    make_persona(free_hours=list(range(24)))
    user = make_user()

    assert main() == 0
    assert list_conversations(user.id) == []


def test__respects_the_cooldown(use_fake_llm: FakeLLMClient) -> None:
    user_id, _ = _engaged_user()
    set_last_proactive_sent_at(user_id, (datetime.now(UTC) - timedelta(hours=1)).isoformat())

    main()

    assert [c for c in list_conversations(user_id) if c.is_proactive] == []


def test__never_selects_the_beginner_teacher(use_fake_llm: FakeLLMClient) -> None:
    user_id, _ = _engaged_user(teacher=True)

    main()

    assert [c for c in list_conversations(user_id) if c.is_proactive] == []


def test__a_failed_opener_is_not_counted_as_sent(
    use_fake_llm: FakeLLMClient, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.conversation.replies as replies_module

    monkeypatch.setattr(replies_module, "_RETRY_DELAY_SECONDS", 0)
    user_id, _ = _engaged_user()
    use_fake_llm.judge_responses[ConversationSyncResult] = ConversationSyncResult(relationship_summary="Friendly.")
    use_fake_llm.generate_response = LLMError("down")

    assert main() == 0

    assert "Sent 0 proactive message" in capsys.readouterr().out
    assert get_user_by_id(user_id).last_proactive_sent_at is None  # type: ignore[union-attr]
