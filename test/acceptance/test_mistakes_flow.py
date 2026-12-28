from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import app.conversation.replies as replies_module
from app.config import settings
from app.conversation.correction import _Verdict
from app.conversation.mistakes import FoundMistake
from app.db.connection import get_connection
from app.db.mistakes import list_mistakes
from app.db.users import get_user_by_id
from test.conftest import FakeLLMClient, login
from test.factories import make_persona, make_user

_PAIR = ("eng", "fra")
_NEGATION = FoundMistake(
    label="negation: ne ... pas, pas left out",
    category="grammar",
    wrong="je ne cuisine",
    right="je ne cuisine pas",
)


def _fix(tracked_id: int | None = None) -> _Verdict:
    return _Verdict(
        kind="fix",
        corrected="Je ne cuisine pas.",
        explanation="French negation needs both parts: ne ... pas.",
        mistakes=[_NEGATION.model_copy(update={"tracked_id": tracked_id})],
    )


@pytest.fixture(autouse=True)
def _no_retry_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(replies_module, "_RETRY_DELAY_SECONDS", 0)


def _start(client: TestClient, *, teacher: bool = False) -> int:
    make_persona(name="Camille", is_beginner_teacher=teacher)
    make_user()
    login(client)
    location = client.post("/chat/teacher" if teacher else "/chat/new", follow_redirects=False).headers["location"]
    return int(location.rsplit("/", 1)[1])


def _send(client: TestClient, conversation_id: int, text: str) -> str:
    client.post(f"/chat/{conversation_id}/message", data={"text": text}, headers={"X-Requested-With": "fetch"})
    return str(client.get(f"/chat/{conversation_id}/thread").text)


def _last_turn(fake: FakeLLMClient) -> str:
    return fake.generate_calls[-1][2]


def test__a_new_mistake_shapes_the_next_reply_until_the_learner_gets_it_right(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    conversation_id = _start(client)
    use_fake_llm.judge_responses[_Verdict] = _fix()

    _send(client, conversation_id, "je ne cuisine")

    [mistake] = list_mistakes(1, _PAIR)
    assert (mistake.stage, mistake.times_wrong) == ("short", 1)
    turn = _last_turn(use_fake_llm)
    assert "'je ne cuisine' where a native would write 'je ne cuisine pas'" in turn
    assert "genuinely ask whose natural answer needs that same form" in turn
    assert "Don't mention it, quote it or correct them yourself" not in turn  # the focus replaces the bare note

    use_fake_llm.judge_responses[_Verdict] = _Verdict()  # the next message doesn't touch it
    _send(client, conversation_id, "et toi ?")
    assert "haven't got it right since - keep at it" in _last_turn(use_fake_llm)
    _, check = use_fake_llm.judge_calls_for(_Verdict)[-1]
    assert f"id {mistake.id}: negation: ne ... pas" in check  # the corrector checks it again

    use_fake_llm.judge_responses[_Verdict] = _Verdict(kind="praise", explanation="Yes!", right_ids=[mistake.id])
    _send(client, conversation_id, "ma mère ne cuisine pas")
    assert "where a native would write" not in _last_turn(use_fake_llm)
    [mistake] = list_mistakes(1, _PAIR)
    assert (mistake.stage, mistake.times_right) == ("short", 1)


def test__a_repeated_mistake_becomes_long_term_and_comes_back_now_and_then(
    client: TestClient, use_fake_llm: FakeLLMClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    conversation_id = _start(client)
    use_fake_llm.judge_responses[_Verdict] = _fix()
    _send(client, conversation_id, "je ne cuisine")
    [mistake] = list_mistakes(1, _PAIR)
    use_fake_llm.judge_responses[_Verdict] = _fix(tracked_id=mistake.id)
    _send(client, conversation_id, "je ne mange")
    [mistake] = list_mistakes(1, _PAIR)
    assert (mistake.stage, mistake.times_wrong) == ("long", 2)

    use_fake_llm.judge_responses[_Verdict] = _Verdict(right_ids=[mistake.id])
    _send(client, conversation_id, "je ne mange pas")
    # Make it due right away, so only the spacing between practices holds it back.
    with get_connection() as conn:
        conn.execute(
            "UPDATE learner_mistakes SET due_at = ?", ((datetime.now(UTC) - timedelta(minutes=1)).isoformat(),)
        )
    use_fake_llm.judge_responses[_Verdict] = _Verdict()
    habit_turns = []
    for text in ["oui", "bien", "super", "ok", "d'accord", "cool"]:
        _send(client, conversation_id, text)
        habit_turns.append("They keep getting this wrong" in _last_turn(use_fake_llm))
    assert habit_turns.count(True) == 1  # not every time
    # The last reply that worked on a mistake answered "je ne mange": this one comes 4 learner messages later.
    assert settings.mistake_long_term_every == 4 and habit_turns.index(True) == 2


def test__recurring_mistakes_are_part_of_every_personas_picture_of_the_learner(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    conversation_id = _start(client)
    use_fake_llm.judge_responses[_Verdict] = _fix()
    _send(client, conversation_id, "je ne cuisine")
    _send(client, conversation_id, "je ne mange")  # matched by its label, without an id

    make_persona(name="Louis")
    use_fake_llm.judge_responses[_Verdict] = _Verdict()
    client.post("/chat/new", follow_redirects=False)

    system_prompt = use_fake_llm.generate_calls[-1][0]
    assert "Mistakes they keep making" in system_prompt
    assert "'je ne cuisine' instead of 'je ne cuisine pas'" in system_prompt


def test__the_teacher_is_told_the_mistake_and_may_point_it_out(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    conversation_id = _start(client, teacher=True)
    use_fake_llm.judge_responses[_Verdict] = _fix()

    thread = _send(client, conversation_id, "je ne cuisine")

    assert 'class="correction' not in thread
    turn = _last_turn(use_fake_llm)
    assert "Point it out briefly, in English" in turn and "'je ne cuisine pas'" in turn
    assert len(list_mistakes(1, _PAIR)) == 1


def test__strictness_is_relaxed_by_default_and_reaches_the_corrector(
    client: TestClient, use_fake_llm: FakeLLMClient
) -> None:
    conversation_id = _start(client)
    _send(client, conversation_id, "salut")
    relaxed_prompt, _ = use_fake_llm.judge_calls_for(_Verdict)[-1]
    assert "Ignore everything casual texting gets away with" in relaxed_prompt

    page = client.get("/settings").text
    assert 'name="strictness" value="relaxed" checked' in page
    form = {
        "display_name": "Alice",
        "reminder_time": "12:00",
        "timezone": "UTC",
        "proficiency": "beginner",
        "strictness": "strict",
    }
    assert client.post("/settings", data=form, follow_redirects=False).status_code == 303
    assert get_user_by_id(1).strictness == "strict"  # type: ignore[union-attr]

    _send(client, conversation_id, "ca va")
    strict_prompt, _ = use_fake_llm.judge_calls_for(_Verdict)[-1]
    assert "every wrong or missing accent" in strict_prompt


def test__an_unknown_strictness_is_refused(client: TestClient, use_fake_llm: FakeLLMClient) -> None:
    _start(client)
    form = {"display_name": "Alice", "reminder_time": "12:00", "timezone": "UTC", "strictness": "brutal"}

    response = client.post("/settings", data=form, follow_redirects=False)

    assert response.status_code == 400 and "how strict corrections should be" in response.text
