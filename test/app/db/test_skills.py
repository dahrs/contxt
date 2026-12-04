from __future__ import annotations

from app.db.skills import create_skill_item, get_skill_item, get_skill_items, has_milestone_items, list_skill_items
from test.factories import make_item, make_milestone


def test__create_skill_item_roundtrip() -> None:
    milestone = make_milestone()

    item = create_skill_item("vocab", "eng", "fra", milestone.id, "bonjour", "hello")

    assert item.type == "vocab"
    assert (item.native_lang, item.target_lang) == ("eng", "fra")
    assert item.target_form == "bonjour"
    assert item.notes == "hello"
    assert item.milestone_id == milestone.id
    assert item.prerequisite_ids == []
    assert get_skill_item(item.id) == item


def test__create_skill_item_with_prerequisites() -> None:
    milestone = make_milestone()
    greet = make_item(milestone, "bonjour")

    farewell = make_item(milestone, "au revoir", prerequisite_ids=[greet.id])

    assert farewell.prerequisite_ids == [greet.id]


def test__get_skill_item_missing_returns_none() -> None:
    assert get_skill_item(999) is None


def test__get_skill_items_keeps_order_and_skips_missing_ids() -> None:
    milestone = make_milestone()
    first = make_item(milestone, "bonjour")
    second = make_item(milestone, "merci")

    assert [i.id for i in get_skill_items([second.id, 999, first.id])] == [second.id, first.id]


def test__list_skill_items_filters_by_native_and_target_lang() -> None:
    milestone = make_milestone()
    make_item(milestone, "bonjour", native_lang="eng", target_lang="fra")
    make_item(milestone, "hola", native_lang="eng", target_lang="spa")
    make_item(milestone, "bonjour", native_lang="deu", target_lang="fra")

    assert [i.target_form for i in list_skill_items("eng", "fra")] == ["bonjour"]


def test__has_milestone_items_is_scoped_to_pair_and_milestone() -> None:
    greetings = make_milestone("Greetings")
    shopping = make_milestone("Shopping")
    make_item(greetings, native_lang="eng", target_lang="fra")

    assert has_milestone_items("eng", "fra", greetings.id)
    assert not has_milestone_items("eng", "fra", shopping.id)
    assert not has_milestone_items("spa", "fra", greetings.id)
