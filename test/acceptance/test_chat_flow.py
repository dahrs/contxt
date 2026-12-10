from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app.conversation.replies as replies_module
from app.conversation.signals import ItemOutcomeEntry, SpeakerCheck, TurnJudgement
from app.db.conversations import add_message, claim_reply, create_conversation, get_conversation, get_messages
from app.db.memory import get_state, upsert_state
from app.db.models import UserItemState
from app.db.persona_memory import get_memory, upsert_memory
from app.db.reading_help import save_help_options
from app.llm.client import LLMError
from app.persona.generation import _GeneratedPersona, _GeneratedPersonas
from app.readings.annotate import _Part, _PieceHelp, _PiecesHelp
from app.readings.options import _GeneratedOption, _GeneratedOptions
from test.conftest import FakeLLMClient, login
from test.factories import (
    make_help_option,
    make_item,
    make_japanese_help_options,
    make_milestone,
    make_persona,
    make_user,
    set_reading_help,
)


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


def test__index_marks_a_conversation_waiting_on_the_learner_until_they_reply(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    make_persona(name="Camille")
    make_user()
    login(client)
    use_fake_llm.generate_response = ("On se voit demain ?", "cli-session-1")
    conversation_id = _conversation_id(client.post("/chat/new", follow_redirects=False).headers["location"])

    assert 'class="conversation waiting"' in client.get("/chat").text

    add_message(conversation_id, "user", "Oui !")

    assert 'class="conversation waiting"' not in client.get("/chat").text


def test__chat_thread_shows_the_day_and_time_of_messages(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    make_persona(name="Camille")
    make_user()
    login(client)
    use_fake_llm.generate_response = ("Salut !", "cli-session-1")
    conversation_id = _conversation_id(client.post("/chat/new", follow_redirects=False).headers["location"])

    thread = client.get(f"/chat/{conversation_id}/thread").text

    assert '<div class="day-separator" role="separator"><span>Today</span></div>' in thread
    assert '<div class="meta assistant">' in thread


def _kana_answer(system_prompt: str, user_prompt: str) -> _PiecesHelp:
    return _PiecesHelp(
        pieces=[
            _PieceHelp(number=1, parts=[_Part(text="音楽", reading="おんがく")]),
            _PieceHelp(number=2, parts=[_Part(text="好", reading="す")]),
        ]
    )


def test__japanese_messages_get_the_pairs_default_reading_help(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    make_persona(target_lang="jpn")
    make_user(target_lang="jpn")
    make_japanese_help_options()
    login(client)
    use_fake_llm.generate_response = ("音楽、好き?", "cli-session-1")
    use_fake_llm.judge_responses[_PiecesHelp] = _kana_answer
    location = client.post("/chat/new", follow_redirects=False).headers["location"]

    page = client.get(location)

    assert "<ruby>音楽<rt>おんがく</rt></ruby>、<ruby>好<rt>す</rt></ruby>き?" in page.text
    assert 'data-readings="pending"' not in page.text
    [(system_prompt, user_prompt)] = use_fake_llm.judge_calls_for(_PiecesHelp)
    assert "Kana help" in system_prompt
    assert "1. 音楽" in user_prompt and "2. 好" in user_prompt


def test__switching_reading_help_fills_it_in_for_messages_already_there(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    make_persona(target_lang="jpn")
    user = make_user(target_lang="jpn")
    make_japanese_help_options()
    login(client)
    use_fake_llm.generate_response = ("音楽、好き?", "cli-session-1")
    use_fake_llm.judge_responses[_PiecesHelp] = _kana_answer
    location = client.post("/chat/new", follow_redirects=False).headers["location"]

    set_reading_help(user.id, "romaji")
    use_fake_llm.judge_responses[_PiecesHelp] = _PiecesHelp(
        pieces=[_PieceHelp(number=1, parts=[_Part(text="音楽", reading="ongaku")]), _PieceHelp(number=2, parts=[])]
    )
    page = client.get(location)

    assert "<ruby>音楽<rt>ongaku</rt></ruby>" in page.text
    assert "おんがく" not in page.text
    _, romaji_prompt = use_fake_llm.judge_calls_for(_PiecesHelp)[-1]
    assert "1. 音楽" in romaji_prompt and "2. 好き" in romaji_prompt  # words, not just kanji

    set_reading_help(user.id, "off")
    assert "<ruby>" not in client.get(location).text


def test__inline_help_shows_the_marked_text_in_place(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    make_persona(target_lang="rus")
    make_user(target_lang="rus")
    save_help_options("eng", "rus", [make_help_option("stress", display="inline", is_default=True)])
    login(client)
    use_fake_llm.generate_response = ("Молоко есть?", "cli-session-1")
    use_fake_llm.judge_responses[_PiecesHelp] = _PiecesHelp(
        pieces=[
            _PieceHelp(number=1, parts=[_Part(text="Молоко", reading="Молоко\u0301")]),
            _PieceHelp(number=2, parts=[_Part(text="есть", reading="е\u0301сть")]),
        ]
    )
    location = client.post("/chat/new", follow_redirects=False).headers["location"]

    page = client.get(location)

    assert "Молоко\u0301 е\u0301сть?" in page.text
    assert "<ruby>" not in page.text


def test__no_reading_help_is_asked_for_when_the_pair_has_none(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    make_persona()
    make_user()
    save_help_options("eng", "fra", [])
    login(client)

    client.get(client.post("/chat/new", follow_redirects=False).headers["location"])

    assert use_fake_llm.judge_calls_for(_PiecesHelp) == []


def test__reading_help_options_are_generated_for_a_new_pair_on_first_need(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    make_persona(target_lang="jpn")
    make_user(target_lang="jpn")
    login(client)
    use_fake_llm.judge_responses[_GeneratedOptions] = _GeneratedOptions(
        options=[
            _GeneratedOption(key="kana", label="Kana over kanji", instructions="Hiragana.", applies_to="logographs")
        ],
        default_key="kana",
    )
    use_fake_llm.generate_response = ("音楽", "cli-session-1")
    use_fake_llm.judge_responses[_PiecesHelp] = _PiecesHelp(
        pieces=[_PieceHelp(number=1, parts=[_Part(text="音楽", reading="おんがく")])]
    )

    page = client.get(client.post("/chat/new", follow_redirects=False).headers["location"])

    assert "<ruby>音楽<rt>おんがく</rt></ruby>" in page.text
    [(system_prompt, _)] = use_fake_llm.judge_calls_for(_GeneratedOptions)
    assert "native English speaker is learning Japanese" in system_prompt


def test__the_thread_carries_the_current_subject_for_the_header(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    make_persona()
    make_user()
    login(client)
    conversation_id = _conversation_id(client.post("/chat/new", follow_redirects=False).headers["location"])
    use_fake_llm.judge_responses[TurnJudgement] = TurnJudgement(topic="history")

    client.post(
        f"/chat/{conversation_id}/message", data={"text": "parlons d'histoire"}, headers={"X-Requested-With": "fetch"}
    )

    assert 'data-topic="history"' in client.get(f"/chat/{conversation_id}/thread").text


def test__deleting_a_conversation_asks_first_then_removes_it_and_keeps_progress(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    user = make_user()
    camille = make_persona(name="Camille")
    milestone = make_milestone()
    item = make_item(milestone)
    conversation = create_conversation(user.id, camille.id, "travel", [item.id])
    add_message(conversation.id, "assistant", "Bonjour !")
    upsert_state(
        UserItemState(
            user_id=user.id, item_id=item.id, fsrs_card_json="{}", reps=1, lapses=0, last_reviewed_at=None,
            due_at="2030-01-01T00:00:00+00:00",
        )
    )  # fmt: skip
    upsert_memory(user.id, camille.id, "lives in Lyon", last_summarized_message_id=0)
    login(client)

    assert f'href="/chat/{conversation.id}/delete"' in client.get(f"/chat/{conversation.id}").text
    confirm = client.get(f"/chat/{conversation.id}/delete")
    assert "Delete your conversation with Camille?" in confirm.text
    assert 'name="forget"' in confirm.text

    response = client.post(f"/chat/{conversation.id}/delete", follow_redirects=False)

    assert response.headers["location"] == "/chat"
    assert get_conversation(conversation.id) is None
    assert "Bonjour !" not in client.get("/chat").text
    assert get_state(user.id, item.id) is not None
    assert get_memory(user.id, camille.id).summary == "lives in Lyon"


def test__deleting_a_conversation_can_make_the_persona_forget_the_learner(client: TestClient) -> None:
    user = make_user()
    camille = make_persona(name="Camille")
    conversation = create_conversation(user.id, camille.id, "travel", [])
    upsert_memory(user.id, camille.id, "lives in Lyon", last_summarized_message_id=0)
    login(client)

    client.post(f"/chat/{conversation.id}/delete", data={"forget": "true"})

    assert get_conversation(conversation.id) is None
    assert get_memory(user.id, camille.id).summary == ""


def test__someone_elses_conversation_cant_be_deleted(client: TestClient) -> None:
    other = make_user(username="bob")
    conversation = create_conversation(other.id, make_persona().id, "travel", [])
    make_user()
    login(client)

    assert client.get(f"/chat/{conversation.id}/delete", follow_redirects=False).headers["location"] == "/chat"
    client.post(f"/chat/{conversation.id}/delete", data={"forget": "true"})

    assert get_conversation(conversation.id) is not None


def test__asking_the_teacher_after_deleting_their_thread_starts_a_new_one(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    make_persona()
    make_persona(name="Sensei", is_beginner_teacher=True)
    make_user()
    login(client)
    first = _conversation_id(client.post("/chat/teacher", follow_redirects=False).headers["location"])

    client.post(f"/chat/{first}/delete")
    second = _conversation_id(client.post("/chat/teacher", follow_redirects=False).headers["location"])

    assert second != first and get_conversation(second) is not None


def test__a_new_conversation_goes_to_someone_not_met_yet(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    user = make_user()
    camille = make_persona(name="Camille")
    make_persona(name="Hugo")
    add_message(create_conversation(user.id, camille.id, "travel", []).id, "user", "Salut Camille")
    login(client)

    page = client.get(client.post("/chat/new", follow_redirects=False).headers["location"])

    assert "Hugo" in page.text


def test__once_everyone_is_met_a_new_conversation_picks_a_thread_back_up(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    user = make_user()
    camille = make_persona(name="Camille")
    thread = create_conversation(user.id, camille.id, "travel", [])
    add_message(thread.id, "assistant", "Tu pars où cet été ?")
    add_message(thread.id, "user", "En Bretagne !")
    upsert_memory(user.id, camille.id, "Going to Brittany.", last_summarized_message_id=10**6)
    use_fake_llm.generate_response = ("Re ! Alors, la Bretagne, c'est réservé ?", "cli-session-2")
    login(client)

    location = client.post("/chat/new", follow_redirects=False).headers["location"]

    assert location == f"/chat/{thread.id}"
    assert [m.text for m in get_messages(thread.id)][-1] == "Re ! Alors, la Bretagne, c'est réservé ?"
    _, session_id, kickoff = use_fake_llm.generate_calls[0]
    assert session_id is None  # a fresh session...
    assert "En Bretagne !" in kickoff and "has come back to talk with you" in kickoff  # ...that knows the thread
    resumed = get_conversation(thread.id)
    assert resumed is not None and resumed.claude_session_id == "cli-session-2"
