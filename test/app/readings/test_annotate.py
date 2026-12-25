from __future__ import annotations

import pytest

import app.readings.annotate as annotate_module
from app.db.models import ReadingSpan
from app.llm.client import LLMError
from app.readings.annotate import _Part, _PieceHelp, _PiecesHelp, annotate, build_spans, find_pieces
from test.conftest import FakeLLMClient
from test.factories import make_help_option

_KANA = make_help_option("kana", applies_to="logographs")
_ROMAJI = make_help_option("romaji")
_STRESS = make_help_option("stress", display="inline")


def _texts(text: str, pieces: list[tuple[int, int]]) -> list[str]:
    return [text[start:end] for start, end in pieces]


def _answer(*pieces: list[tuple[str, str]]) -> _PiecesHelp:
    return _PiecesHelp(
        pieces=[
            _PieceHelp(number=n, parts=[_Part(text=t, reading=r) for t, r in parts])
            for n, parts in enumerate(pieces, 1)
        ]
    )


def test_find_pieces_takes_only_han_runs_for_logograph_help() -> None:
    text = "今日は少し寒い、人々もOK"
    assert _texts(text, find_pieces(text, _KANA)) == ["今日", "少", "寒", "人々"]


def test_find_pieces_takes_whole_words_for_word_help() -> None:
    text = "C'est aujourd'hui - 3 pommes, d’accord ? Молоко́ есть."
    assert _texts(text, find_pieces(text, _ROMAJI)) == ["C'est", "aujourd'hui", "pommes", "d’accord", "Молоко́", "есть"]


def test_find_pieces_keeps_unspaced_writing_together_up_to_punctuation() -> None:
    text = "江戸時代ですか！私も。"
    assert _texts(text, find_pieces(text, _ROMAJI)) == ["江戸時代ですか", "私も"]


def test_build_spans_keeps_the_text_exact_and_merges_plain_neighbours() -> None:
    text = "仕事が終わって、話。"
    pieces = [(0, 2), (3, 4), (8, 9)]

    spans = build_spans(
        text, pieces, {1: [_Part(text="仕事", reading="しごと")], 2: [_Part(text="終", reading="お")]}, _KANA
    )

    assert "".join(span.text for span in spans) == text
    assert spans == [
        ReadingSpan(text="仕事", reading="しごと"),
        ReadingSpan(text="が"),
        ReadingSpan(text="終", reading="お"),
        ReadingSpan(text="わって、話。"),  # no help for 話: plain, merged with its neighbours
    ]


def test_build_spans_uses_the_models_split_of_a_piece_when_it_rejoins_exactly() -> None:
    text = "去银行"
    parts = [_Part(text="去", reading="qù"), _Part(text="银", reading="yín"), _Part(text="行", reading="háng")]

    spans = build_spans(text, [(0, 3)], {1: parts}, _KANA)

    assert [(s.text, s.reading) for s in spans] == [("去", "qù"), ("银", "yín"), ("行", "háng")]


def test_build_spans_puts_help_over_the_whole_piece_when_the_split_doesnt_rejoin() -> None:
    parts = [_Part(text="江戸", reading="edo"), _Part(text="時代です", reading="jidai desu")]  # dropped か

    spans = build_spans("江戸時代ですか", [(0, 7)], {1: parts}, _ROMAJI)

    assert spans == [ReadingSpan(text="江戸時代ですか", reading="edo jidai desu")]


def test_build_spans_accepts_inline_help_that_only_adds_marks() -> None:
    text = "Молоко есть"
    answers = {1: [_Part(text="Молоко", reading="Молоко́")], 2: [_Part(text="есть", reading="е́сть")]}

    spans = build_spans(text, [(0, 6), (7, 11)], answers, _STRESS)

    assert spans == [
        ReadingSpan(text="Молоко", reading="Молоко́", inline=True),
        ReadingSpan(text=" "),
        ReadingSpan(text="есть", reading="е́сть", inline=True),
    ]


