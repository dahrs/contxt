from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app.conversation.replies as replies_module
from app.conversation.signals import ItemOutcomeEntry, SpeakerCheck, TurnJudgement
from app.db.conversations import add_message, claim_reply, create_conversation, get_conversation, get_messages
from app.db.memory import get_state
from app.llm.client import LLMError
from app.persona.generation import _GeneratedPersona, _GeneratedPersonas
from test.conftest import FakeLLMClient, login
from test.factories import make_item, make_milestone, make_persona, make_user


@pytest.fixture(autouse=True)
def _no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(replies_module, "_RETRY_DELAY_SECONDS", 0)


def _conversation_id(response_location: str) -> int:
    return int(response_location.rsplit("/", 1)[-1])


def test__new_conversation_redirects_straight_to_the_chat_and_the_opener_arrives(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    make_persona(name="Camille")
    make_user()
    login(client)
    use_fake_llm.generate_response = ("Salut ! Ça va ?", "cli-session-1")

    response = client.post("/chat/new", follow_redirects=False)

    assert response.status_code == 303
    page = client.get(response.headers["location"])
    assert "Salut ! Ça va ?" in page.text
    assert "Camille" in page.text
    system_prompt, session_id, _ = use_fake_llm.generate_calls[0]
    assert session_id is None
    assert "only in French" in system_prompt


def test__sending_a_message_stores_it_and_the_reply_arrives_in_the_thread(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    make_persona()
    make_user()
    login(client)
    conversation_id = _conversation_id(client.post("/chat/new", follow_redirects=False).headers["location"])
    use_fake_llm.generate_response = ("Très bien, et toi ?", "cli-session-1")

    response = client.post(
        f"/chat/{conversation_id}/message", data={"text": "  ça va bien  "}, headers={"X-Requested-With": "fetch"}
    )

    assert response.status_code == 204
    thread = client.get(f"/chat/{conversation_id}/thread")
    assert 'data-status="idle"' in thread.text
    assert "ça va bien" in thread.text
    assert "Très bien, et toi ?" in thread.text


def test__a_plain_form_post_still_works_without_javascript(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    make_persona()
    make_user()
    login(client)
    conversation_id = _conversation_id(client.post("/chat/new", follow_redirects=False).headers["location"])

    response = client.post(f"/chat/{conversation_id}/message", data={"text": "salut"}, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == f"/chat/{conversation_id}"


def test__an_empty_message_is_ignored(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    make_persona()
    make_user()
    login(client)
    conversation_id = _conversation_id(client.post("/chat/new", follow_redirects=False).headers["location"])

    client.post(f"/chat/{conversation_id}/message", data={"text": "   "})

    assert [m.role for m in get_messages(conversation_id)] == ["assistant"]


def test__a_pending_reply_shows_a_typing_indicator_and_polling_hook(client: TestClient) -> None:
    user = make_user()
    persona = make_persona(name="Camille")
    conversation = create_conversation(user.id, persona.id, "travel", [])
    claim_reply(conversation.id)
    login(client)

    page = client.get(f"/chat/{conversation.id}")

    assert "Camille is typing" in page.text
    assert 'data-status="pending"' in page.text
    assert f'data-thread-url="/chat/{conversation.id}/thread"' in page.text
    assert '<meta http-equiv="refresh"' in page.text  # inside <noscript>, for browsers without JS


def test__a_failed_reply_offers_a_retry_that_recovers(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    make_persona(name="Camille")
    make_user()
    login(client)
    conversation_id = _conversation_id(client.post("/chat/new", follow_redirects=False).headers["location"])
    use_fake_llm.generate_response = LLMError("down")
    client.post(f"/chat/{conversation_id}/message", data={"text": "hello?"})

    page = client.get(f"/chat/{conversation_id}")
    assert "Camille couldn't reply just now" in page.text
    assert "Something went wrong" not in page.text

    use_fake_llm.generate_response = ("Désolée !", "cli-session-1")
    client.post(f"/chat/{conversation_id}/retry", headers={"X-Requested-With": "fetch"})

    assert get_messages(conversation_id)[-1].text == "Désolée !"
    assert get_conversation(conversation_id).reply_status == "idle"  # type: ignore[union-attr]


def test__the_learners_use_of_a_target_item_updates_their_memory(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    make_persona()
    item = make_item(make_milestone(), "bonjour")
    make_user()
    login(client)
    conversation_id = _conversation_id(client.post("/chat/new", follow_redirects=False).headers["location"])
    assert get_conversation(conversation_id).target_item_ids == [item.id]  # type: ignore[union-attr]
    assert get_state(1, item.id) is None  # not introduced until the persona actually uses it
    use_fake_llm.judge_responses[TurnJudgement] = TurnJudgement(
        speaker_checks=[SpeakerCheck(item_id=item.id, used=True)],
        outcomes=[ItemOutcomeEntry(item_id=item.id, outcome="correct")],
    )

    client.post(f"/chat/{conversation_id}/message", data={"text": "Bonjour !"})

    state = get_state(1, item.id)
    assert state is not None and state.reps == 1


def test__someone_elses_conversation_is_not_reachable(client: TestClient) -> None:
    other = make_user(username="bob")
    conversation = create_conversation(other.id, make_persona().id, "travel", [])
    add_message(conversation.id, "assistant", "private")
    make_user()
    login(client)

    assert client.get(f"/chat/{conversation.id}", follow_redirects=False).headers["location"] == "/chat"
    assert client.get(f"/chat/{conversation.id}/thread").status_code == 404
    send = client.post(f"/chat/{conversation.id}/message", data={"text": "hi"}, headers={"X-Requested-With": "fetch"})
    assert send.status_code == 404
    assert [m.text for m in get_messages(conversation.id)] == ["private"]


def test__index_shows_a_wait_page_while_the_roster_is_generated_then_the_normal_index(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    make_user()
    login(client)
    persona = _GeneratedPersona(
        name="Camille", origin="Tours", age=30, background="b", physical_description="p",
        psychological_profile="p", social_habits="s", explanation_style="e", teaching_philosophy="t",
        correction_style="c", preferred_medium="m", vocabulary_strictness="v", cultural_depth="d",
        timezone="Europe/Paris", daily_routine="r", free_hours=[20], interests=["cooking"],
    )  # fmt: skip
    use_fake_llm.judge_responses[_GeneratedPersonas] = _GeneratedPersonas(personas=[persona] * 5)

    first = client.get("/chat")
    second = client.get("/chat")

    assert "Setting things up" in first.text
    assert "Your conversations" in second.text


def test__new_conversation_waits_instead_of_crashing_without_personas(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    make_user()
    login(client)
    use_fake_llm.judge_responses[_GeneratedPersonas] = LLMError("down")

    response = client.post("/chat/new", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/chat"


def test__index_lists_conversations_with_a_preview_of_the_last_message(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    make_persona(name="Camille")
    make_user()
    login(client)
    use_fake_llm.generate_response = ("On se voit demain ?", "cli-session-1")
    client.post("/chat/new")

    index = client.get("/chat")

    assert "Camille" in index.text
    assert "On se voit demain ?" in index.text
