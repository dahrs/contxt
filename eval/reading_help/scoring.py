"""Compares the reading help the app gave each piece with an answer key's accepted readings.

Two scorers, chosen by the key:
- "exact": the reading must be one of the accepted ones, after light normalization (Unicode NFC,
  spacing, case, one pair of enclosing /.../ or [...] as IPA is often written).
- "marks": for help that flags silent letters and ties words together. Only which letters are marked
  silent and whether the word is tied to the next one count, not the notation: [t], (t) and a struck-through
  t̶ all mean a silent t; other marks on letters (a dot below for a liaison consonant) are ignored. A tie ‿
  written at the start of a word counts as a tie after the word before it.
A piece is right if its help matches one accepted reading in full.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

from eval.reading_help.answer_key import KeyMessage, Scorer

TIE = "‿"
_STRIKES = {"\u0335", "\u0336", "\u0337", "\u0338"}
_OPEN, _CLOSE = "[(", "])"


def normalize_exact(reading: str) -> str:
    text = " ".join(unicodedata.normalize("NFC", reading).split()).casefold()
    if len(text) > 2 and (text[0], text[-1]) in {("/", "/"), ("[", "]")}:
        text = text[1:-1].strip()
    return text


@dataclass(frozen=True)
class Marks:
    letters: str
    silent: tuple[bool, ...]
    tie_before: bool
    tie_after: bool


def parse_marks(reading: str) -> Marks:
    text = unicodedata.normalize("NFD", reading.strip())
    letters: list[str] = []
    silent: list[bool] = []
    inside = False
    for char in text:
        if char in _OPEN:
            inside = True
        elif char in _CLOSE:
            inside = False
        elif char in _STRIKES:
            if silent:
                silent[-1] = True
        elif unicodedata.category(char)[0] == "L":
            letters.append(char)
            silent.append(inside)
    return Marks("".join(letters), tuple(silent), text.startswith(TIE), text.endswith(TIE))


@dataclass
class Score:
    """Totals over some messages; `extra` holds the marks scorer's letter and tie counts."""

    pieces: int = 0
    correct: int = 0
    mistakes: list[str] = field(default_factory=list)
    extra: dict[str, int] = field(default_factory=dict)

    def add(self, other: Score) -> None:
        self.pieces += other.pieces
        self.correct += other.correct
        self.mistakes += other.mistakes
        for name, value in other.extra.items():
            self.extra[name] = self.extra.get(name, 0) + value

    def summary(self) -> dict[str, float | int]:
        result: dict[str, float | int] = {
            "piece_accuracy": round(self.correct / self.pieces, 3) if self.pieces else 0.0,
            "pieces": self.pieces,
        }
        counts = self.extra
        if "silent_tp" in counts:
            tp, fp, fn = counts["silent_tp"], counts["silent_fp"], counts["silent_fn"]
            result["silent_precision"] = round(tp / (tp + fp), 3) if tp + fp else 1.0
            result["silent_recall"] = round(tp / (tp + fn), 3) if tp + fn else 1.0
            result["required_ties_made"] = counts["required_ties_made"]
            result["required_ties"] = counts["required_ties"]
            result["wrong_ties"] = counts["wrong_ties"]
            result["letters_changed"] = counts["letters_changed"]
        return result


def score_message(message: KeyMessage, readings: list[str], scorer: Scorer) -> Score:
    """`readings`: the help given to each of the message's pieces, in order (the piece's own text where
    none was given)."""
    if len(readings) != len(message.pieces):
        raise ValueError(f"{len(readings)} readings for {len(message.pieces)} pieces")
    if scorer == "exact":
        return _score_exact(message, readings)
    return _score_marks(message, readings)


def _score_exact(message: KeyMessage, readings: list[str]) -> Score:
    score = Score(pieces=len(readings))
    for piece, reading in zip(message.pieces, readings, strict=True):
        if normalize_exact(reading) in {normalize_exact(accepted) for accepted in piece.accept}:
            score.correct += 1
        else:
            score.mistakes.append(f"{piece.piece}: got {reading!r}, accepted {piece.accept}")
    return score


def _score_marks(message: KeyMessage, readings: list[str]) -> Score:
    counts = dict.fromkeys(
        ("silent_tp", "silent_fp", "silent_fn", "required_ties", "required_ties_made", "wrong_ties", "letters_changed"),
        0,
    )
    score = Score(pieces=len(readings), extra=counts)
    given = [parse_marks(reading) for reading in readings]
    for index, (piece, marks) in enumerate(zip(message.pieces, given, strict=True)):
        tied = marks.tie_after or (index + 1 < len(given) and given[index + 1].tie_before)
        accepted = [parse_marks(reading) for reading in piece.accept]
        if all(a.tie_after for a in accepted):
            counts["required_ties"] += 1
            counts["required_ties_made"] += tied
        elif tied and not any(a.tie_after for a in accepted):
            counts["wrong_ties"] += 1
        same_letters = [a for a in accepted if a.letters == marks.letters]
        if not same_letters:
            counts["letters_changed"] += 1
            score.mistakes.append(f"{piece.piece}: got {readings[index]!r} (letters changed), accepted {piece.accept}")
            closest, silent = accepted[0], (False,) * len(accepted[0].letters)
        else:
            closest = min(same_letters, key=lambda a: sum(x != y for x, y in zip(a.silent, marks.silent, strict=True)))
            silent = marks.silent
        for expected, got in zip(closest.silent, silent, strict=True):
            counts["silent_tp"] += expected and got
            counts["silent_fp"] += got and not expected
            counts["silent_fn"] += expected and not got
        if any(a.silent == marks.silent and a.tie_after == tied for a in same_letters):
            score.correct += 1
        elif same_letters:
            score.mistakes.append(f"{piece.piece}: got {readings[index]!r}, accepted {piece.accept}")
    return score
