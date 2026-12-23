from __future__ import annotations

import pytest

from app.config import settings
from app.db.models import UserSettings
from app.db.users import (
    add_user_pair,
    claim_daily_reminder,
    create_user,
    get_interests,
    get_user_by_id,
    get_user_by_username,
    get_user_for_pair,
    list_all_users,
    list_user_pairs,
    set_interests,
    set_last_proactive_sent_at,
    switch_pair,
    update_user_settings,
)


def test__create_user_roundtrip() -> None:
    user = create_user("alice", "hashed-pw", "Alice", "eng", "fra")

    assert user.id is not None
    assert user.username == "alice"
    assert user.password_hash == "hashed-pw"
    assert user.target_lang == "fra"
    assert user.proficiency == "beginner"


def test__create_user_stores_the_level() -> None:
    user = create_user("bob", "hashed-pw", "Bob", "eng", "fra", proficiency="complete_beginner")

    assert user.proficiency == "complete_beginner"


def test__get_user_by_username_found_and_missing() -> None:
    created = create_user("carla", "hashed-pw", "Carla", "eng", "fra")

    assert get_user_by_username("carla") == created
    assert get_user_by_username("nobody") is None


def test__get_user_by_id_found_and_missing() -> None:
    created = create_user("dana", "hashed-pw", "Dana", "eng", "fra")

    assert get_user_by_id(created.id) == created
    assert get_user_by_id(999) is None


def test__set_interests_replaces_previous_set() -> None:
    user = create_user("erin", "hashed-pw", "Erin", "eng", "fra")
    set_interests(user.id, {"hiking": 2.0, "cooking": 1.0})

    set_interests(user.id, {"chess": 3.0})

    assert get_interests(user.id) == {"chess": 3.0}


def test__get_interests_seeded_with_defaults_for_new_user() -> None:
    user = create_user("finn", "hashed-pw", "Finn", "eng", "fra")

    assert get_interests(user.id) == {"travel": 1.0, "food": 1.0, "movies": 1.0, "music": 1.0, "daily life": 1.0}


def test__create_user_email_defaults_to_none_and_can_be_set() -> None:
    without_email = create_user("gus", "hashed-pw", "Gus", "eng", "fra")
    with_email = create_user("holly", "hashed-pw", "Holly", "eng", "fra", email="holly@example.com")

    assert without_email.email is None
    assert with_email.email == "holly@example.com"


def test__list_all_users_includes_everyone() -> None:
    create_user("ida", "hashed-pw", "Ida", "eng", "fra")
    create_user("jack", "hashed-pw", "Jack", "eng", "fra")

    usernames = {u.username for u in list_all_users()}

    assert {"ida", "jack"} <= usernames


def test__set_last_proactive_sent_at_roundtrip() -> None:
    user = create_user("kim", "hashed-pw", "Kim", "eng", "fra")
    assert user.last_proactive_sent_at is None

    set_last_proactive_sent_at(user.id, "2026-01-01T00:00:00Z")

    assert get_user_by_id(user.id).last_proactive_sent_at == "2026-01-01T00:00:00Z"  # type: ignore[union-attr]


def test__new_users_get_default_reading_help_and_a_noon_reminder_in_the_server_timezone() -> None:
    user = create_user("kim", "hashed-pw", "Kim", "eng", "jpn")

    assert user.reading_help is None and user.reminder_enabled
    assert (user.reminder_time, user.timezone, user.last_reminder_on) == (
        "12:00",
        settings.resolved_default_timezone,
        None,
    )


def test__update_user_settings_saves_every_field_and_can_mark_todays_reminder_done() -> None:
    user = create_user("kim", "hashed-pw", "Kim", "eng", "jpn")
    changes = UserSettings(
        display_name="Kimmy",
        email="kim@example.com",
        reminder_enabled=False,
        reminder_time="08:30",
        timezone="Asia/Tokyo",
        reading_help="off",
        proficiency="beginner",
    )

    update_user_settings(user.id, changes)
    saved = get_user_by_id(user.id)
    assert saved is not None
    assert (saved.display_name, saved.email, saved.reminder_enabled) == ("Kimmy", "kim@example.com", False)
    assert (saved.reminder_time, saved.timezone, saved.reading_help) == ("08:30", "Asia/Tokyo", "off")
    assert saved.last_reminder_on is None

    update_user_settings(user.id, changes, skip_reminder_on="2026-12-04")
    assert get_user_by_id(user.id).last_reminder_on == "2026-12-04"  # type: ignore[union-attr]


