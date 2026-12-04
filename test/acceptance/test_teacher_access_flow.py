from __future__ import annotations

from fastapi.testclient import TestClient

from app.db.conversations import get_conversation
from test.conftest import FakeLLMClient, login
from test.factories import make_persona, make_user


def test__ask_the_teacher_reopens_the_existing_thread(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    teacher = make_persona(is_beginner_teacher=True)
    make_user()
    login(client)

    first = client.post("/chat/teacher", follow_redirects=False).headers["location"]
    second = client.post("/chat/teacher", follow_redirects=False).headers["location"]

    assert first == second
    assert len(use_fake_llm.generate_calls) == 1
    assert get_conversation(int(first.rsplit("/", 1)[-1])).persona_id == teacher.id  # type: ignore[union-attr]


def test__the_teacher_may_explain_in_the_learners_language(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    make_persona(is_beginner_teacher=True)
    make_user(native_lang="eng", target_lang="fra")
    login(client)

    client.post("/chat/teacher")

    assert "switch to English whenever they need an explanation" in use_fake_llm.generate_calls[0][0]


def test__ask_the_teacher_waits_while_the_teacher_is_being_generated(client: TestClient) -> None:
    make_persona(is_beginner_teacher=False)
    make_user()
    login(client)
    from app.db.generation_jobs import start_job

    start_job("personas:fra")  # generation already underway

    response = client.post("/chat/teacher", follow_redirects=False)

    assert response.headers["location"] == "/chat"
