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
  They're native speakers from places where the language is natively spoken, with at most one fluent
  non-native exception per roster. Each keeps a private, lossy memory of every user it talks to
  (`persona/memory.py`).
- **One thread per persona** (per language pair, like a messaging app): "New conversation" goes to
  someone the learner hasn't met yet, then to whoever they've talked with least recently. Picking a
  thread back up gives it a new brief (topic, target items) and a fresh model session that starts from
  the thread's latest messages, so sessions stay small.
- **Immersion rules** (`app/conversation/prompt.py`): regular personas write only in the target language,
  at the learner's CEFR level (pitched just above what the learner's own messages show), and never
  translate or explain grammar. The prompt also says why they're talking: the learner should understand,
  come away able to say a little more, and enjoy the language. And it says how a native friend helps them
  learn: echo what they meant correctly, ask questions whose answer needs the form they got wrong, stay
  with what they're trying to say, set up moments for the phrases the learner needs, and share
  expressions and culture. Every reply also goes through a
  quick review pass (`conversation/review.py`) that rewrites anything that slips into another language or
  reads like a lesson. The beginner-teacher may switch to the learner's language to explain. Personas
  never ask the learner to repeat themselves (they can reread the thread); they ask what they meant.
- **Corrector** (`app/conversation/correction.py`): a third voice outside the conversation. Alongside
  the turn assessment, a judge call may add a small note under a learner message: the message as a
  native speaker would write it, plus one short line in the learner's language on a single point
  (mistakes recur, so one thing at a time), or a word of encouragement when they correctly reuse
  something an earlier note showed them, or get right a mistake they used to make. What counts as a
  mistake is the pair's **strictness**, set in Settings: relaxed (the default - real mistakes only,
  accents, capitals, punctuation and typos let go), standard (also spelling and accents that change the
  word) or strict (everything a careful native writer would fix). In the teacher's thread the message is
  checked the same way but gets no note: correcting is the teacher's job.
- **Mistakes** (`app/conversation/mistakes.py`): the same corrector call lists every mistake in the
  message, under a stable English label, and which of the learner's earlier mistakes it gets right. Each
  kind of mistake is recorded once per pair (shared by all its personas) with an FSRS card. A new one
  (short-term) shapes the persona's replies to the next few learner messages: use the right form
  itself and end with a question whose natural answer needs it, until the learner gets it right. Made
  again, it becomes long-term: when nothing fresher needs working on, a persona works on one that's due,
  at most once every few learner messages, and it counts as learned once FSRS expects it to stay right
  for three weeks (one more slip puts it back). Personas never point the mistake out; the teacher may.
  Every persona's prompt also lists the learner's recurring mistakes.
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
  standing thread keep teaching. The same judge call tracks the subject: a conversation starts around one
  of the learner's interests (the label next to the persona's name), and when the learner moves it
  elsewhere, the label follows and the persona is told to go along rather than steer back.
