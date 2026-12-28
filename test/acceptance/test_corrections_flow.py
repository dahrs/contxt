from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app.conversation.replies as replies_module
from app.conversation.correction import _Verdict
from app.llm.client import LLMError
from test.conftest import FakeLLMClient, login
from test.factories import make_persona, make_user

_FIX = _Verdict(
    kind="fix", corrected="Je suis allée au marché.", explanation="With être, the past participle agrees: allée."
)


@pytest.fixture(autouse=True)
def _no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(replies_module, "_RETRY_DELAY_SECONDS", 0)


def _start(client: TestClient, *, teacher: bool = False) -> int:
    make_persona(name="Camille", is_beginner_teacher=teacher)
    make_user()
    login(client)
    location = client.post("/chat/teacher" if teacher else "/chat/new", follow_redirects=False).headers["location"]
    return int(location.rsplit("/", 1)[1])


def _send(client: TestClient, conversation_id: int, text: str) -> str:
    client.post(f"/chat/{conversation_id}/message", data={"text": text}, headers={"X-Requested-With": "fetch"})
    thread: str = client.get(f"/chat/{conversation_id}/thread").text
    return thread


def test__a_mistake_gets_a_short_note_and_the_persona_hears_the_better_phrasing(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    conversation_id = _start(client)
    use_fake_llm.judge_responses[_Verdict] = _FIX
    use_fake_llm.generate_response = ("Ah, tu es allée au marché ! Tu as acheté quoi ?", "cli-session-1")

    thread = _send(client, conversation_id, "je suis allé au marché")

    note = thread.split('class="correction"', 1)[1].split("</div>", 1)[0]
    assert "Je suis allée au marché." in note and "the past participle agrees" in note
    [(system, check)] = use_fake_llm.judge_calls_for(_Verdict)
    assert "English" in system and "French" in system
    assert "je suis allé au marché" in check
    turn = use_fake_llm.generate_calls[-1][2]
    assert "Je suis allée au marché." in turn and "Don't mention it, quote it or correct them yourself" in turn


def test__a_message_that_reads_fine_gets_no_note(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    conversation_id = _start(client)

    thread = _send(client, conversation_id, "Je suis allée au marché.")

    assert 'class="correction' not in thread
    assert "showed them a note" not in use_fake_llm.generate_calls[-1][2]


def test__reusing_a_correction_gets_a_word_of_encouragement(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    conversation_id = _start(client)
    use_fake_llm.judge_responses[_Verdict] = _FIX
    _send(client, conversation_id, "je suis allé au marché")
    use_fake_llm.judge_responses[_Verdict] = _Verdict(kind="praise", explanation="Nice - allée agrees now!")

    thread = _send(client, conversation_id, "Puis je suis allée au parc")

    assert 'class="correction praise"' in thread and "Nice - allée agrees now!" in thread
    _, second_check = use_fake_llm.judge_calls_for(_Verdict)[1]
    assert "Je suis allée au marché." in second_check  # it knows what the earlier note showed


def test__the_teachers_thread_is_checked_but_gets_no_separate_note(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    conversation_id = _start(client, teacher=True)
    use_fake_llm.judge_responses[_Verdict] = _FIX

    thread = _send(client, conversation_id, "je suis allé au marché")

    assert len(use_fake_llm.judge_calls_for(_Verdict)) == 1  # its mistakes are tracked like anywhere else
    assert 'class="correction' not in thread
    assert "showed them a note" not in use_fake_llm.generate_calls[-1][2]


def test__a_failed_check_just_leaves_the_message_without_a_note(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    conversation_id = _start(client)
    use_fake_llm.judge_responses[_Verdict] = LLMError("down")
    use_fake_llm.generate_response = ("Super !", "cli-session-1")

    thread = _send(client, conversation_id, "je suis allé au marché")

    assert "Super !" in thread and 'class="correction' not in thread


def test__a_retried_reply_doesnt_check_the_message_again(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    conversation_id = _start(client)
    use_fake_llm.judge_responses[_Verdict] = _FIX
    use_fake_llm.generate_response = LLMError("down")
    _send(client, conversation_id, "je suis allé au marché")
    use_fake_llm.generate_response = ("Super !", "cli-session-1")

    client.post(f"/chat/{conversation_id}/retry", headers={"X-Requested-With": "fetch"})

    assert len(use_fake_llm.judge_calls_for(_Verdict)) == 1
    assert "Je suis allée au marché." in use_fake_llm.generate_calls[-1][2]
