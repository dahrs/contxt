from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONTXT_", env_file=".env")

    data_dir: Path = Path("data")
    log_dir: Path = Path("logs")
    session_secret_key: str = "dev-secret-change-me"
    claude_cli_path: str = "claude"
    claude_model: str = "sonnet"
    claude_timeout_seconds: int = 120
    claude_chat_effort: Literal["low", "medium", "high"] = "medium"
    reply_attempts: int = 3
    new_items_per_session: int = 2
    max_due_items_per_session: int = 3
    max_chronic_items_shown: int = 3
    max_engagement_topics_shown: int = 2
    relationship_summary_max_words: int = 120
    proactive_min_gap_hours: int = 20
    milestone_unlock_threshold: float = 0.7
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_address: str = ""
    lingdiff_api_url: str = ""
    # Where learners reach the app - used for links in emails.
    public_url: str = "http://127.0.0.1:8001"
    # A learner's timezone until they pick one in Settings; empty means the server's own.
    default_timezone: str = ""
    # Daily reminder emails are sent by a loop inside the web app (app/notifications/reminders.py).
    reminder_loop_enabled: bool = True
    invite_code_hashes: str = ""

    @property
    def db_path(self) -> Path:
        return self.data_dir / "contxt.sqlite3"

    @property
    def resolved_default_timezone(self) -> str:
        if self.default_timezone:
            return self.default_timezone
        target = Path("/etc/localtime").resolve().as_posix()
        return target.split("/zoneinfo/", 1)[1] if "/zoneinfo/" in target else "UTC"

    @property
    def invite_code_hash_list(self) -> list[str]:
        return [h for h in self.invite_code_hashes.split(",") if h]


settings = Settings()
