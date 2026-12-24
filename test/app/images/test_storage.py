from __future__ import annotations

from app.config import settings
from app.images.storage import avatar_path, delete_chat_photos, photo_path, save_image
from test.factories import make_persona


def test__avatar_path_is_by_language_and_persona() -> None:
    persona = make_persona(name="Élodie Martin")

    assert avatar_path(persona) == f"personas/fra/{persona.id}-elodie-martin/avatar.png"


def test__a_name_with_no_latin_letters_still_gets_a_folder() -> None:
    persona = make_persona(target_lang="jpn", name="佐藤 花子")

    assert avatar_path(persona) == f"personas/jpn/{persona.id}-persona/avatar.png"


def test__delete_chat_photos_removes_only_that_threads_photos() -> None:
    persona = make_persona(name="Camille")
    other = make_persona(name="Lucas")
    mine = photo_path(1, "eng", persona, 10)
    kept = photo_path(1, "eng", other, 11)
    save_image(mine, b"x")
    save_image(kept, b"y")

    delete_chat_photos(1, "eng", persona)

    assert not (settings.images_dir / mine).exists()
    assert (settings.images_dir / kept).exists()
