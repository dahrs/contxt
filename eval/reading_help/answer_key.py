"""Answer keys: hand-checked reading help for a set of messages, for one language pair and option.

A key is a JSON file in answer_keys/, named <native>-<target>-<option key>.json. Each message lists every
piece the app annotates (app/readings/annotate.find_pieces) with the readings accepted for it - more than
one where a word can rightly be said or marked several ways (an optional liaison, a casual vs. careful
form). A piece with no help to give accepts its own text.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from app.db.models import ReadingHelpOption
from app.readings.annotate import find_pieces

KEYS_DIR = Path(__file__).parent / "answer_keys"

# How a reading is compared with the accepted ones (eval/reading_help/scoring.py): "exact" for help that is
# a reading of its own (kana, romaji, IPA, respellings) or marks on letters (stress, vowel marks); "marks"
# for help that flags letters as silent and ties words together, whatever notation marks them.
Scorer = Literal["exact", "marks"]


class KeyPiece(BaseModel):
    piece: str
    accept: list[str]


class KeyMessage(BaseModel):
    text: str
    pieces: list[KeyPiece]


class AnswerKey(BaseModel):
    native_lang: str
    target_lang: str
    help_key: str
    scorer: Scorer
    notes: str = ""
    messages: list[KeyMessage]


def key_path(native_lang: str, target_lang: str, help_key: str) -> Path:
    return KEYS_DIR / f"{native_lang}-{target_lang}-{help_key}.json"


def load_key(path: Path, option: ReadingHelpOption) -> AnswerKey:
    """Reads a key and checks it lists exactly the pieces the app would annotate, in order. Raises
    ValueError if it doesn't."""
    key = AnswerKey.model_validate_json(path.read_text(encoding="utf-8"))
    for number, message in enumerate(key.messages, 1):
        expected = [message.text[start:end] for start, end in find_pieces(message.text, option)]
        listed = [piece.piece for piece in message.pieces]
        if listed != expected:
            raise ValueError(f"{path.name} message {number}: pieces {listed} but the app annotates {expected}")
        empty = [piece.piece for piece in message.pieces if not piece.accept]
        if empty:
            raise ValueError(f"{path.name} message {number}: no accepted reading for {empty}")
    return key
