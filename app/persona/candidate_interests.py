from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from typing import Any


@lru_cache(maxsize=1)
def _candidate_interests() -> list[dict[str, Any]]:
    data = json.loads(resources.files("app.persona").joinpath("candidate_interests.json").read_text())
    interests: list[dict[str, Any]] = data["interests"]
    return interests


def sensitive_topics() -> frozenset[str]:
    """Political/religious topics - never offered as conversational common ground (see shared_interest)."""
    return frozenset(item["topic"] for item in _candidate_interests() if item["sensitive"])


def non_sensitive_topics() -> list[str]:
    return [item["topic"] for item in _candidate_interests() if not item["sensitive"]]
