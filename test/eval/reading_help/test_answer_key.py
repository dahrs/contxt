from __future__ import annotations

from pathlib import Path

import pytest

from eval.reading_help.answer_key import KEYS_DIR, load_key
from test.factories import make_help_option

_WORDS = make_help_option("liaison", display="inline")


def _write(tmp_path: Path, pieces: str) -> Path:
    path = tmp_path / "eng-fra-liaison.json"
    path.write_text(
        '{"native_lang": "eng", "target_lang": "fra", "help_key": "liaison", "scorer": "marks", '
        f'"messages": [{{"text": "Les amis", "pieces": {pieces}}}]}}',
        encoding="utf-8",
    )
    return path


def test_load_key_accepts_a_key_listing_the_apps_pieces(tmp_path: Path) -> None:
    key = load_key(
        _write(tmp_path, '[{"piece": "Les", "accept": ["Les‿"]}, {"piece": "amis", "accept": ["ami[s]"]}]'), _WORDS
    )
    assert [p.piece for p in key.messages[0].pieces] == ["Les", "amis"]


def test_load_key_rejects_pieces_the_app_wouldnt_annotate(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="annotates"):
        load_key(_write(tmp_path, '[{"piece": "Les amis", "accept": ["Les‿ami[s]"]}]'), _WORDS)


def test_load_key_rejects_a_piece_with_nothing_accepted(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="no accepted"):
        load_key(_write(tmp_path, '[{"piece": "Les", "accept": []}, {"piece": "amis", "accept": ["amis"]}]'), _WORDS)


@pytest.mark.parametrize("path", sorted(KEYS_DIR.glob("*.json")), ids=lambda p: p.name)
def test_every_shipped_answer_key_matches_the_apps_pieces(path: Path) -> None:
    load_key(path, make_help_option(path.stem.split("-", 2)[2], display="inline"))
