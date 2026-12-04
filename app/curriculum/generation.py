from __future__ import annotations

from pydantic import BaseModel

from app.curriculum.language_comparison import fetch_comparison, summarize_for_teaching
from app.db.models import Milestone, SkillItemType
from app.db.skills import create_skill_item, has_milestone_items, list_skill_items
from app.languages import language_name
from app.llm import get_llm_client

_GENERATION_TIMEOUT_SECONDS = 600
# Enough of what's already taught for the model to avoid repeats, without bloating the prompt late on.
_MAX_EXISTING_FORMS_SHOWN = 120


class _GeneratedItem(BaseModel):
    key: str
    type: SkillItemType
    target_form: str
    notes: str
    prerequisite_keys: list[str] = []


class _GeneratedItems(BaseModel):
    items: list[_GeneratedItem]


def _milestone_items_prompt(
    native_lang: str,
    target_lang: str,
    milestone: Milestone,
    comparison_summary: str | None,
    existing_forms: list[str],
) -> tuple[str, str]:
    native = language_name(native_lang)
    target = language_name(target_lang)
    grounding = (
        f" Measured differences between {native} and {target} (prefer these over your own assumptions): "
        f"{comparison_summary}"
        if comparison_summary
        else ""
    )
    already_taught = (
        "\n\nAlready taught in other milestones - don't repeat these (you can build on them): "
        + "; ".join(existing_forms[-_MAX_EXISTING_FORMS_SHOWN:])
        if existing_forms
        else ""
    )
    system_prompt = (
        f"You write curriculum content for an immersion app. Learners of {target} chat by text with fluent speakers "
        f"who stay in {target} the whole time and never explain grammar: they work target expressions into what "
        "they say, so the learner picks them up from context. Your items tell those speakers what to model, and "
        "tell a separate reviewer what to look for in the learner's replies.\n\n"
        f"Learner: native {native} speaker, around CEFR {milestone.cefr_level}. "
        f"Milestone: {milestone.name} - {milestone.description}{grounding}{already_taught}\n\n"
        "Write 6-10 skill items that together get this learner to the milestone, each teaching something distinct "
        "(never two items for the same expression). Types: vocab (a word or fixed "
        "phrase), grammar (one concrete structure), syntax (a word-order or sentence-building pattern), phonetic "
        "(one pronunciation point), register (a formality distinction). Choose what this milestone actually needs, "
        f"and let the specific difficulties {native} speakers have with {target} decide what to emphasize.\n\n"
        "Fields for each item:\n"
        "- key: short snake_case id, unique in this batch\n"
        "- type\n"
        f"- target_form: {target} only, written exactly as it would appear in a text message - the word or phrase; "
        "for grammar, syntax or register, one short natural sentence that uses the pattern; for phonetic, a common "
        "word or phrase containing the sound. Use the script a learner at this level should see (e.g. for Japanese "
        "at A1-A2: mostly kana, only very common kanji). No translation, romanization, brackets or explanation.\n"
        "- notes: one or two plain English sentences for the speakers and the reviewer: what it means or does, "
        f"when it's used, and the specific trap for {native} speakers if there is one.\n"
        "- prerequisite_keys: keys of earlier items in this batch the learner needs first (usually empty)\n\n"
        "Order the items so every prerequisite comes before the items that need it."
    )
    return system_prompt, "Write the items."


def _check_batch(items: list[_GeneratedItem]) -> None:
    if not items:
        raise ValueError("generation returned no items")
    seen: set[str] = set()
    for item in items:
        if item.key in seen:
            raise ValueError(f"duplicate item key {item.key!r}")
        missing = [key for key in item.prerequisite_keys if key not in seen]
        if missing:
            raise ValueError(f"item {item.key!r} lists prerequisites {missing} that don't come before it")
        if not item.target_form.strip() or not item.notes.strip():
            raise ValueError(f"item {item.key!r} has an empty target_form or notes")
        seen.add(item.key)


def generate_milestone_items(native_lang: str, target_lang: str, milestone: Milestone) -> int:
    """Creates this milestone's skill items for the language pair, unless it already has some.
    Returns how many were created."""
    if has_milestone_items(native_lang, target_lang, milestone.id):
        return 0
    comparison = fetch_comparison(native_lang, target_lang)
    summary = summarize_for_teaching(comparison) if comparison is not None else None
    existing_forms = [item.target_form for item in list_skill_items(native_lang, target_lang)]
    system_prompt, user_prompt = _milestone_items_prompt(native_lang, target_lang, milestone, summary, existing_forms)
    batch = get_llm_client().judge(
        system_prompt, user_prompt, _GeneratedItems, timeout_seconds=_GENERATION_TIMEOUT_SECONDS, effort="medium"
    )
    _check_batch(batch.items)

    key_to_id: dict[str, int] = {}
    for generated in batch.items:
        item = create_skill_item(
            item_type=generated.type,
            native_lang=native_lang,
            target_lang=target_lang,
            milestone_id=milestone.id,
            target_form=generated.target_form.strip(),
            notes=generated.notes.strip(),
            prerequisite_ids=[key_to_id[key] for key in generated.prerequisite_keys],
        )
        key_to_id[generated.key] = item.id
    return len(key_to_id)
