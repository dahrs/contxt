from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app.conversation.replies as replies_module
from app.db.conversations import get_conversation
from app.db.models import SkillItem
from app.db.users import get_user_by_id
from test.conftest import FakeLLMClient, login
from test.factories import make_item, make_milestone, make_persona, make_user


@pytest.fixture(autouse=True)
def _no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(replies_module, "_RETRY_DELAY_SECONDS", 0)


def _curriculum() -> tuple[SkillItem, SkillItem]:
    basics = make_milestone("Basics", cefr_level="A1")
    opinions = make_milestone("Opinions", cefr_level="B1", prerequisite_ids=[basics.id])
    return make_item(basics, "salut"), make_item(opinions, "à mon avis")


def _new_conversation(client: TestClient) -> int:
    location = client.post("/chat/new", follow_redirects=False).headers["location"]
    return int(location.rsplit("/", 1)[1])


def _turn_reminder(client: TestClient, use_fake_llm: FakeLLMClient, conversation_id: int) -> str:
    client.post(f"/chat/{conversation_id}/message", data={"text": "Salut !"}, headers={"X-Requested-With": "fetch"})
    reminder: str = use_fake_llm.generate_calls[-1][2]
    return reminder


def test__the_level_can_be_changed_in_settings(client: TestClient) -> None:
    user = make_user()
    login(client)
    form = {
        "display_name": "Alice",
        "reminder_enabled": "true",
        "reminder_time": "12:00",
        "timezone": "UTC",
        "proficiency": "upper_intermediate",
    }

    assert client.post("/settings", data=form, follow_redirects=False).status_code == 303

    assert get_user_by_id(user.id).proficiency == "upper_intermediate"  # type: ignore[union-attr]
    assert 'value="upper_intermediate" checked' in client.get("/settings").text


def test__a_conversation_can_have_its_own_level_and_retargets_to_it(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    make_persona(name="Camille")
    make_user()  # a beginner
    greeting, opinion = _curriculum()
    login(client)
    conversation_id = _new_conversation(client)
    assert get_conversation(conversation_id).target_item_ids == [greeting.id]  # type: ignore[union-attr]

    client.post(f"/chat/{conversation_id}/level", data={"proficiency": "intermediate"})

    conversation = get_conversation(conversation_id)
    assert conversation is not None
    assert (conversation.proficiency, conversation.target_item_ids) == ("intermediate", [opinion.id])
    assert "· Intermediate (B1)" in client.get(f"/chat/{conversation_id}").text
    assert "at CEFR B1" in _turn_reminder(client, use_fake_llm, conversation_id)

    client.post(f"/chat/{conversation_id}/level", data={"proficiency": ""})

    assert get_conversation(conversation_id).proficiency is None  # type: ignore[union-attr]
    assert "at CEFR A1" in _turn_reminder(client, use_fake_llm, conversation_id)


def test__two_conversations_can_run_at_different_levels(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    make_persona(name="Camille")
    make_persona(name="Lucas")
    make_user()
    _curriculum()
    login(client)
    harder = _new_conversation(client)
    usual = _new_conversation(client)

    client.post(f"/chat/{harder}/level", data={"proficiency": "intermediate"})

    assert "at CEFR B1" in _turn_reminder(client, use_fake_llm, harder)
    assert "at CEFR A1" in _turn_reminder(client, use_fake_llm, usual)


def test__an_unknown_conversation_level_changes_nothing(client: TestClient) -> None:
    make_persona(name="Camille")
    make_user()
    login(client)
    conversation_id = _new_conversation(client)

    client.post(f"/chat/{conversation_id}/level", data={"proficiency": "native"})

    assert get_conversation(conversation_id).proficiency is None  # type: ignore[union-attr]
