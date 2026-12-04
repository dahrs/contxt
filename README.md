# contxt

An immersion language-learning app: you learn by texting with believable people who only ever write to
you in the language you're learning. Each one has a life, a schedule, opinions and a memory of you. They
weave the expressions you're due to learn into ordinary conversation instead of teaching them. One
"teacher" persona per language is the exception: you can ask it to explain things in your own language.

Built for a small group of friends. Runs on a Raspberry Pi and uses the owner's `claude` CLI login for
every model call (no API key).

## How it works

- **Personas** (`app/persona/`): 20 regular personas plus one beginner-teacher per target language,
  generated the first time anyone needs that language (the chat page shows a wait screen meanwhile).
  Each keeps a private, lossy memory of every user it talks to (`persona/memory.py`).
- **Immersion rules** (`app/conversation/prompt.py`): regular personas write only in the target language,
  at the learner's CEFR level, and never translate or explain grammar. Every reply also goes through a
  quick review pass (`conversation/review.py`) that rewrites anything that slips into another language or
  reads like a lesson. The beginner-teacher may switch to the learner's language to explain.
- **Curriculum** (`app/curriculum/`): a language-independent sequence of milestones (CEFR A1 to B2). Each
  milestone's skill items are generated per language pair, one milestone at a time, just before the
  learner reaches it. An item is a `target_form` (target language only, what a persona says) plus English
  `notes` (meaning, usage, and the trap for speakers of that native language), which are private context
  for the model.
- **Progress** (`app/srs/`, `conversation/signals.py`): each new conversation targets a few due reviews
  and a couple of new items (`conversation/session_plan.py`). After each learner message, one judge call
  records which target items the persona's previous message actually used (only then does a new item
  count as introduced, which is what moves the learner forward) and how the learner used the items in
  their own message (FSRS schedules reviews from that). Once every target has been covered and practiced
  for a few exchanges, the conversation takes on the next items, so long chats and the teacher's
  standing thread keep teaching.
- **Replies are background jobs** (`conversation/replies.py`): sending a message stores it and returns
  immediately. One job per conversation (claimed atomically in SQLite) writes the reply, retries a flaky
  model call, and picks up any messages sent meanwhile. The page shows "… is typing" and polls
  `/chat/{id}/thread` until the reply lands; a reply that still fails offers "Try again".
- **Proactive messages** (`scripts/send_daily_messages.py`, run hourly): a persona you talk to a lot may
  text you first when they're free.

## Setup

```bash
uv sync                      # Python 3.11+, installs into .venv
cp .env.example .env         # then fill in the settings below
uv run uvicorn app.main:app --port 8001
```

The database (`data/contxt.sqlite3`) is created on first start, and older databases are migrated
automatically (a backup goes to `data/backups/` first). Milestones are generated once:

```bash
uv run python scripts/generate_milestones.py
```

Personas and skill items are generated on demand. These scripts only pre-fill them:
`scripts/generate_personas.py <target_lang>` and `scripts/generate_skill_items.py <native> <target>`.
Accounts come from invite-code signup at `/signup`, or `scripts/create_user.py`.

### Settings (`.env`, prefix `CONTXT_`)

| Variable | Purpose |
| --- | --- |
| `SESSION_SECRET_KEY` | Signs session cookies - set a long random value |
| `INVITE_CODE_HASHES` | Comma-separated bcrypt hashes of valid signup invite codes |
| `CLAUDE_CLI_PATH` | Absolute path to `claude` (systemd's PATH doesn't include `~/.local/bin`) |
| `CLAUDE_TIMEOUT_SECONDS` | Per-call timeout (default 120) |
| `CLAUDE_MODEL`, `CLAUDE_CHAT_EFFORT` | Model alias and reasoning effort for persona replies |
| `SMTP_*` | Optional email notifications for proactive messages |
| `LINGDIFF_API_URL` | Optional: real typological comparison data to ground curriculum generation |

Every model call runs `claude -p` with **all tools disabled** (`--tools ""`), so a chat message can never
make a persona read files on the server, and each call stays small and fast.

## Deployment (the Pi)

- `deploy/contxt.service`: the web app on `127.0.0.1:8001`.
- `deploy/contxt-daily-messages.{service,timer}`: hourly proactive outreach.
- Public URL: Tailscale Funnel (`sudo tailscale funnel --bg --https=443 http://127.0.0.1:8001`), which
  persists across reboots on its own. `deploy/contxt-tunnel.service` is the older Cloudflare
  quick-tunnel, superseded by Funnel.
- To deploy code changes: `sudo systemctl restart contxt.service`. On startup it migrates the database,
  resets generation jobs interrupted by the restart, and resumes any replies left pending. The hourly
  timer runs whatever code is on disk, so restart the web app promptly after pulling schema changes.
- Logs: `logs/contxt.log` (app and scripts) and `journalctl -u contxt.service` (server).

## Development

```bash
uv run pytest                 # real SQLite per test; a fake LLM - no test ever calls the real CLI
uv run ruff check . && uv run ruff format --check .
uv run mypy --strict app scripts test
```
