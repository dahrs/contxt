from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.templating import Jinja2Templates
from starlette.responses import RedirectResponse

from app.auth.security import hash_password, verify_invite_code, verify_password
from app.db.users import create_user, get_user_by_username
from app.logging import get_logger

log = get_logger(__name__)
router = APIRouter()
templates = Jinja2Templates(directory="frontend/templates")

# A fixed whitelist of (native_lang, target_lang) pairs that actually have generated
# personas/skill_items (see scripts/generate_skill_items.py) - signup only offers these, not
# every native x target combination, since content is never generated speculatively (see the
# "generate on demand" principle - app/db/personas.py, scripts/create_user.py).
_LANGUAGE_PAIRS: dict[str, tuple[str, str, str]] = {
    "eng:jpn": ("eng", "jpn", "I speak English, learning Japanese"),
    "fra:jpn": ("fra", "jpn", "I speak French, learning Japanese"),
    "eng:fra": ("eng", "fra", "I speak English, learning French"),
    "spa:fra": ("spa", "fra", "I speak Spanish, learning French"),
    "spa:eng": ("spa", "eng", "I speak Spanish, learning English"),
}


@router.get("/login")
def login_page(request: Request) -> object:
    return templates.TemplateResponse(request, "login.html", {"error": None})


@router.post("/login")
def login_submit(request: Request, username: str = Form(...), password: str = Form(...)) -> object:
    user = get_user_by_username(username)
    if user is None or not verify_password(password, user.password_hash):
        log.info("failed login attempt for username=%r", username)
        return templates.TemplateResponse(
            request, "login.html", {"error": "Incorrect username or password."}, status_code=401
        )
    request.session["user_id"] = user.id
    return RedirectResponse(url="/chat", status_code=303)


@router.post("/logout")
def logout(request: Request) -> RedirectResponse:
    request.session.clear()
    return RedirectResponse(url="/login", status_code=303)


@router.get("/signup")
def signup_page(request: Request) -> object:
    return templates.TemplateResponse(request, "signup.html", {"error": None, "language_pairs": _LANGUAGE_PAIRS})


@router.post("/signup")
def signup_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    display_name: str = Form(...),
    language_pair: str = Form(...),
    invite_code: str = Form(...),
    email: str = Form(""),
) -> object:
    def _error(message: str, status_code: int) -> object:
        return templates.TemplateResponse(
            request,
            "signup.html",
            {"error": message, "language_pairs": _LANGUAGE_PAIRS},
            status_code=status_code,
        )

    if not verify_invite_code(invite_code):
        log.info("signup attempt with invalid invite code for username=%r", username)
        return _error("Invalid invite code.", 401)

    pair = _LANGUAGE_PAIRS.get(language_pair)
    if pair is None:
        return _error("Please choose a valid language pair.", 400)
    native_lang, target_lang, _ = pair

    if get_user_by_username(username) is not None:
        return _error("That username is already taken.", 409)

    user = create_user(username, hash_password(password), display_name, native_lang, target_lang, email=email or None)
    request.session["user_id"] = user.id
    return RedirectResponse(url="/chat", status_code=303)
