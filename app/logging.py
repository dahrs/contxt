from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from app.config import settings

_configured = False


def configure_logging() -> None:
    """Send every logger in the process (app.*, scripts' __main__, libraries) to logs/contxt.log.
    Called once by each entrypoint (web app startup, CLI scripts), never at import time."""
    global _configured
    if _configured:
        return
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(settings.log_dir / "contxt.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s [%(threadName)s]: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    _configured = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
