from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app.conversation.replies as replies_module
from app.conversation.replies import run_reply_job
from app.db.conversations import add_message, claim_reply, create_conversation, get_conversation, get_messages
from app.db.users import add_user_pair, get_user_by_id, list_user_pairs, switch_pair
from app.persona.memory import ConversationSyncResult
from test.conftest import FakeLLMClient, login
from test.factories import make_persona, make_user


@pytest.fixture(autouse=True)
def _no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(replies_module, "_RETRY_DELAY_SECONDS", 0)


def _current_pair(user_id: int) -> tuple[str, str]:
    user = get_user_by_id(user_id)
    assert user is not None
    return user.native_lang, user.target_lang


def _pairs(user_id: int) -> list[tuple[str, str]]:
    return [(pair.native_lang, pair.target_lang) for pair in list_user_pairs(user_id)]


def test__adding_a_pair_with_another_target_switches_to_it_and_waits_for_its_personas(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    user = make_user()  # English -> French
    make_persona(name="Camille")
    login(client)

    page = client.get("/languages/add")
    assert '<option value="eng" selected>English</option>' in page.text  # "I speak" starts at their own

    response = client.post("/languages/add", data={"native_lang": "eng", "target_lang": "jpn"}, follow_redirects=False)

    assert response.headers["location"] == "/chat"
    assert _current_pair(user.id) == ("eng", "jpn")
    assert _pairs(user.id) == [("eng", "fra"), ("eng", "jpn")]
    wait = client.get("/chat")
    assert "first time anyone's learned Japanese here" in wait.text
    assert 'name="pair" value="eng:fra"' in wait.text  # back to French meanwhile


def test__the_same_language_can_be_learned_from_another_native_language(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    user = make_user(native_lang="fra", target_lang="jpn")
    yuki = make_persona(target_lang="jpn", name="Yuki")
    make_persona(target_lang="jpn", name="Ren")
    french_side = create_conversation(user.id, yuki.id, "food", [])
    add_message(french_side.id, "assistant", "おはよう！")
    login(client)

    client.post("/languages/add", data={"native_lang": "eng", "target_lang": "jpn"})
    english_side = client.get("/chat")

    assert _current_pair(user.id) == ("eng", "jpn")
    assert "おはよう！" not in english_side.text  # the French speaker's conversations stay on that side
    assert "No conversations in Japanese yet." in english_side.text
    # Two pairs from different languages: the tabs name both languages.
    assert 'aria-current="true">English → Japanese</span>' in english_side.text
    french_tab = english_side.text.split('value="fra:jpn"', 1)[1].split("</button>", 1)[0]
    assert "French → Japanese" in french_tab and "turn-dot" in french_tab

    # Personas are shared by both pairs, but a new conversation belongs to the pair the learner is on.
    use_fake_llm.generate_response = ("Hi!", "cli-session-1")
    # Whoever they meet (both are new in this pair), Yuki remembers them from French: that memory syncs.
    use_fake_llm.judge_responses[ConversationSyncResult] = ConversationSyncResult(relationship_summary="Nice.")
    conversation_id = int(client.post("/chat/new", follow_redirects=False).headers["location"].rsplit("/", 1)[1])
    conversation = get_conversation(conversation_id)
    assert conversation is not None and conversation.native_lang == "eng"
    system_prompt, _, _ = use_fake_llm.generate_calls[0]
    assert "English" in system_prompt


@pytest.mark.parametrize(
    ("native", "target", "error"),
    [
        ("eng", "fra", "already learning English → French"),
        ("eng", "eng", "two different languages"),
        ("eng", "xyz", "both languages"),
        ("", "jpn", "both languages"),
    ],
)
def test__adding_a_pair_refuses_one_that_cant_be_added(
    client: TestClient, native: str, target: str, error: str
) -> None:
    user = make_user()
    login(client)

    response = client.post("/languages/add", data={"native_lang": native, "target_lang": target})

    assert response.status_code == 400
    assert error in response.text
    assert _pairs(user.id) == [("eng", "fra")]


def test__each_pair_lists_only_its_own_conversations(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    user = make_user()
    camille = make_persona(name="Camille")
    make_persona(target_lang="jpn", name="Yuki")
    french = create_conversation(user.id, camille.id, "travel", [])
    add_message(french.id, "assistant", "Tu fais quoi ce soir ?")
    add_user_pair(user.id, "eng", "jpn", is_absolute_beginner=False)
    switch_pair(user.id, "eng", "jpn")
    login(client)

    japanese_index = client.get("/chat")

    assert "Tu fais quoi ce soir ?" not in japanese_index.text
    assert "No conversations in Japanese yet." in japanese_index.text
    assert 'aria-current="true">Japanese</span>' in japanese_index.text  # one native language: short names
    french_tab = japanese_index.text.split('value="eng:fra"', 1)[1].split("</button>", 1)[0]
    assert "turn-dot" in french_tab  # it's the learner's turn in French

    client.post("/languages/switch", data={"pair": "eng:fra"})
    french_index = client.get("/chat")

    assert "Tu fais quoi ce soir ?" in french_index.text
    assert 'aria-current="true">French</span>' in french_index.text


def test__switching_to_a_pair_not_learned_does_nothing(client: TestClient) -> None:
    user = make_user()
    login(client)

    response = client.post("/languages/switch", data={"pair": "eng:jpn"}, follow_redirects=False)

    assert response.headers["location"] == "/chat"
    assert _current_pair(user.id) == ("eng", "fra")


def test__a_beginner_in_a_new_pair_starts_with_the_teacher(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    make_user()  # not a beginner in French
    make_persona(name="Camille")
    make_persona(target_lang="jpn", name="Yuki")
    make_persona(target_lang="jpn", name="Sensei", is_beginner_teacher=True)
    login(client)
    client.post("/languages/add", data={"native_lang": "eng", "target_lang": "jpn", "absolute_beginner": "true"})

    page = client.get(client.post("/chat/new", follow_redirects=False).headers["location"])

    assert "Sensei" in page.text
    system_prompt, _, _ = use_fake_llm.generate_calls[0]
    assert "Japanese" in system_prompt and "French" not in system_prompt


def test__each_pair_has_its_own_teacher_thread(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    user = make_user(native_lang="fra", target_lang="jpn")
    make_persona(target_lang="jpn", name="Yuki")
    make_persona(target_lang="jpn", name="Sensei", is_beginner_teacher=True)
    login(client)
    french_thread = client.post("/chat/teacher", follow_redirects=False).headers["location"]

    add_user_pair(user.id, "eng", "jpn", is_absolute_beginner=False)
    client.post("/languages/switch", data={"pair": "eng:jpn"})
    english_thread = client.post("/chat/teacher", follow_redirects=False).headers["location"]

    assert english_thread != french_thread
    client.post("/languages/switch", data={"pair": "fra:jpn"})
    assert client.post("/chat/teacher", follow_redirects=False).headers["location"] == french_thread


def test__opening_a_conversation_of_another_pair_switches_to_it(client: TestClient) -> None:
    user = make_user()
    yuki = make_persona(target_lang="jpn", name="Yuki")
    add_user_pair(user.id, "eng", "jpn", is_absolute_beginner=False)
    conversation = create_conversation(user.id, yuki.id, "food", [], native_lang="eng")
    login(client)

    page = client.get(f"/chat/{conversation.id}")

    assert "Yuki" in page.text
    assert _current_pair(user.id) == ("eng", "jpn")


def test__a_reply_is_written_for_the_conversations_pair_whichever_the_learner_is_on(
    use_fake_llm: FakeLLMClient,
) -> None:
    user = make_user()
    camille = make_persona(name="Camille")
    add_user_pair(user.id, "spa", "jpn", is_absolute_beginner=False)
    switch_pair(user.id, "spa", "jpn")
    conversation = create_conversation(user.id, camille.id, "travel", [], native_lang="eng")
    use_fake_llm.generate_response = ("Salut !", "cli-session-1")

    assert claim_reply(conversation.id)
    run_reply_job(conversation.id)

    assert [m.text for m in get_messages(conversation.id)] == ["Salut !"]
    system_prompt, _, _ = use_fake_llm.generate_calls[0]
    assert "only in French" in system_prompt and "English" in system_prompt and "Spanish" not in system_prompt
