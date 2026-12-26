from __future__ import annotations

from app.db.models import ReadingSpan
from eval.reading_help.run import piece_readings
from test.factories import make_help_option


def test_piece_readings_gives_each_piece_its_shown_help_or_its_own_text() -> None:
    text = "Les amis, et toi"
    spans = [
        ReadingSpan(text="Les ", reading="Les‿", inline=True),  # a tied word takes in the space
        ReadingSpan(text="amis", reading="ami[s]", inline=True),
        ReadingSpan(text=", et toi"),
    ]

    assert piece_readings(text, spans, make_help_option("liaison", display="inline")) == ["Les‿", "ami[s]", "et", "toi"]


def test_piece_readings_joins_a_pieces_split_help() -> None:
    spans = [ReadingSpan(text="去", reading="qù"), ReadingSpan(text="银行", reading="yínháng")]

    assert piece_readings("去银行", spans, make_help_option("pinyin", applies_to="logographs")) == ["qùyínháng"]


def test_piece_readings_without_help_gives_the_plain_pieces() -> None:
    assert piece_readings("Les amis", None, make_help_option("liaison")) == ["Les", "amis"]
