from __future__ import annotations

from fastapi.testclient import TestClient

from app.db.persona_memory import upsert_memory
from app.db.personas import get_persona
from app.db.users import set_interests
from app.persona.memory import CharacterUpdates, ConversationSyncResult
from test.conftest import FakeLLMClient, login
from test.factories import make_persona, make_user


def _start(client: TestClient) -> int:
    response = client.post("/chat/new", follow_redirects=False)
    return int(response.headers["location"].rsplit("/", 1)[-1])


def test__the_next_conversation_with_the_same_persona_carries_relationship_memory(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    make_persona()  # only one regular persona, so conversation #2 gets the same one
    make_user()
    login(client)
    first = _start(client)
    client.post(f"/chat/{first}/message", data={"text": "I'm a nurse who loves hiking"})
    use_fake_llm.judge_responses[ConversationSyncResult] = ConversationSyncResult(
        relationship_summary="Alice is a nurse who loves hiking."
    )

    _start(client)

    first_prompt, second_prompt = use_fake_llm.generate_calls[0][0], use_fake_llm.generate_calls[-1][0]
    assert "nurse who loves hiking" not in first_prompt
    assert "nurse who loves hiking" in second_prompt


def test__a_character_commitment_shows_up_in_the_next_conversation(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    persona = make_persona(interests=["cooking"])
    user = make_user()
    set_interests(user.id, {"painting": 1.0})
    login(client)
    first = _start(client)
    client.post(f"/chat/{first}/message", data={"text": "Do you still cook much?"})
    use_fake_llm.judge_responses[ConversationSyncResult] = ConversationSyncResult(
        relationship_summary="They asked about cooking.",
        character_updates=CharacterUpdates(interests_added=["painting"], interests_removed=["cooking"]),
    )

    _start(client)

    updated = get_persona(persona.id)
    assert updated is not None and updated.interests == ["painting"]
    assert "recently gotten curious about painting" in use_fake_llm.generate_calls[0][0]
    assert "are both into painting" in use_fake_llm.generate_calls[-1][0]


def test__a_persona_never_sees_another_personas_memory(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    persona_a = make_persona(name="Persona A")
    make_persona(name="Persona B")
    make_user()
    login(client)
    upsert_memory(1, persona_a.id, summary="told persona A she is a nurse", last_summarized_message_id=0)

    _start(client)

    system_prompt = use_fake_llm.generate_calls[0][0]
    if "Persona A" in system_prompt:
        assert "told persona A she is a nurse" in system_prompt
    else:
        assert "told persona A she is a nurse" not in system_prompt
