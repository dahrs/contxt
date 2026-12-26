from __future__ import annotations

from eval.reading_help.answer_key import KeyMessage, KeyPiece
from eval.reading_help.scoring import normalize_exact, parse_marks, score_message


def _message(*pieces: tuple[str, list[str]]) -> KeyMessage:
    return KeyMessage(text=" ".join(p for p, _ in pieces), pieces=[KeyPiece(piece=p, accept=a) for p, a in pieces])


def test_normalize_exact_ignores_spacing_case_and_enclosing_slashes() -> None:
    assert normalize_exact("  /bɔ̃.ʒuʁ/ ") == normalize_exact("[bɔ̃.ʒuʁ]") == "bɔ̃.ʒuʁ"
    assert normalize_exact("Bohn  ZHOOR") == "bohn zhoor"


def test_parse_marks_reads_brackets_and_strikethrough_alike() -> None:
    bracketed, struck = parse_marks("fai[t]"), parse_marks("fait\u0336")
    assert (bracketed.letters, bracketed.silent) == (struck.letters, struck.silent) == ("fait", (False,) * 3 + (True,))


def test_parse_marks_ignores_other_marks_and_finds_ties_at_either_end() -> None:
    marks = parse_marks("les\u0323‿")
    assert (marks.letters, marks.silent, marks.tie_after) == ("les", (False, False, False), True)
    assert parse_marks("‿amis").tie_before


def test_score_message_exact_accepts_any_listed_reading() -> None:
    message = _message(("写真", ["しゃしん"]), ("今日", ["きょう", "こんにち"]))

    score = score_message(message, ["しゃしん", "いま"], "exact")

    assert (score.pieces, score.correct) == (2, 1)
    assert "今日" in score.mistakes[0]


def test_score_message_marks_counts_silent_letters_and_ties() -> None:
    message = _message(("Les", ["Les‿"]), ("amis", ["ami[s]"]), ("et", ["e[t]"]), ("eux", ["eu[x]"]))

    score = score_message(message, ["Les", "‿ami[s]", "e[t]‿", "eux"], "marks")  # tie on the next word counts

    assert (score.correct, score.pieces) == (2, 4)  # Les and amis; et wrongly tied, eux missed its x
    assert score.summary() == {
        "piece_accuracy": 0.5,
        "pieces": 4,
        "silent_precision": 1.0,
        "silent_recall": 0.667,
        "required_ties_made": 1,
        "required_ties": 1,
        "wrong_ties": 1,
        "letters_changed": 0,
    }


def test_score_message_marks_treats_changed_letters_as_wrong() -> None:
    score = score_message(_message(("fait", ["fai[t]"])), ["fé[t]"], "marks")

    assert score.correct == 0
    assert score.extra["letters_changed"] == 1
