from __future__ import annotations

from typing import Literal, Protocol, TypeVar

from pydantic import BaseModel

ResponseT = TypeVar("ResponseT", bound=BaseModel)
Effort = Literal["low", "medium", "high"]


class LLMError(Exception):
    """A model call failed or returned something unusable - the one exception type callers catch."""


class LLMClient(Protocol):
    def generate(self, system_prompt: str, session_id: str | None, user_message: str) -> tuple[str, str]:
        """Next conversational turn, returning (reply_text, session_id). `system_prompt` only applies
        when starting a session (session_id None); a resumed session keeps the prompt it started with."""
        ...

    def judge(
        self,
        system_prompt: str,
        user_message: str,
        response_model: type[ResponseT],
        *,
        timeout_seconds: int | None = None,
        effort: Effort = "low",
    ) -> ResponseT:
        """One-off structured call, validated against `response_model`. No session continuity."""
        ...
