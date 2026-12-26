# contxt

Immersion language-learning app: learners text with personas. FastAPI, SQLite and Jinja2, with every
model call going through the `claude` CLI. `README.md` explains how each part works; read the relevant
section before changing it, and keep it current.

## Checks

```bash
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy --strict app scripts test
```

Tests use a real SQLite database and a fake LLM. No test may call the real CLI, Gemini or SMTP.

## This is a live service

- Real learners use the copy running from this folder (`contxt.service`, port 8001). The hourly
  `contxt-daily-messages.timer` runs whatever code is on disk, so don't leave half-finished changes here,
  and restart the web app promptly after a schema change.
- Restart with `sudo -n systemctl restart contxt.service`, then check `journalctl -u contxt.service` and
  `logs/contxt.log`. Hand any other `sudo` command to the user.
- Never post into, edit or delete real learners' conversations. Test end to end with a throwaway account
  and delete it afterwards.
- `.env`, `data/` and `logs/` hold secrets and private conversations. Never commit them.

## Code

- Type every signature (`mypy --strict`); start modules with `from __future__ import annotations`. Line
  length 120.
- Use pydantic models for settings, request data and model replies.
- Catch broad exceptions only at a boundary (background jobs, loops, script entrypoints), and always log
  them. Elsewhere, let them propagate.
- Log with `app.logging.get_logger(__name__)`.
- Model calls go through `app/llm/`. Keep the isolation flags in `claude_cli_client.py`: they stop a chat
  message from reaching tools or files.
- Personas write only in the target language. Explanations belong to the corrector and the teacher.
