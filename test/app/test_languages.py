from __future__ import annotations

import pytest

from app.languages import SUPPORTED_PAIRS, language_name


def test__language_name_maps_iso_639_3_codes() -> None:
    assert language_name("jpn") == "Japanese"
    assert language_name("fra") == "French"


def test__language_name_rejects_an_unknown_code() -> None:
    with pytest.raises(ValueError, match="unsupported language code"):
        language_name("xx")


def test__every_supported_pair_has_named_languages() -> None:
    for native, target in SUPPORTED_PAIRS:
        assert language_name(native) and language_name(target)
        assert native != target
