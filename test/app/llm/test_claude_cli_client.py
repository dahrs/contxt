from __future__ import annotations

import json
import subprocess
from typing import Any

import pytest
from pydantic import BaseModel

from app.config import settings
from app.llm.claude_cli_client import ClaudeCliClient, ClaudeCliError
from app.llm.client import LLMError


class _Verdict(BaseModel):
    ok: bool


class _FakeRun:
    def __init__(self, stdout: str, returncode: int = 0, stderr: str = "") -> None:
        self.result = subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)
        self.calls: list[tuple[list[str], str | None]] = []

    def __call__(self, command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((command, kwargs.get("input")))
        return self.result


def _payload(**fields: object) -> str:
    return json.dumps({"is_error": False, "session_id": "session-1", "result": "hello", **fields})


@pytest.fixture
def fake_run(monkeypatch: pytest.MonkeyPatch) -> _FakeRun:
    run = _FakeRun(_payload())
    monkeypatch.setattr("app.llm.claude_cli_client.subprocess.run", run)
    return run


def _flag_value(command: list[str], flag: str) -> str:
    return command[command.index(flag) + 1]


def test__every_call_disables_all_tools_and_mcp(fake_run: _FakeRun) -> None:
    ClaudeCliClient().generate("system", None, "hi")

    command, _ = fake_run.calls[0]
    assert _flag_value(command, "--tools") == ""
    assert "--strict-mcp-config" in command
    assert "--restricted" in command


def test__generate_first_turn_sends_system_prompt_and_message_on_stdin(fake_run: _FakeRun) -> None:
    text, session_id = ClaudeCliClient().generate("be a pirate", None, "hi there")

    command, stdin = fake_run.calls[0]
    assert (text, session_id) == ("hello", "session-1")
    assert _flag_value(command, "--system-prompt") == "be a pirate"
    assert "--resume" not in command
    assert stdin == "hi there"
    assert "hi there" not in command


def test__generate_later_turn_resumes_without_resending_the_system_prompt(fake_run: _FakeRun) -> None:
    ClaudeCliClient().generate("ignored", "session-1", "next")

    command, _ = fake_run.calls[0]
    assert _flag_value(command, "--resume") == "session-1"
    assert "--system-prompt" not in command


def test__judge_requests_and_validates_structured_output_without_persisting_a_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _FakeRun(_payload(structured_output={"ok": True}))
    monkeypatch.setattr("app.llm.claude_cli_client.subprocess.run", run)

    verdict = ClaudeCliClient().judge("system", "message", _Verdict)

    command, _ = run.calls[0]
    assert verdict == _Verdict(ok=True)
    assert json.loads(_flag_value(command, "--json-schema")) == _Verdict.model_json_schema()
    assert "--no-session-persistence" in command


def test__generate_uses_the_chat_model_and_effort_unless_the_call_names_others(
    fake_run: _FakeRun, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "claude_chat_model", "chat-model")
    monkeypatch.setattr(settings, "claude_chat_effort", "low")
    ClaudeCliClient().generate("system", None, "hi")
    ClaudeCliClient().generate("system", None, "hi", model="other-model", effort="high")

    default, chosen = (command for command, _ in fake_run.calls)
    assert (_flag_value(default, "--model"), _flag_value(default, "--effort")) == ("chat-model", "low")
    assert (_flag_value(chosen, "--model"), _flag_value(chosen, "--effort")) == ("other-model", "high")


def test__judge_uses_the_judge_model_and_effort_unless_the_call_names_others(monkeypatch: pytest.MonkeyPatch) -> None:
    run = _FakeRun(_payload(structured_output={"ok": True}))
    monkeypatch.setattr("app.llm.claude_cli_client.subprocess.run", run)
    monkeypatch.setattr(settings, "claude_judge_model", "judge-model")
    monkeypatch.setattr(settings, "claude_judge_effort", "medium")
    ClaudeCliClient().judge("system", "message", _Verdict)
    ClaudeCliClient().judge("system", "message", _Verdict, model="other-model", effort="high")

    default, chosen = (command for command, _ in run.calls)
    assert (_flag_value(default, "--model"), _flag_value(default, "--effort")) == ("judge-model", "medium")
    assert (_flag_value(chosen, "--model"), _flag_value(chosen, "--effort")) == ("other-model", "high")


def test__judge_raises_when_structured_output_does_not_match(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.llm.claude_cli_client.subprocess.run", _FakeRun(_payload(structured_output={"wrong": 1})))

    with pytest.raises(LLMError):
        ClaudeCliClient().judge("system", "message", _Verdict)


def test__error_result_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "app.llm.claude_cli_client.subprocess.run", _FakeRun(_payload(is_error=True, result="rate limited"), 1)
    )

    with pytest.raises(ClaudeCliError, match="rate limited"):
        ClaudeCliClient().generate("system", None, "hi")


def test__non_json_output_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.llm.claude_cli_client.subprocess.run", _FakeRun("not json", 1, "boom"))

    with pytest.raises(ClaudeCliError, match="boom"):
        ClaudeCliClient().generate("system", None, "hi")


def test__empty_reply_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.llm.claude_cli_client.subprocess.run", _FakeRun(_payload(result="   ")))

    with pytest.raises(ClaudeCliError):
        ClaudeCliClient().generate("system", None, "hi")


def test__timeout_raises_an_llm_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def _timeout(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(command, 1)

    monkeypatch.setattr("app.llm.claude_cli_client.subprocess.run", _timeout)

    with pytest.raises(LLMError, match="timed out"):
        ClaudeCliClient().generate("system", None, "hi")


def test__missing_binary_raises_an_llm_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def _missing(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError(2, "No such file or directory", "claude")

    monkeypatch.setattr("app.llm.claude_cli_client.subprocess.run", _missing)

    with pytest.raises(LLMError, match="could not run"):
        ClaudeCliClient().generate("system", None, "hi")
