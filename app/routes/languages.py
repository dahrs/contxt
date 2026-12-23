"""Learning several language pairs (French -> Japanese, English -> Japanese, English -> Spanish, ...): each
has its own conversations, progress and reading help, and the learner is on one at a time (the
conversation list shows that one's). Personas belong to a target language, so two pairs with the same
target share them."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.templating import Jinja2Templates
from starlette.responses import RedirectResponse, Response

from app.auth.dependencies import require_user
from app.curriculum.levels import DEFAULT_PROFICIENCY, PROFICIENCY_LEVELS, parse_proficiency
from app.db.models import User, UserPair
from app.db.users import add_user_pair, list_user_pairs, switch_pair
from app.languages import LANGUAGE_NAMES, language_name
from app.logging import get_logger

log = get_logger(__name__)
router = APIRouter()
templates = Jinja2Templates(directory="frontend/templates")


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url=url, status_code=303)


def pair_key(native_lang: str, target_lang: str) -> str:
    return f"{native_lang}:{target_lang}"


def pair_name(native_lang: str, target_lang: str) -> str:
    return f"{language_name(native_lang)} → {language_name(target_lang)}"


def pair_tabs(user: User, waiting: set[tuple[str, str]]) -> list[dict[str, object]]:
    """The learner's pairs, for switching between them; `waiting`: those where it's their turn. Named by
    the language learned alone while every pair starts from the same language."""
    pairs = list_user_pairs(user.id)
    one_native = len({pair.native_lang for pair in pairs}) == 1
    return [
        {
            "key": pair_key(pair.native_lang, pair.target_lang),
            "name": language_name(pair.target_lang) if one_native else pair_name(pair.native_lang, pair.target_lang),
            "current": (pair.native_lang, pair.target_lang) == (user.native_lang, user.target_lang),
            "waiting": (pair.native_lang, pair.target_lang) in waiting,
        }
        for pair in pairs
    ]


def _find_pair(user: User, key: str) -> UserPair | None:
    return next((p for p in list_user_pairs(user.id) if pair_key(p.native_lang, p.target_lang) == key), None)


def _languages() -> list[tuple[str, str]]:
    """(code, name) of every language the app knows, by name."""
    return sorted(LANGUAGE_NAMES.items(), key=lambda item: item[1])


def _add_page(request: Request, user: User, form: dict[str, object], error: str | None, status_code: int) -> Response:
    return templates.TemplateResponse(
        request,
        "add_language.html",
        {
            "languages": _languages(),
            "learning": [pair_name(p.native_lang, p.target_lang) for p in list_user_pairs(user.id)],
            "levels": PROFICIENCY_LEVELS,
            "form": form,
            "error": error,
        },
        status_code=status_code,
    )


@router.get("/languages/add")
def add_pair_page(request: Request, user: User = Depends(require_user)) -> Response:
    form: dict[str, object] = {"native_lang": user.native_lang, "target_lang": "", "proficiency": DEFAULT_PROFICIENCY}
    return _add_page(request, user, form, None, 200)


@router.post("/languages/add")
def add_pair(
    request: Request,
    native_lang: str = Form(""),
    target_lang: str = Form(""),
    proficiency: str = Form(DEFAULT_PROFICIENCY),
    user: User = Depends(require_user),
) -> Response:
    form: dict[str, object] = {
        "native_lang": native_lang,
        "target_lang": target_lang,
        "proficiency": proficiency,
    }
    if native_lang not in LANGUAGE_NAMES or target_lang not in LANGUAGE_NAMES:
        return _add_page(request, user, form, "Please pick both languages from the lists.", 400)
    level = parse_proficiency(proficiency)
    if level is None:
        return _add_page(request, user, form, "Please choose your level.", 400)
    if native_lang == target_lang:
        return _add_page(request, user, form, "Please pick two different languages.", 400)
    if _find_pair(user, pair_key(native_lang, target_lang)) is not None:
        return _add_page(request, user, form, f"You're already learning {pair_name(native_lang, target_lang)}.", 400)
    add_user_pair(user.id, native_lang, target_lang, proficiency=level)
    switch_pair(user.id, native_lang, target_lang)
    log.info("user %s started learning %s -> %s", user.id, native_lang, target_lang)
    return _redirect("/chat")  # shows the wait screen if the target language's personas aren't there yet


@router.post("/languages/switch")
def switch(pair: str = Form(""), user: User = Depends(require_user)) -> Response:
    found = _find_pair(user, pair)
    if found is not None:
        switch_pair(user.id, found.native_lang, found.target_lang)
    return _redirect("/chat")
