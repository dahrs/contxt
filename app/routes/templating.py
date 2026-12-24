"""The page templates, shared by every router, with `static_url` for cache-busted asset links."""

from __future__ import annotations

import hashlib
from functools import cache
from pathlib import Path

from fastapi.templating import Jinja2Templates

_STATIC_DIR = Path("frontend/static")


@cache
def static_url(name: str) -> str:
    """`/static/<name>?v=<content hash>`: a deploy that changes the file changes its URL, so browsers
    never keep using a stale copy. Hashed once per process (the service restarts on every deploy)."""
    digest = hashlib.sha256((_STATIC_DIR / name).read_bytes()).hexdigest()[:10]
    return f"/static/{name}?v={digest}"


templates = Jinja2Templates(directory="frontend/templates")
templates.env.globals["static_url"] = static_url
