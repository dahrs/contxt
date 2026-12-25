"""Adds one kind of reading help to persona messages.

The code, not the model, finds the pieces that get help (Han character runs, or words), so none are
skipped; the model only gives the help for each numbered piece. Its answer is checked before it's
shown: parts must join back into exactly the piece, and inline help (stress marks, vowel marks) may only
add marks, never change a letter. Anything that fails a check is shown plain.
"""

from __future__ import annotations

import re
import unicodedata

from pydantic import BaseModel

from app.config import settings
from app.db.models import ReadingHelpOption, ReadingSpan
from app.languages import language_name
from app.llm.client import LLMClient
from app.logging import get_logger

log = get_logger(__name__)

_HAN = r"㐀-䶿一-鿿豈-﫿"
_LOGOGRAPH_RUN = re.compile(rf"[{_HAN}々〆ヶ]+")
_WORD_JOINERS = "'’-"
# One model call covers several messages, up to this many pieces.
_MAX_PIECES_PER_CALL = 150


class _Part(BaseModel):
    text: str = ""
    reading: str = ""


class _PieceHelp(BaseModel):
    number: int
    parts: list[_Part] = []


class _PiecesHelp(BaseModel):
    pieces: list[_PieceHelp] = []


Piece = tuple[int, int]


def _is_wordy(char: str) -> bool:
    return unicodedata.category(char)[0] in "LM"


def _word_pieces(text: str) -> list[Piece]:
    """Runs of letters (with their combining marks), joined across an apostrophe or hyphen between
    letters: "aujourd'hui" is one piece."""
    pieces: list[Piece] = []
    start: int | None = None
    for index, char in enumerate(text):
        joins = start is not None and char in _WORD_JOINERS and index + 1 < len(text) and _is_wordy(text[index + 1])
        if _is_wordy(char) or joins:
            if start is None:
                start = index
        elif start is not None:
            pieces.append((start, index))
            start = None
    if start is not None:
        pieces.append((start, len(text)))
    return pieces


def find_pieces(text: str, option: ReadingHelpOption) -> list[Piece]:
    if option.applies_to == "logographs":
        return [(match.start(), match.end()) for match in _LOGOGRAPH_RUN.finditer(text)]
    return _word_pieces(text)


# Inline help may add anything around the letters - combining accents, harakat, niqqud, a pitch-drop ↓,
# a liaison tie ‿ - but the letters and digits themselves must stay exactly as written.
_KEPT_CATEGORIES = {"Lu", "Ll", "Lt", "Lo", "Nd", "Nl", "No"}


def _strip_marks(text: str) -> str:
    return "".join(
        char for char in unicodedata.normalize("NFD", text) if unicodedata.category(char) in _KEPT_CATEGORIES
    )


def _piece_spans(piece: str, parts: list[_Part], option: ReadingHelpOption) -> list[ReadingSpan]:
    readings = [" ".join(part.reading.split()) for part in parts]
    if not any(readings):
        return [ReadingSpan(text=piece)]
    if "".join(part.text for part in parts) != piece:
        # The model regrouped the piece: keep its help, over the whole piece.
        return [ReadingSpan(text=piece, reading=" ".join(r for r in readings if r))]
    spans: list[ReadingSpan] = []
    for part, reading in zip(parts, readings, strict=True):
        if not part.text:
            continue
        reading = unicodedata.normalize("NFC", reading)
        if not reading or reading == part.text:
            spans.append(ReadingSpan(text=part.text))
        elif option.display == "inline" and _strip_marks(reading) == _strip_marks(part.text):
            spans.append(ReadingSpan(text=part.text, reading=reading, inline=True))
        else:
            # Above the word: help that isn't inline, or "marks" that also changed letters (pitch
            # marks written on the kana reading of a kanji word, 今日 → きょ↓う) - still useful there.
            spans.append(ReadingSpan(text=part.text, reading=reading))
    return spans


def build_spans(
    text: str, pieces: list[Piece], answers: dict[int, list[_Part]], option: ReadingHelpOption
) -> list[ReadingSpan]:
    """Splits the text at the pieces (1-numbered, in order), attaching each one's help where there is
    some. The spans' texts always join back into exactly the original text."""
    spans: list[ReadingSpan] = []
    cursor = 0
    for number, (start, end) in enumerate(pieces, 1):
        if start > cursor:
            spans.append(ReadingSpan(text=text[cursor:start]))
        spans.extend(_piece_spans(text[start:end], answers.get(number, []), option))
        cursor = end
    if cursor < len(text):
        spans.append(ReadingSpan(text=text[cursor:]))
    spans = _join_ties(spans)
    # Neighbouring plain spans merge, to keep what's stored and rendered small.
    merged: list[ReadingSpan] = []
    for span in spans:
        if merged and span.reading is None and merged[-1].reading is None:
            merged[-1] = ReadingSpan(text=merged[-1].text + span.text)
        else:
            merged.append(span)
    return merged


TIE = "‿"


def _is_word(span: ReadingSpan) -> bool:
    return (span.reading is None or span.inline) and _is_wordy(span.text[-1:])


