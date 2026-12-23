from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.templating import Jinja2Templates
from starlette.responses import RedirectResponse, Response

from app.auth.security import hash_password, verify_invite_code, verify_password
from app.curriculum.levels import DEFAULT_PROFICIENCY, PROFICIENCY_LEVELS, parse_proficiency
from app.db.users import create_user, get_user_by_username
from app.languages import SUPPORTED_PAIRS, language_name
from app.logging import get_logger

log = get_logger(__name__)
router = APIRouter()
templates = Jinja2Templates(directory="frontend/templates")

_LANGUAGE_PAIRS: dict[str, tuple[str, str, str]] = {
    f"{native}:{target}": (native, target, f"I speak {language_name(native)}, learning {language_name(target)}")
    for native, target in SUPPORTED_PAIRS
}


@router.get("/login")
def login_page(request: Request) -> Response:
    return templates.TemplateResponse(request, "login.html", {"error": None})


@router.post("/login")
def login_submit(request: Request, username: str = Form(...), password: str = Form(...)) -> Response:
    user = get_user_by_username(username.strip())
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
def signup_page(request: Request) -> Response:
    return templates.TemplateResponse(
        request,
        "signup.html",
        {"error": None, "language_pairs": _LANGUAGE_PAIRS, "levels": PROFICIENCY_LEVELS, "form": {}},
    )


@router.post("/signup")
def signup_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    display_name: str = Form(...),
    language_pair: str = Form(...),
    invite_code: str = Form(...),
    email: str = Form(""),
    proficiency: str = Form(DEFAULT_PROFICIENCY),
) -> Response:
    username = username.strip()
    display_name = display_name.strip()
    email = email.strip()
    form = {
        "username": username,
        "display_name": display_name,
        "language_pair": language_pair,
        "email": email,
        "proficiency": proficiency,
    }

    def _error(message: str, status_code: int) -> Response:
        return templates.TemplateResponse(
            request,
            "signup.html",
            {"error": message, "language_pairs": _LANGUAGE_PAIRS, "levels": PROFICIENCY_LEVELS, "form": form},
            status_code=status_code,
        )

    if not verify_invite_code(invite_code.strip()):
        log.info("signup attempt with invalid invite code for username=%r", username)
        return _error("Invalid invite code.", 401)
    pair = _LANGUAGE_PAIRS.get(language_pair)
    if pair is None:
        return _error("Please choose a valid language pair.", 400)
    level = parse_proficiency(proficiency)
    if level is None:
        return _error("Please choose your level.", 400)
    if not username or not display_name or not password:
        return _error("Username, password and display name are all required.", 400)
    if get_user_by_username(username) is not None:
        return _error("That username is already taken.", 409)

    native_lang, target_lang, _ = pair
    user = create_user(
        username,
        hash_password(password),
        display_name,
        native_lang,
        target_lang,
        proficiency=level,
        email=email or None,
    )
    request.session["user_id"] = user.id
    return RedirectResponse(url="/chat", status_code=303)
