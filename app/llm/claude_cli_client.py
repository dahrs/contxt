from __future__ import annotations

import json
import subprocess
from typing import Any

from pydantic import ValidationError

from app.config import Effort, settings
from app.llm.client import LLMError, ResponseT

# No tools at all: a chat user must never be able to steer a persona into reading files (the repo
# holds .env), and the built-in tool definitions would otherwise add ~26k input tokens to every call.
_ISOLATION_ARGS = ["--tools", "", "--restricted", "--strict-mcp-config"]


class ClaudeCliError(LLMError):
    """The `claude` CLI subprocess failed or returned an unusable result."""


def _run(model: str, args: list[str], stdin_text: str, timeout_seconds: int) -> dict[str, Any]:
    """Runs `claude -p` with the prompt on stdin (keeps long prompts out of argv) and returns its JSON result."""
    command = [
        settings.claude_cli_path,
        "-p",
        "--output-format",
        "json",
        "--model",
        model,
        *_ISOLATION_ARGS,
        *args,
    ]
    try:
        completed = subprocess.run(
            command, input=stdin_text, capture_output=True, text=True, timeout=timeout_seconds, check=False
        )
    except subprocess.TimeoutExpired as exc:
        raise ClaudeCliError(f"claude CLI call timed out after {timeout_seconds}s") from exc
    except OSError as exc:
        raise ClaudeCliError(f"could not run the claude CLI at {settings.claude_cli_path!r}: {exc}") from exc

    try:
        payload: dict[str, Any] = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise ClaudeCliError(
            f"claude CLI exited {completed.returncode} without a JSON result; "
            f"stdout={completed.stdout[:300]!r} stderr={completed.stderr[:300]!r}"
        ) from exc
    if payload.get("is_error") or completed.returncode != 0:
        raise ClaudeCliError(
            f"claude CLI exited {completed.returncode} with an error result: {payload.get('result')!r}"
        )
    return payload


class ClaudeCliClient:
    """LLMClient backed by the locally authenticated `claude` CLI (the owner's subscription, no API key)."""

    def generate(
        self,
        system_prompt: str,
        session_id: str | None,
        user_message: str,
        *,
        model: str | None = None,
        effort: Effort | None = None,
    ) -> tuple[str, str]:
        args = ["--system-prompt", system_prompt] if session_id is None else ["--resume", session_id]
        args += ["--effort", effort or settings.claude_chat_effort]
        payload = _run(model or settings.claude_chat_model, args, user_message, settings.claude_timeout_seconds)
        text = payload.get("result")
        new_session_id = payload.get("session_id")
        if not isinstance(text, str) or not text.strip() or not isinstance(new_session_id, str):
            raise ClaudeCliError(f"claude CLI returned no usable reply: result={text!r} session_id={new_session_id!r}")
        return text.strip(), new_session_id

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
        args = [
            "--system-prompt",
            system_prompt,
            "--json-schema",
            json.dumps(response_model.model_json_schema()),
            "--no-session-persistence",
            "--effort",
            effort or settings.claude_judge_effort,
        ]
        payload = _run(
            model or settings.claude_judge_model, args, user_message, timeout_seconds or settings.claude_timeout_seconds
        )
        try:
            return response_model.model_validate(payload.get("structured_output"))
        except ValidationError as exc:
            raise ClaudeCliError(f"structured output did not match {response_model.__name__}: {exc}") from exc