def _join_ties(spans: list[ReadingSpan]) -> list[ReadingSpan]:
    """A liaison tie ‿ joins two words, so the space between them shouldn't show: "les‿amis", not
    "les‿ amis". The tied word's span takes in the space (its text still holds it, so the texts still join
    back into the message; an inline span shows only its reading). A tie written at the start of the next
    word ("les ‿amis") is moved to the end of the word before it."""
    spans = list(spans)
    for index, span in enumerate(spans):
        if not (span.inline and span.reading and span.reading.startswith(TIE)):
            continue
        reading = span.reading.lstrip(TIE)
        spans[index] = span.model_copy(
            update={"reading": reading if reading != span.text else None, "inline": reading != span.text}
        )
        before = index - 1
        if before >= 0 and not spans[before].text.strip():
            before -= 1
        if before >= 0 and _is_word(spans[before]):
            previous = spans[before]
            spans[before] = ReadingSpan(
                text=previous.text, reading=(previous.reading or previous.text) + TIE, inline=True
            )
    for index in range(len(spans) - 1):
        span, following = spans[index], spans[index + 1]
        if span.inline and span.reading and span.reading.endswith(TIE) and following.reading is None:
            gap = len(following.text) - len(following.text.lstrip())
            if gap:
                spans[index] = span.model_copy(update={"text": span.text + following.text[:gap]})
                spans[index + 1] = following.model_copy(update={"text": following.text[gap:]})
    return [span for span in spans if span.text]


def _prompt(native_lang: str, target_lang: str, option: ReadingHelpOption) -> str:
    target = language_name(target_lang)
    if option.display == "inline":
        what = (
            "each part's `reading` is the part itself rewritten with the marks added - never add, remove or "
            "change a letter"
        )
    else:
        what = "each part's `reading` is its help"
    return f"""\
You add reading help to {target} text messages for a learner whose native language is \
{language_name(native_lang)}.

The help: {option.label}. {option.instructions}
Example: {option.example}

You get the messages and a numbered list of pieces taken from them. For every number, return the number \
and the piece's parts, where {what}. Usually a piece is one part: the whole piece. Split it into several \
parts only where the help naturally attaches to smaller units - separate words in writing without spaces, \
or one reading per character - and make the parts' texts join back into exactly the piece. Give the help \
as the piece is pronounced in its message. Leave the reading empty for anything that isn't {target} \
(names in another language, other languages' words). Cover every number."""


def annotate(
    llm: LLMClient, native_lang: str, target_lang: str, option: ReadingHelpOption, texts: list[str]
) -> list[list[ReadingSpan] | None]:
    """Each text split into spans with the help attached - None for a text that ends up with no help
    (nothing to annotate, or nothing given). Raises LLMError if a model call fails."""
    found = [find_pieces(text, option) for text in texts]
    results: list[list[ReadingSpan] | None] = [None] * len(texts)
    batch: list[int] = []
    for index in [i for i, pieces in enumerate(found) if pieces]:
        if batch and sum(len(found[i]) for i in batch) + len(found[index]) > _MAX_PIECES_PER_CALL:
            _annotate_batch(llm, native_lang, target_lang, option, texts, found, batch, results)
            batch = []
        batch.append(index)
    if batch:
        _annotate_batch(llm, native_lang, target_lang, option, texts, found, batch, results)
    return results


def _annotate_batch(
    llm: LLMClient,
    native_lang: str,
    target_lang: str,
    option: ReadingHelpOption,
    texts: list[str],
    found: list[list[Piece]],
    batch: list[int],
    results: list[list[ReadingSpan] | None],
) -> None:
    numbered: list[tuple[int, int, Piece]] = []  # (number, message index, piece)
    for index in batch:
        for piece in found[index]:
            numbered.append((len(numbered) + 1, index, piece))
    messages = "\n\n".join(f"[{position}]\n{texts[index]}" for position, index in enumerate(batch, 1))
    position_of = {index: position for position, index in enumerate(batch, 1)}
    pieces = "\n".join(
        f"{number}. {texts[index][start:end]}  (message {position_of[index]})"
        for number, index, (start, end) in numbered
    )
    result = llm.judge(
        _prompt(native_lang, target_lang, option),
        f"Messages:\n{messages}\n\nPieces:\n{pieces}",
        _PiecesHelp,
        timeout_seconds=settings.reading_help_timeout_seconds,
        model=settings.reading_help_model,
        effort=settings.reading_help_effort,
    )
    answers = {entry.number: entry.parts for entry in result.pieces}
    missing = [number for number, _, _ in numbered if not answers.get(number)]
    if missing:
        log.info("no %s help given for %d of %d pieces", option.key, len(missing), len(numbered))
    for index in batch:
        local = [(number, piece) for number, i, piece in numbered if i == index]
        own = {n: answers.get(number, []) for n, (number, _) in enumerate(local, 1)}
        spans = build_spans(texts[index], [piece for _, piece in local], own, option)
        results[index] = spans if any(span.reading for span in spans) else None
