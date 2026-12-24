from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import app.conversation.replies as replies_module
from app.config import settings
from app.db.conversations import get_messages
from app.db.personas import get_persona
from app.images.avatars import _AvatarScene
from test.conftest import FakeLLMClient, login
from test.factories import make_persona, make_user
from test.images_support import enable_images


@pytest.fixture(autouse=True)
def _no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(replies_module, "_RETRY_DELAY_SECONDS", 0)


def _new_conversation(client: TestClient) -> int:
    location = client.post("/chat/new", follow_redirects=False).headers["location"]
    return int(location.rsplit("/", 1)[1])


def _send(client: TestClient, conversation_id: int, text: str = "Salut !") -> None:
    client.post(f"/chat/{conversation_id}/message", data={"text": text}, headers={"X-Requested-With": "fetch"})


def test__a_persona_can_send_a_photo_that_shows_up_in_the_thread(
    client: TestClient, use_fake_llm: FakeLLMClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    images = enable_images(monkeypatch)
    use_fake_llm.judge_responses[_AvatarScene] = _AvatarScene(scene="A cat.")
    make_persona(name="Camille")
    make_user()
    login(client)
    conversation_id = _new_conversation(client)
    use_fake_llm.generate_response = ("Regarde mon petit-déj !\n[photo: a croissant and a coffee]", "session-1")

    _send(client, conversation_id)

    assert "[photo: a short description in English" in use_fake_llm.generate_calls[-1][2]  # offered
    reply = get_messages(conversation_id)[-1]
    assert reply.text == "Regarde mon petit-déj !"
    assert reply.photo is not None and reply.photo.status == "ready"
    assert any("a croissant and a coffee" in prompt for prompt, _ in images.calls)
    thread = client.get(f"/chat/{conversation_id}/thread").text
    assert f'src="/images/chat/{reply.id}"' in thread
    image = client.get(f"/images/chat/{reply.id}")
    assert (image.status_code, image.headers["content-type"]) == (200, "image/png")


def test__a_photo_is_only_shown_to_the_learner_it_was_sent_to(
    client: TestClient, use_fake_llm: FakeLLMClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable_images(monkeypatch)
    use_fake_llm.judge_responses[_AvatarScene] = _AvatarScene(scene="A cat.")
    make_persona(name="Camille")
    make_user()
    make_user(username="bob", display_name="Bob")
    login(client)
    conversation_id = _new_conversation(client)
    use_fake_llm.generate_response = ("Regarde !\n[photo: my cat]", "session-1")
    _send(client, conversation_id)
    photo_id = get_messages(conversation_id)[-1].id
    client.post("/logout")

    login(client, "bob")

    assert client.get(f"/images/chat/{photo_id}").status_code == 404


def test__without_images_no_photo_is_offered_and_a_stray_marker_is_dropped(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    make_persona(name="Camille")
    make_user()
    login(client)
    conversation_id = _new_conversation(client)
    use_fake_llm.generate_response = ("Coucou !\n[photo: my cat]", "session-1")

    _send(client, conversation_id)

    assert "[photo:" not in use_fake_llm.generate_calls[-1][2]
    reply = get_messages(conversation_id)[-1]
    assert (reply.text, reply.photo) == ("Coucou !", None)


def test__a_persona_gets_its_avatar_and_shows_it_instead_of_initials(
    client: TestClient, use_fake_llm: FakeLLMClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable_images(monkeypatch)
    use_fake_llm.judge_responses[_AvatarScene] = _AvatarScene(scene="A selfie in a park.")
    persona = make_persona(name="Camille")
    make_user()
    login(client)
    conversation_id = _new_conversation(client)

    client.get(f"/chat/{conversation_id}")  # the first view starts making it

    assert get_persona(persona.id).avatar_file is not None  # type: ignore[union-attr]
    assert f'src="/images/persona/{persona.id}"' in client.get(f"/chat/{conversation_id}").text
    assert client.get(f"/images/persona/{persona.id}").status_code == 200


def test__deleting_a_conversation_deletes_its_photos(
    client: TestClient, use_fake_llm: FakeLLMClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    enable_images(monkeypatch)
    use_fake_llm.judge_responses[_AvatarScene] = _AvatarScene(scene="A cat.")
    make_persona(name="Camille")
    make_user()
    login(client)
    conversation_id = _new_conversation(client)
    use_fake_llm.generate_response = ("Regarde !\n[photo: my cat]", "session-1")
    _send(client, conversation_id)
    photo = get_messages(conversation_id)[-1].photo
    assert photo is not None and photo.file is not None
    assert (settings.images_dir / photo.file).is_file()

    client.post(f"/chat/{conversation_id}/delete")

    assert not (settings.images_dir / photo.file).exists()


def test__asking_for_a_photo_offers_one_even_right_after_another(
    client: TestClient, use_fake_llm: FakeLLMClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.conversation.signals import TurnJudgement

    enable_images(monkeypatch)
    use_fake_llm.judge_responses[_AvatarScene] = _AvatarScene(scene="A cat.")
    make_persona(name="Camille")
    make_user()
    login(client)
    conversation_id = _new_conversation(client)
    use_fake_llm.generate_response = ("Regarde !\n[photo: my cat]", "session-1")
    _send(client, conversation_id)
    use_fake_llm.generate_response = ("Trop mignon, non ?", "session-1")
    _send(client, conversation_id, "Elle est jolie !")
    assert "[photo:" not in use_fake_llm.generate_calls[-1][2]  # too soon after the last one

    use_fake_llm.judge_responses[TurnJudgement] = TurnJudgement(asks_for_photo=True)
    _send(client, conversation_id, "Envoie une photo de ton jardin !")

    assert "They've asked you for a photo" in use_fake_llm.generate_calls[-1][2]