def test__claim_daily_reminder_succeeds_once_per_local_date() -> None:
    user = create_user("kim", "hashed-pw", "Kim", "eng", "jpn")

    assert claim_daily_reminder(user.id, "2026-12-04")
    assert not claim_daily_reminder(user.id, "2026-12-04")
    assert claim_daily_reminder(user.id, "2026-12-05")


def _settings(reading_help: str | None) -> UserSettings:
    return UserSettings(
        display_name="Kim",
        email=None,
        reminder_enabled=True,
        reminder_time="12:00",
        timezone="UTC",
        reading_help=reading_help,
        proficiency="beginner",
    )


def test__a_new_user_learns_their_signup_pair() -> None:
    user = create_user("kim", "hashed-pw", "Kim", "eng", "jpn", proficiency="complete_beginner")

    [pair] = list_user_pairs(user.id)
    assert (pair.native_lang, pair.target_lang, pair.proficiency, pair.reading_help) == (
        "eng",
        "jpn",
        "complete_beginner",
        None,
    )


def test__add_user_pair_keeps_the_current_one_until_switching() -> None:
    user = create_user("kim", "hashed-pw", "Kim", "fra", "jpn")

    add_user_pair(user.id, "eng", "jpn", proficiency="complete_beginner")

    assert [(p.native_lang, p.target_lang) for p in list_user_pairs(user.id)] == [("fra", "jpn"), ("eng", "jpn")]
    assert get_user_by_id(user.id).native_lang == "fra"  # type: ignore[union-attr]
    switch_pair(user.id, "eng", "jpn")
    switched = get_user_by_id(user.id)
    assert switched is not None
    assert (switched.native_lang, switched.target_lang, switched.proficiency) == ("eng", "jpn", "complete_beginner")


def test__add_user_pair_refuses_one_already_learned() -> None:
    user = create_user("kim", "hashed-pw", "Kim", "eng", "jpn")

    with pytest.raises(ValueError):
        add_user_pair(user.id, "eng", "jpn", proficiency="beginner")


def test__switch_pair_refuses_one_not_learned() -> None:
    user = create_user("kim", "hashed-pw", "Kim", "eng", "jpn")

    with pytest.raises(ValueError):
        switch_pair(user.id, "fra", "jpn")
    current = get_user_by_id(user.id)
    assert current is not None and (current.native_lang, current.target_lang) == ("eng", "jpn")


def test__reading_help_is_saved_for_the_current_pair_only() -> None:
    user = create_user("kim", "hashed-pw", "Kim", "eng", "jpn")
    add_user_pair(user.id, "fra", "jpn", proficiency="beginner")

    update_user_settings(user.id, _settings("romaji"))
    switch_pair(user.id, "fra", "jpn")
    update_user_settings(user.id, _settings("french-spelling"))

    assert get_user_for_pair(user.id, "eng", "jpn").reading_help == "romaji"  # type: ignore[union-attr]
    assert get_user_for_pair(user.id, "fra", "jpn").reading_help == "french-spelling"  # type: ignore[union-attr]


def test__get_user_for_pair_is_none_for_a_pair_not_learned() -> None:
    user = create_user("kim", "hashed-pw", "Kim", "eng", "jpn")

    assert get_user_for_pair(user.id, "fra", "jpn") is None
    assert get_user_for_pair(user.id, "eng", "jpn") == get_user_by_id(user.id)


def test__list_all_users_gives_each_learner_once_as_of_their_current_language() -> None:
    user = create_user("kim", "hashed-pw", "Kim", "eng", "jpn")
    add_user_pair(user.id, "eng", "fra", proficiency="beginner")

    assert [(u.id, u.target_lang) for u in list_all_users()] == [(user.id, "jpn")]
