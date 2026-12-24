"""Helpers for tests touching image generation: images switched on, and a stand-in for Gemini."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image

from app.config import settings


def fake_image_bytes(color: tuple[int, int, int] = (200, 40, 40)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (512, 512), color).save(out, format="JPEG")
    return out.getvalue()


class FakeImageGenerator:
    """Stands in for app.images.client.generate_image: records prompts, returns a plain image (or raises)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Path | None]] = []
        self.error: Exception | None = None

    def __call__(self, prompt: str, reference: Path | None = None) -> bytes:
        self.calls.append((prompt, reference))
        if self.error is not None:
            raise self.error
        return fake_image_bytes()


def enable_images(monkeypatch: pytest.MonkeyPatch) -> FakeImageGenerator:
    """Images on, with a fake key and a fake Gemini wherever the app calls it."""
    import app.images.avatars as avatars_module
    import app.images.photos as photos_module

    monkeypatch.setattr(settings, "images_enabled", True)
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")
    fake = FakeImageGenerator()
    monkeypatch.setattr(avatars_module, "generate_image", fake)
    monkeypatch.setattr(photos_module, "generate_image", fake)
    return fake
