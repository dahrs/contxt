from __future__ import annotations

import pytest

from app.config import settings
from app.db.conversations import add_message, create_conversation, get_conversation
from app.db.personas import set_persona_avatar
from app.db.photos import create_message_photo, get_message_photo
from app.images.client import ImageError
from app.images.photos import make_photo, photo_welcome, request_photos, split_photo
from app.images.prompts import STYLE
from app.images.storage import save_image
from test.factories import make_persona, make_user
from test.images_support import enable_images


def test__split_photo_takes_the_marker_out_of_the_message() -> None:
    assert split_photo("Regarde ma baguette !\n[photo: a fresh baguette on a café table]") == (
        "Regarde ma baguette !",
        "a fresh baguette on a café table",
    )


def test__split_photo_keeps_only_the_first_photo_and_handles_any_case() -> None:
    text, photo = split_photo("[Photo: my cat] Voilà ! [photo:  my dog ]")

    assert (text, photo) == ("Voilà !", "my cat")


def test__split_photo_leaves_a_message_without_a_marker_alone() -> None:
    assert split_photo("Salut [toi] !") == ("Salut [toi] !", None)
    assert split_photo("Salut [photo: ] !")[1] is None  # an empty description isn't a photo


def _conversation() -> tuple[int, int]:
    user = make_user()
    persona = make_persona(name="Camille")
    conversation = create_conversation(user.id, persona.id, "food", [])
    return user.id, conversation.id


def test__photo_welcome_only_when_images_are_on(monkeypatch: pytest.MonkeyPatch) -> None:
    _, conversation_id = _conversation()
    conversation = get_conversation(conversation_id)
    assert conversation is not None
    assert not photo_welcome(conversation)

    enable_images(monkeypatch)

    assert photo_welcome(conversation)


def test__photo_welcome_waits_some_messages_after_the_last_photo(monkeypatch: pytest.MonkeyPatch) -> None:
    enable_images(monkeypatch)
    monkeypatch.setattr(settings, "photo_min_messages_between", 2)
    _, conversation_id = _conversation()
    conversation = get_conversation(conversation_id)
    assert conversation is not None
    create_message_photo(add_message(conversation_id, "assistant", "Regarde !").id, "a cat")

    add_message(conversation_id, "assistant", "Mignon, hein ?")
    assert not photo_welcome(conversation)
    add_message(conversation_id, "assistant", "Et toi ?")
    assert photo_welcome(conversation)


def test__photo_welcome_stops_at_the_daily_cap_across_conversations(monkeypatch: pytest.MonkeyPatch) -> None:
    enable_images(monkeypatch)
    monkeypatch.setattr(settings, "photos_per_user_per_day", 1)
    user_id, conversation_id = _conversation()
    other = create_conversation(user_id, make_persona(name="Lucas").id, "music", [])
    create_message_photo(add_message(other.id, "assistant", "Regarde !").id, "a guitar")

    conversation = get_conversation(conversation_id)
    assert conversation is not None
    assert not photo_welcome(conversation)


def test__make_photo_stores_the_picture_and_marks_it_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    images = enable_images(monkeypatch)
    _, conversation_id = _conversation()
    message = add_message(conversation_id, "assistant", "Regarde !")
    create_message_photo(message.id, "a fresh baguette")

    make_photo(message.id)

    photo = get_message_photo(message.id)
    assert photo is not None and photo.status == "ready" and photo.file is not None
    assert (settings.images_dir / photo.file).is_file()
    assert photo.file.startswith("chats/eng-fra/user-")
    prompt, _ = images.calls[0]
    assert prompt.startswith(STYLE) and "a fresh baguette" in prompt


def test__a_refused_photo_is_marked_failed_and_the_message_goes_without(monkeypatch: pytest.MonkeyPatch) -> None:
    images = enable_images(monkeypatch)
    images.error = ImageError("Gemini returned no image (IMAGE_SAFETY)")
    _, conversation_id = _conversation()
    message = add_message(conversation_id, "assistant", "Regarde !")
    create_message_photo(message.id, "something")

    make_photo(message.id)

    assert get_message_photo(message.id).status == "failed"  # type: ignore[union-attr]


def test__a_selfie_avatar_is_sent_along_to_keep_the_persona_looking_the_same(monkeypatch: pytest.MonkeyPatch) -> None:
    images = enable_images(monkeypatch)
    _, conversation_id = _conversation()
    conversation = get_conversation(conversation_id)
    assert conversation is not None
    save_image("personas/fra/avatar.png", b"png")
    set_persona_avatar(conversation.persona_id, "personas/fra/avatar.png", "selfie")
    message = add_message(conversation_id, "assistant", "Moi à la plage !")
    create_message_photo(message.id, "a selfie at the beach")

    make_photo(message.id)

    prompt, reference = images.calls[0]
    assert reference == settings.images_dir / "personas/fra/avatar.png"
    assert "profile picture" in prompt


def test__request_photos_makes_the_pending_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    enable_images(monkeypatch)
    _, conversation_id = _conversation()
    message = add_message(conversation_id, "assistant", "Regarde !")
    create_message_photo(message.id, "a cat")
    conversation = get_conversation(conversation_id)
    assert conversation is not None

    assert request_photos(conversation) is False  # made at once here: background threads run synchronously

    assert get_message_photo(message.id).status == "ready"  # type: ignore[union-attr]
