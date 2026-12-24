from __future__ import annotations

import base64

import pytest

from app.config import settings
from app.images.client import ImageError, _image_from, generate_image


def test__image_from_returns_the_inline_image_bytes() -> None:
    data = {
        "candidates": [
            {
                "content": {
                    "parts": [{"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(b"img").decode()}}]
                }
            }
        ]
    }

    assert _image_from(data) == b"img"


def test__image_from_raises_when_the_prompt_was_blocked() -> None:
    with pytest.raises(ImageError, match="SAFETY"):
        _image_from({"promptFeedback": {"blockReason": "SAFETY"}})


def test__image_from_raises_when_the_answer_has_no_image() -> None:
    with pytest.raises(ImageError, match="IMAGE_SAFETY"):
        _image_from({"candidates": [{"content": {"parts": [{"text": "no"}]}, "finishReason": "IMAGE_SAFETY"}]})


def test__generate_image_without_a_key_raises_before_any_request(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "gemini_api_key", "")

    with pytest.raises(ImageError, match="API key"):
        generate_image("an apple")
