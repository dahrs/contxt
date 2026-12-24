from __future__ import annotations

import pytest

from app.config import settings
from app.db.personas import get_persona
from app.images.avatars import _AvatarScene, make_avatar, request_avatar
from app.images.prompts import STYLE
from test.conftest import FakeLLMClient
from test.factories import make_persona
from test.images_support import enable_images


def test__make_avatar_stores_a_pixel_art_picture_from_claudes_scene(
    monkeypatch: pytest.MonkeyPatch, use_fake_llm: FakeLLMClient
) -> None:
    images = enable_images(monkeypatch)
    use_fake_llm.judge_responses[_AvatarScene] = _AvatarScene(scene="A selfie on a sunny terrace in Lyon.")
    persona = make_persona(name="Camille")

    path = make_avatar(persona, "selfie")

    stored = get_persona(persona.id)
    assert stored is not None
    assert (stored.avatar_file, stored.avatar_kind) == (path, "selfie")
    assert (settings.images_dir / path).is_file()
    prompt, reference = images.calls[0]
    assert prompt.startswith(STYLE)
    assert "A selfie on a sunny terrace in Lyon." in prompt
    assert "looks like this" in prompt  # a picture of them: their looks come along
    assert reference is None


def test__a_random_avatar_doesnt_describe_the_persona(
    monkeypatch: pytest.MonkeyPatch, use_fake_llm: FakeLLMClient
) -> None:
    images = enable_images(monkeypatch)
    use_fake_llm.judge_responses[_AvatarScene] = _AvatarScene(scene="A ginger cat asleep on a windowsill.")

    make_avatar(make_persona(), "random")

    assert "looks like this" not in images.calls[0][0]


def test__request_avatar_does_nothing_while_images_are_off(monkeypatch: pytest.MonkeyPatch) -> None:
    images = enable_images(monkeypatch)
    monkeypatch.setattr(settings, "images_enabled", False)
    persona = make_persona()

    request_avatar(persona)

    assert images.calls == []
    assert get_persona(persona.id).avatar_file is None  # type: ignore[union-attr]
