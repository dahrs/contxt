from __future__ import annotations

# ISO 639-3 code -> English name. Prompts always name languages in words: a bare code like "jpn" is
# easy for the model to misread or echo back.
LANGUAGE_NAMES: dict[str, str] = {
    "ara": "Arabic",
    "cmn": "Mandarin Chinese",
    "deu": "German",
    "eng": "English",
    "fra": "French",
    "hin": "Hindi",
    "ita": "Italian",
    "jpn": "Japanese",
    "kor": "Korean",
    "nld": "Dutch",
    "pol": "Polish",
    "por": "Portuguese",
    "rus": "Russian",
    "spa": "Spanish",
    "swe": "Swedish",
    "tur": "Turkish",
    "vie": "Vietnamese",
}

# (native_lang, target_lang) pairs offered at signup.
SUPPORTED_PAIRS: list[tuple[str, str]] = [
    ("eng", "jpn"),
    ("fra", "jpn"),
    ("eng", "fra"),
    ("spa", "fra"),
    ("spa", "eng"),
]


def language_name(code: str) -> str:
    try:
        return LANGUAGE_NAMES[code]
    except KeyError:
        raise ValueError(f"unsupported language code: {code!r}") from None
