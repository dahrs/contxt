from __future__ import annotations

import pytest

from app.curriculum.generation import _GeneratedItem, _GeneratedItems, generate_milestone_items
from app.db.skills import list_skill_items
from test.conftest import FakeLLMClient
from test.factories import make_item, make_milestone


def _item(key: str, prerequisite_keys: list[str] | None = None, target_form: str = "salut") -> _GeneratedItem:
    return _GeneratedItem(
        key=key, type="vocab", target_form=target_form, notes=f"{key} notes", prerequisite_keys=prerequisite_keys or []
    )


def test__generate_milestone_items_stores_items_with_their_prerequisites(use_fake_llm: FakeLLMClient) -> None:
    milestone = make_milestone()
    use_fake_llm.judge_responses[_GeneratedItems] = _GeneratedItems(
        items=[_item("one", target_form=" un "), _item("two", ["one"], "deux")]
    )

    assert generate_milestone_items("eng", "fra", milestone) == 2

    one, two = list_skill_items("eng", "fra")
    assert (one.target_form, one.notes, one.milestone_id) == ("un", "one notes", milestone.id)
    assert two.prerequisite_ids == [one.id]


def test__generate_milestone_items_skips_a_milestone_that_already_has_content(use_fake_llm: FakeLLMClient) -> None:
    milestone = make_milestone()
    make_item(milestone)

    assert generate_milestone_items("eng", "fra", milestone) == 0
    assert use_fake_llm.judge_calls == []


def test__generation_prompt_targets_immersion_and_the_language_pair(use_fake_llm: FakeLLMClient) -> None:
    milestone = make_milestone("Ordering food", cefr_level="A2")
    use_fake_llm.judge_responses[_GeneratedItems] = _GeneratedItems(items=[_item("one")])

    generate_milestone_items("fra", "jpn", milestone)

    system_prompt, _ = use_fake_llm.judge_calls_for(_GeneratedItems)[0]
    assert "Learners of Japanese" in system_prompt
    assert "native French speaker" in system_prompt
    assert "CEFR A2" in system_prompt
    assert "Ordering food" in system_prompt
    assert "target_form: Japanese only" in system_prompt
    assert "plain English sentences" in system_prompt
    assert "never explain grammar" in system_prompt


@pytest.mark.parametrize(
    "items",
    [
        [],
        [_item("one"), _item("one")],
        [_item("two", ["one"]), _item("one")],
        [_item("one", target_form="  ")],
    ],
    ids=["empty", "duplicate-keys", "prerequisite-out-of-order", "blank-target-form"],
)
def test__generate_milestone_items_rejects_a_malformed_batch_without_storing_anything(
    use_fake_llm: FakeLLMClient, items: list[_GeneratedItem]
) -> None:
    use_fake_llm.judge_responses[_GeneratedItems] = _GeneratedItems(items=items)

    with pytest.raises(ValueError):
        generate_milestone_items("eng", "fra", make_milestone())

    assert list_skill_items("eng", "fra") == []