def test_build_spans_accepts_standalone_marks_inline() -> None:
    spans = build_spans("あめ", [(0, 2)], {1: [_Part(text="あめ", reading="あꜜめ")]}, _STRESS)
    assert spans == [ReadingSpan(text="あめ", reading="あꜜめ", inline=True)]

    spans = build_spans("はし", [(0, 2)], {1: [_Part(text="はし", reading="は↓し")]}, _STRESS)
    assert spans == [ReadingSpan(text="はし", reading="は↓し", inline=True)]


def test_build_spans_joins_tied_words_without_the_space_between() -> None:
    text = "Les amis sont arrivés, ils ont"
    pieces = [(0, 3), (4, 8), (9, 13), (14, 21), (23, 26), (27, 30)]
    answers = {
        1: [_Part(text="Les", reading="Les‿")],
        2: [_Part(text="amis", reading="ami[s]")],
        4: [_Part(text="arrivés", reading="‿arrivé[s]")],  # tie written on the next word: moved back
        5: [_Part(text="ils", reading="ils‿")],
    }

    spans = build_spans(text, pieces, answers, _STRESS)

    assert "".join(span.text for span in spans) == text
    shown = "".join(span.reading if span.inline and span.reading else span.text for span in spans)
    assert shown == "Les‿ami[s] sont‿arrivé[s], ils‿ont"


def test_build_spans_shows_inline_help_that_changes_letters_above_instead() -> None:
    spans = build_spans("今日", [(0, 2)], {1: [_Part(text="今日", reading="きょ↓う")]}, _STRESS)
    assert spans == [ReadingSpan(text="今日", reading="きょ↓う")]

    spans = build_spans("есть", [(0, 4)], {1: [_Part(text="есть", reading="есть")]}, _STRESS)
    assert spans == [ReadingSpan(text="есть")]  # nothing added: no help


def test_annotate_skips_the_model_when_nothing_needs_help(fake_llm: FakeLLMClient) -> None:
    assert annotate(fake_llm, "eng", "jpn", _KANA, ["こんにちは！", "123"]) == [None, None]
    assert fake_llm.judge_calls == []


def test_annotate_numbers_the_pieces_and_maps_answers_back_to_each_message(fake_llm: FakeLLMClient) -> None:
    fake_llm.judge_responses[_PiecesHelp] = _answer([("少", "すこ")], [], [("好", "す")])

    first, second = annotate(fake_llm, "eng", "jpn", _KANA, ["少し音楽", "好き?"])

    assert first == [ReadingSpan(text="少", reading="すこ"), ReadingSpan(text="し音楽")]
    assert second == [ReadingSpan(text="好", reading="す"), ReadingSpan(text="き?")]
    [(system_prompt, user_prompt)] = fake_llm.judge_calls_for(_PiecesHelp)
    assert "Kana help. Give the kana." in system_prompt and "native language is English" in system_prompt
    assert "1. 少  (message 1)" in user_prompt and "3. 好  (message 2)" in user_prompt


def test_annotate_gives_none_for_a_message_that_got_no_help(fake_llm: FakeLLMClient) -> None:
    assert annotate(fake_llm, "eng", "jpn", _KANA, ["音楽"]) == [None]  # the fake answers with nothing


def test_annotate_splits_long_batches_across_calls(fake_llm: FakeLLMClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(annotate_module, "_MAX_PIECES_PER_CALL", 3)

    annotate(fake_llm, "eng", "fra", _ROMAJI, ["un deux", "trois quatre", "cinq"])

    assert len(fake_llm.judge_calls_for(_PiecesHelp)) == 2


def test_annotate_lets_a_failed_call_raise(fake_llm: FakeLLMClient) -> None:
    fake_llm.judge_responses[_PiecesHelp] = LLMError("down")

    with pytest.raises(LLMError):
        annotate(fake_llm, "eng", "jpn", _KANA, ["音楽"])
