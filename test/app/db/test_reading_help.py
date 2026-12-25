from __future__ import annotations

import pytest

from app.db.conversations import (
    add_message,
    create_conversation,
    get_messages,
    get_messages_missing_readings,
    set_message_readings,
)
from app.db.models import ReadingSpan
from app.db.reading_help import list_help_options, save_help_options, set_refined_instructions
from test.factories import make_help_option, make_persona, make_user


def test_set_refined_instructions_marks_the_option_refined_and_redoes_that_pairs_help() -> None:
    save_help_options("eng", "fra", [make_help_option("ipa")])
    french = create_conversation(make_user().id, make_persona("fra").id, "travel", [])
    japanese = create_conversation(make_user("bob", target_lang="jpn").id, make_persona("jpn").id, "travel", [])
    spans = [ReadingSpan(text="mot", reading="mo")]
    for conversation in (french, japanese):
        message = add_message(conversation.id, "assistant", "mot")
        set_message_readings(message.id, "ipa", spans)

    set_refined_instructions("eng", "fra", "ipa", "Full rulebook.")

    [option] = list_help_options("eng", "fra") or []
    assert (option.instructions, option.refined) == ("Full rulebook.", True)
    assert len(get_messages_missing_readings(french.id, "ipa", 10)) == 1  # given again with the new rules
    assert get_messages(japanese.id, "ipa")[0].readings == spans  # another pair's help is untouched


def test_set_refined_instructions_rejects_an_unknown_option() -> None:
    save_help_options("eng", "fra", [make_help_option("ipa")])

    with pytest.raises(KeyError):
        set_refined_instructions("eng", "fra", "kana", "Rules.")


def test_save_help_options_keeps_whether_each_option_was_refined() -> None:
    refined = make_help_option("ipa").model_copy(update={"refined": True})

    save_help_options("eng", "fra", [refined, make_help_option("respelling")])

    assert [o.refined for o in list_help_options("eng", "fra") or []] == [True, False]
