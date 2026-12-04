from __future__ import annotations

import logging
from pathlib import Path

import pytest

import app.logging as logging_module
from app.config import settings


def test__configure_logging_sends_every_logger_to_the_log_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(logging_module, "_configured", False)
    monkeypatch.setattr(settings, "log_dir", tmp_path)
    root = logging.getLogger()
    handlers_before = list(root.handlers)
    try:
        logging_module.configure_logging()
        logging_module.configure_logging()  # idempotent

        added = [h for h in root.handlers if h not in handlers_before]
        assert len(added) == 1
        logging_module.get_logger("app.some.module").warning("from the app")
        logging_module.get_logger("__main__").warning("from a script")
        added[0].flush()
        text = (tmp_path / "contxt.log").read_text()
        assert "from the app" in text
        assert "from a script" in text
    finally:
        for handler in root.handlers[:]:
            if handler not in handlers_before:
                root.removeHandler(handler)
                handler.close()
