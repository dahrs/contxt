from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError

from app.config import Effort, settings
from app.db.connection import init_db
from app.llm.client import ResponseT
from app.main import app


@pytest.fixture(autouse=True, scope="session")
def _test_log_dir(tmp_path_factory: pytest.TempPathFactory) -> None:
    settings.log_dir = tmp_path_factory.mktemp("logs")


@pytest.fixture(autouse=True, scope="session")
def _no_reminder_loop() -> None:
    """Tests call send_due_reminders directly; a real minute-by-minute loop would never return here."""
    settings.reminder_loop_enabled = False


@pytest.fixture(autouse=True)
def _no_real_images(monkeypatch: pytest.MonkeyPatch) -> None:
    """Images off and no API key, whatever .env says; a test that reaches Gemini anyway fails loudly
    (test.images_support.enable_images switches images on with a fake)."""
    monkeypatch.setattr(settings, "images_enabled", False)
    monkeypatch.setattr(settings, "gemini_api_key", "")

    def _forbidden(*args: object, **kwargs: object) -> bytes:
        raise AssertionError("unexpected real image generation - use test.images_support.enable_images")

    import app.images.avatars as avatars_module
    import app.images.photos as photos_module

    monkeypatch.setattr(avatars_module, "generate_image", _forbidden)
    monkeypatch.setattr(photos_module, "generate_image", _forbidden)


@pytest.fixture(autouse=True)
def tmp_sqlite_db(tmp_path: Path) -> None:
    """Every test gets its own fresh sqlite file - real DB I/O, not mocks."""
    settings.data_dir = tmp_path
    init_db()


class _ImmediateThread:
    """Stands in for threading.Thread: runs the target on .start(), so background jobs are deterministic."""

    def __init__(self, target: Callable[[], None], name: str | None = None, daemon: bool | None = None) -> None:
        self._target = target

    def start(self) -> None:
        self._target()

    def join(self, timeout: float | None = None) -> None:
        pass  # already ran in start()


@pytest.fixture(autouse=True)
def synchronous_background_threads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(threading, "Thread", _ImmediateThread)


class _NoLLMClient:
    """Default for every test: a code path that reaches a real model call without use_fake_llm fails
    loudly instead of shelling out to the real `claude` CLI."""

    def generate(self, *args: object, **kwargs: object) -> tuple[str, str]:
        raise AssertionError("unexpected LLM generate() call - use the use_fake_llm fixture")

    def judge(self, *args: object, **kwargs: object) -> Any:
        raise AssertionError("unexpected LLM judge() call - use the use_fake_llm fixture")


@pytest.fixture(autouse=True)
def _forbid_real_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.llm as llm_module

    monkeypatch.setattr(llm_module, "_client", _NoLLMClient())


JudgeResponse = BaseModel | Callable[[str, str], BaseModel] | Exception


class FakeLLMClient:
    """Stands in for ClaudeCliClient. `generate_response` is returned by generate() (or raised, if an
    exception). judge() answers from `judge_responses`, keyed by response model; a model with no entry
    gets its all-defaults instance (e.g. "no outcomes", "no problems"), and a test that needs anything
    else must configure it - so a test never passes by accident on a response meant for another call."""

    def __init__(self) -> None:
        self.generate_response: tuple[str, str] | Exception = ("a reply", "session-1")
        self.judge_responses: dict[type[BaseModel], JudgeResponse] = {}
        self.generate_calls: list[tuple[str, str | None, str]] = []
        self.judge_calls: list[tuple[str, str, type[BaseModel]]] = []
        # (response model name, model, effort) for every judge() call, to check what a call asks for.
        self.judge_settings: list[tuple[str, str | None, Effort | None]] = []

    def generate(
        self,
        system_prompt: str,
        session_id: str | None,
        user_message: str,
        *,
        model: str | None = None,
        effort: Effort | None = None,
    ) -> tuple[str, str]:
        self.generate_calls.append((system_prompt, session_id, user_message))
        if isinstance(self.generate_response, Exception):
            raise self.generate_response
        return self.generate_response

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
        self.judge_calls.append((system_prompt, user_message, response_model))
        self.judge_settings.append((response_model.__name__, model, effort))
        configured = self.judge_responses.get(response_model)
        if isinstance(configured, Exception):
            raise configured
        if callable(configured) and not isinstance(configured, BaseModel):
            return cast(ResponseT, configured(system_prompt, user_message))
        if configured is not None:
            return cast(ResponseT, configured)
        try:
            return response_model.model_validate({})
        except ValidationError as exc:
            raise AssertionError(f"test must configure judge_responses[{response_model.__name__}]") from exc

    def judge_calls_for(self, response_model: type[BaseModel]) -> list[tuple[str, str]]:
        return [(system, user) for system, user, model in self.judge_calls if model is response_model]


@pytest.fixture
def fake_llm() -> FakeLLMClient:
    return FakeLLMClient()


@pytest.fixture
def use_fake_llm(monkeypatch: pytest.MonkeyPatch, fake_llm: FakeLLMClient) -> FakeLLMClient:
    """Swaps the app-wide LLM client, so every get_llm_client() caller gets the fake."""
    import app.llm as llm_module

    monkeypatch.setattr(llm_module, "_client", fake_llm)
    return fake_llm


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def login(client: TestClient, username: str = "alice", password: str = "testpass") -> None:
    response = client.post("/login", data={"username": username, "password": password}, follow_redirects=False)
    assert response.status_code == 303, response.text


def as_any(value: object) -> Any:
    return value
