"""Google Gemini image generation over its REST API (stdlib only)."""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from app.config import settings
from app.logging import get_logger

log = get_logger(__name__)

_API_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
# The smallest the model makes (it refuses anything under about 0.26 megapixels).
_IMAGE_SIZE = "512x512"


class ImageError(Exception):
    """An image couldn't be made: the request failed, or the model refused or returned no image."""


def generate_image(prompt: str, reference: Path | None = None) -> bytes:
    """The image the model makes from `prompt` (JPEG or PNG bytes). `reference`: an image to keep a
    person looking the same, sent along with the prompt."""
    if not settings.gemini_api_key:
        raise ImageError("no Gemini API key configured (CONTXT_GEMINI_API_KEY)")
    parts: list[dict[str, Any]] = []
    if reference is not None:
        parts.append(
            {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(reference.read_bytes()).decode()}}
        )
    parts.append({"text": prompt})
    body = {
        "contents": [{"parts": parts}],
        "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"imageSize": _IMAGE_SIZE}},
    }
    request = urllib.request.Request(
        _API_URL.format(model=settings.gemini_image_model),
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "x-goog-api-key": settings.gemini_api_key},
    )
    try:
        with urllib.request.urlopen(request, timeout=settings.gemini_timeout_seconds) as response:
            data: dict[str, Any] = json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        raise ImageError(f"Gemini returned HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise ImageError(f"Gemini request failed: {exc}") from exc
    return _image_from(data)


def _image_from(data: dict[str, Any]) -> bytes:
    candidates = data.get("candidates") or []
    if not candidates:
        reason = (data.get("promptFeedback") or {}).get("blockReason", "no candidates")
        raise ImageError(f"Gemini returned no image ({reason})")
    candidate = candidates[0]
    for part in (candidate.get("content") or {}).get("parts") or []:
        inline = part.get("inlineData")
        if inline and inline.get("data"):
            usage = data.get("usageMetadata") or {}
            log.info(
                "image generated (%s tokens out, %s thinking)",
                usage.get("candidatesTokenCount"),
                usage.get("thoughtsTokenCount"),
            )
            return base64.b64decode(inline["data"])
    raise ImageError(f"Gemini returned no image (finish reason {candidate.get('finishReason', 'unknown')})")