- **Levels** (`app/curriculum/levels.py`): each pair has a level the learner picks at signup or when
  adding the pair, and can change in Settings - complete beginner (first conversation with the teacher),
  beginner (A1-A2), intermediate (B1), upper intermediate (B2), advanced (C1-C2). It's a starting point:
  milestones below it count as known (no content generated for them, nothing new from them, and they
  don't hold back later ones), and progress takes the learner past it. A conversation can also be set to
  a level of its own (the bars in its header): it then stays within that level - new items and reviews
  only from milestones up to it, the persona and corrector pitched at it - and its targets are re-picked
  when the level changes. What the learner has seen, practised and has due stays one record per pair,
  shared by all its conversations, whatever their levels.
- **Several language pairs** (`app/routes/languages.py`): a learner can add any pair of languages the
  app knows - French -> Japanese and English -> Japanese are two pairs, as is English -> Spanish. Each
  pair has its own conversations, curriculum progress, level, reading help and teacher thread
  (`user_pairs`; a conversation records its pair's native language, the target being its persona's).
  Personas belong to a target language, so pairs with the same target share them, and a persona's
  memory of the learner too. `users.native_lang`/`target_lang` are the pair they're on; the conversation
  list shows only that pair's conversations, with a tab per pair to switch (a dot marks one where
  someone's waiting). Work on a conversation (replies, reading help, proactive messages) always uses the
  conversation's own pair, whichever one the learner is on.
- **Reading help** (`app/readings/`): what helps depends on the language pair, so the options are
  generated once per pair by the model (`readings/options.py`) and the learner picks one in Settings, or
  none. For example: kana over kanji, romaji or IPA for Japanese; stress marks, a transliteration or IPA
  for Russian; harakat, Arabizi or a scholarly romanization for Arabic. Transliterations follow the
  learner's own spelling habits (French-style for a French speaker), and none is offered into a script
  they already read the language in. Each persona message gets the chosen help in the background, right
  after it's delivered (`readings/fill.py`); switching options fills in the conversation's recent
  messages. The code finds the pieces that get help and checks the model's answer: parts must join back
  into the exact text, and inline help (stress or vowel marks) may only add marks. Shown above the words
  (`<ruby>`), or in place for inline marks; a liaison tie joins its two words without the space.
  The options' first-draft instructions come from one quick call, so learners can pick help right away;
  in the background each option's instructions are then refined into a full rulebook
  (`readings/refine.py`: draft with every case, exception and notation spelled out, try it on tricky
  messages, review the results and fix the rules), once per pair for all its learners, and recent
  messages get their help again with the new rules.
- **Pages** (`frontend/`, view helpers in `app/routes/display.py`): server-rendered Jinja2 with one small
  script for the chat (optimistic send, Enter to send / Shift+Enter for a new line, polling while a reply
  is on its way). Full-screen on phones, light/dark following the system. The conversation list marks
  whose turn it is and who's around now; the chat groups messages by sender and day, with local times.
  A conversation can be deleted (after a confirmation): its messages go, the learner's progress stays,
  and optionally the persona forgets what it knew about them.
- **Replies are background jobs** (`conversation/replies.py`): sending a message stores it and returns
  immediately. One job per conversation (claimed atomically in SQLite) writes the reply, retries a flaky
  model call, and picks up any messages sent meanwhile. The page shows "… is typing" and polls
  `/chat/{id}/thread` until the reply lands; a reply that still fails offers "Try again".
- **Pictures** (`app/images/`, Google Gemini `gemini-nano-banana-3`, off unless `IMAGES_ENABLED`): every
  persona gets one avatar (a selfie, a hobby photo or something random - Claude describes it from their
  character sheet), shared by all learners. In conversation, when a photo is welcome, the turn reminder
  lets the persona end its message with `[photo: …]`; the marker is taken out and the photo made in the
  background (the thread shows a placeholder, then a photo bubble). A selfie avatar is sent along as a
  reference so the persona looks the same. Everything shares one style (`images/prompts.py`: cute,
  colorful pixel art, no text) and is reduced to 128x128 pixel art (`images/pixel.py`, a few KB each).
  Limits: `PHOTOS_PER_USER_PER_DAY`, and `PHOTO_MIN_MESSAGES_BETWEEN` persona messages in a conversation
  since its last photo. Only the persona's description of the picture is sent to Google, never learner
  messages. Files live in `data/images/` (on the Pi, a symlink to the external drive):
  `personas/<target>/<id>-<name>/avatar.png` and
  `chats/<native>-<target>/user-<id>/<persona-id>-<name>/msg-<message-id>.png`; deleting a conversation
  deletes its photos. Served only to logged-in users, a conversation's photos only to its learner.
- **Proactive messages** (`scripts/send_daily_messages.py`, run hourly): a persona you talk to a lot may
  text you first, in your thread with them, when they're free. Never a persona whose last message you
  haven't answered, and no new outreach until you've written something since the previous one.
- **Daily reminder email** (`app/notifications/reminders.py`): once a day at the learner's chosen time
  (noon in the server's timezone by default), an email says who's waiting for a reply, or nudges them
  back. A loop inside the web app checks every minute; each day's send is claimed in the database first,
  so it goes out once. One missed while the app was down still goes out within 3 hours.
- **Settings** (`/settings`, `app/routes/settings.py`): display name, email, reminder on/off, time and
  timezone, the level, correction strictness and reading help for the current language pair, and a "send me
  a test email" button.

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
`scripts/generate_personas.py <target_lang>`, `scripts/generate_skill_items.py <native> <target>` and
`scripts/generate_reading_help.py <native> <target>` (which also regenerates a pair's reading-help options).
`scripts/refine_reading_help.py <native> <target>` refines a pair's reading-help rules now (`--key`,
`--redo`), or stores hand-checked ones with `--key <option> --instructions-file <file>`; those live in
`app/readings/rules/` (`<native>-<target>-<key>.txt`, e.g. the English->French liaison rules, 96% of
words right on a hand-checked set). To measure reading help for any pair against a hand-checked answer
key, or compare models and instructions, see `eval/reading_help/README.md` (manual only, never run by the app).
To compare how well two versions of the persona prompts teach, see `eval/persona_pedagogy/README.md` (also
manual only).
`scripts/generate_avatars.py <target_lang>` makes missing persona avatars (`--persona-id`, `--kind`,
`--redo`, `--limit`; each is a paid Gemini call).
Accounts come from invite-code signup at `/signup`, or `scripts/create_user.py`.

### Settings (`.env`, prefix `CONTXT_`)

| Variable | Purpose |
| --- | --- |
| `SESSION_SECRET_KEY` | Signs session cookies - set a long random value |
| `INVITE_CODE_HASHES` | Comma-separated bcrypt hashes of valid signup invite codes |
| `CLAUDE_CLI_PATH` | Absolute path to `claude` (systemd's PATH doesn't include `~/.local/bin`) |
| `CLAUDE_TIMEOUT_SECONDS` | Per-call timeout (default 120) |
| `CLAUDE_CHAT_MODEL`, `CLAUDE_CHAT_EFFORT` | Model (alias or full id) and effort for persona replies (default `opus`, `low`) |
| `CLAUDE_JUDGE_MODEL`, `CLAUDE_JUDGE_EFFORT` | The same for every other check and generation (default `opus`, `low`; some calls ask for more effort themselves) |
| `READING_HELP_MODEL`, `READING_HELP_EFFORT`, `READING_HELP_TIMEOUT_SECONDS` | Annotating messages with reading help and refining its rules (default `opus`, `high`, 600 s) |
| `SMTP_*` | Daily reminder emails (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_ADDRESS`; STARTTLS, e.g. Gmail on 587 with an app password). Without them no email is sent and a warning is logged |
| `PUBLIC_URL` | The address learners use, for links in emails |
| `DEFAULT_TIMEZONE` | Learners' timezone until they pick one in Settings (default: the server's) |
| `LINGDIFF_API_URL` | Optional: real typological comparison data to ground curriculum generation |
| `IMAGES_ENABLED`, `GEMINI_API_KEY` | Persona avatars and photos (both needed); `GEMINI_IMAGE_MODEL` (default `gemini-nano-banana-3`) |
| `MISTAKE_SHORT_TERM_MESSAGES`, `MISTAKE_LONG_TERM_EVERY`, `MISTAKE_LEARNED_STABILITY_DAYS` | Mistakes: how many learner messages a new one is worked on (3), learner messages between practising recurring ones (4), FSRS stability that counts as learned (21 days) |
| `PHOTOS_PER_USER_PER_DAY`, `PHOTO_MIN_MESSAGES_BETWEEN` | Photo limits (default 20 a day; 6 persona messages between photos) |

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
