from __future__ import annotations

from typing import Protocol, TypeVar

from pydantic import BaseModel

from app.config import Effort

ResponseT = TypeVar("ResponseT", bound=BaseModel)


class LLMError(Exception):
    """A model call failed or returned something unusable - the one exception type callers catch."""


class LLMClient(Protocol):
    def generate(
        self,
        system_prompt: str,
        session_id: str | None,
        user_message: str,
        *,
        model: str | None = None,
        effort: Effort | None = None,
    ) -> tuple[str, str]:
        """Next conversational turn, returning (reply_text, session_id). `system_prompt` only applies
        when starting a session (session_id None); a resumed session keeps the prompt it started with.
        `model`/`effort` default to the chat settings."""
        ...

    def judge(
        self,
        system_prompt: str,
        user_message: str,
        response_model: type[ResponseT],
        *,
        timeout_seconds: int | None = None,
        model: str | None = None,
        effort: Effort | None = None,
    ) -> ResponseT:
        """One-off structured call, validated against `response_model`. No session continuity.
        `model`/`effort` default to the judge settings."""
        ...
