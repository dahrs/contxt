from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

Effort = Literal["low", "medium", "high"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CONTXT_", env_file=".env")

    data_dir: Path = Path("data")
    log_dir: Path = Path("logs")
    session_secret_key: str = "dev-secret-change-me"
    claude_cli_path: str = "claude"
    claude_timeout_seconds: int = 120
    # Model (CLI alias or full id) and effort per kind of call. Chat: the personas' replies. Judge: every
    # other check (turn assessment, review, corrections, generation...); calls that need more thought ask
    # for a higher effort themselves. Reading help: annotating messages - measured on a hand-checked French
    # liaison set (opus/high 96% of words right, opus/low 92%, sonnet/low 72%), and it runs in the background.
    claude_chat_model: str = "opus"
    claude_chat_effort: Effort = "low"
    claude_judge_model: str = "opus"
    claude_judge_effort: Effort = "low"
    reading_help_model: str = "opus"
    reading_help_effort: Effort = "high"
    reading_help_timeout_seconds: int = 600
    reply_attempts: int = 3
    new_items_per_session: int = 2
    max_due_items_per_session: int = 3
    max_chronic_items_shown: int = 3
    max_engagement_topics_shown: int = 2
    # Learner mistakes (app/conversation/mistakes.py). A new mistake is worked on in the replies to the next
    # few learner messages, until they get it right; a recurring one is worked on at most once every few
    # learner messages, and counts as learned once FSRS expects it to stay right for this many days.
    mistake_short_term_messages: int = 3
    mistake_long_term_every: int = 4
    mistake_learned_stability_days: float = 21.0
    max_tracked_mistakes: int = 12
    max_habitual_mistakes_shown: int = 3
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
    # Persona avatars and photos in conversations (Google Gemini image API). Off until switched on; also
    # needs the API key. Off, personas keep their initials and send no photos.
    images_enabled: bool = False
    gemini_api_key: str = ""
    gemini_image_model: str = "gemini-nano-banana-3"
    gemini_timeout_seconds: int = 120
    photos_per_user_per_day: int = 20
    # Persona messages, in the same conversation, since its last photo before another can be offered.
    photo_min_messages_between: int = 6

    @property
    def db_path(self) -> Path:
        return self.data_dir / "contxt.sqlite3"

    @property
    def images_dir(self) -> Path:
        return self.data_dir / "images"

    @property
    def images_available(self) -> bool:
        return self.images_enabled and bool(self.gemini_api_key)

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
