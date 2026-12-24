from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import PlainTextResponse, RedirectResponse, Response
from starlette.staticfiles import StaticFiles

from app.auth.dependencies import NotAuthenticatedError, redirect_to_login
from app.auth.routes import router as auth_router
from app.config import settings
from app.conversation.replies import resume_pending_replies
from app.db.connection import init_db
from app.db.generation_jobs import fail_interrupted_jobs
from app.logging import configure_logging, get_logger
from app.notifications.reminders import start_reminder_loop
from app.routes.chat import router as chat_router
from app.routes.images import router as images_router
from app.routes.languages import router as languages_router
from app.routes.settings import router as settings_router

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    init_db()
    interrupted = fail_interrupted_jobs()
    resumed = resume_pending_replies()
    log.info("started: %d interrupted generation job(s) reset, %d pending reply job(s) resumed", interrupted, resumed)
    stop_reminders = start_reminder_loop()
    yield
    if stop_reminders is not None:
        stop_reminders.set()


app = FastAPI(title="contxt", lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=settings.session_secret_key, same_site="lax", https_only=False)
app.mount("/static", StaticFiles(directory="frontend/static"), name="static")
app.include_router(auth_router)
app.include_router(chat_router)
app.include_router(images_router)
app.include_router(languages_router)
app.include_router(settings_router)


@app.exception_handler(NotAuthenticatedError)
def handle_not_authenticated(request: Request, exc: NotAuthenticatedError) -> Response:
    return redirect_to_login()


@app.exception_handler(Exception)
def handle_unexpected_error(request: Request, exc: Exception) -> Response:
    log.exception("unhandled exception on %s %s", request.method, request.url.path)
    return PlainTextResponse("Something went wrong.", status_code=500)


@app.get("/")
def root() -> RedirectResponse:
    return RedirectResponse(url="/chat", status_code=303)
