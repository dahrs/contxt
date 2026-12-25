from __future__ import annotations

import pytest

from app.config import settings
from app.db.reading_help import list_help_options, save_help_options
from app.llm.client import LLMError
from app.readings.annotate import _PiecesHelp
from app.readings.options import ensure_help_options
from app.readings.refine import _Revision, _Rulebook, _TestMessages, refine_pair
from test.conftest import FakeLLMClient
from test.factories import make_help_option


def _instructions(key: str) -> str:
    return next(o.instructions for o in list_help_options("eng", "fra") or [] if o.key == key)


def _trial(fake: FakeLLMClient, *, revised: str) -> None:
    fake.judge_responses[_Rulebook] = _Rulebook(instructions="Full rulebook.")
    fake.judge_responses[_TestMessages] = _TestMessages(messages=["Les amis arrivent."])
    fake.judge_responses[_Revision] = _Revision(mistakes=["amis: missing [s]"], instructions=revised)


def test_refine_pair_drafts_tries_and_stores_the_reviewed_rules(use_fake_llm: FakeLLMClient) -> None:
    save_help_options("eng", "fra", [make_help_option("liaison", display="inline")])
    _trial(use_fake_llm, revised="Fixed rulebook.")

    refine_pair("eng", "fra")

    [option] = list_help_options("eng", "fra") or []
    assert (option.instructions, option.refined) == ("Fixed rulebook.", True)
    [(_, trial_prompt)] = use_fake_llm.judge_calls_for(_PiecesHelp)
    assert "Les amis arrivent." in trial_prompt  # the trial annotates the test messages with the draft
    assert "Full rulebook." in use_fake_llm.judge_calls_for(_Revision)[0][1]
    reading_help = (settings.reading_help_model, settings.reading_help_effort)
    assert {(m, e) for _, m, e in use_fake_llm.judge_settings} == {reading_help}


def test_refine_pair_keeps_the_draft_when_the_review_returns_no_rules(use_fake_llm: FakeLLMClient) -> None:
    save_help_options("eng", "fra", [make_help_option("ipa")])
    _trial(use_fake_llm, revised="")

    refine_pair("eng", "fra")

    assert _instructions("ipa") == "Full rulebook."


def test_refine_pair_leaves_the_first_draft_when_no_rulebook_comes_back(use_fake_llm: FakeLLMClient) -> None:
    save_help_options("eng", "fra", [make_help_option("ipa")])

    with pytest.raises(ValueError, match="no rulebook"):
        refine_pair("eng", "fra")

    [option] = list_help_options("eng", "fra") or []
    assert (option.instructions, option.refined) == ("Give the ipa.", False)


def test_refine_pair_skips_options_already_refined(use_fake_llm: FakeLLMClient) -> None:
    done = make_help_option("liaison").model_copy(update={"refined": True})
    save_help_options("eng", "fra", [done, make_help_option("ipa")])
    _trial(use_fake_llm, revised="Fixed rulebook.")

    refine_pair("eng", "fra")

    assert (_instructions("liaison"), _instructions("ipa")) == ("Give the liaison.", "Fixed rulebook.")
    assert len(use_fake_llm.judge_calls_for(_Rulebook)) == 1


def test_ensure_help_options_refines_first_drafts_once_and_not_again(use_fake_llm: FakeLLMClient) -> None:
    save_help_options("eng", "fra", [make_help_option("ipa")])
    _trial(use_fake_llm, revised="Fixed rulebook.")

    ensure_help_options("eng", "fra")
    ensure_help_options("eng", "fra")

    assert _instructions("ipa") == "Fixed rulebook."
    assert len(use_fake_llm.judge_calls_for(_Rulebook)) == 1


def test_ensure_help_options_doesnt_retry_a_failed_refinement_at_once(use_fake_llm: FakeLLMClient) -> None:
    save_help_options("eng", "fra", [make_help_option("ipa")])
    use_fake_llm.judge_responses[_Rulebook] = LLMError("down")

    assert ensure_help_options("eng", "fra") == list_help_options("eng", "fra")  # the draft stays usable
    ensure_help_options("eng", "fra")

    assert len(use_fake_llm.judge_calls_for(_Rulebook)) == 1
