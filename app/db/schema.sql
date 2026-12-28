-- Full current schema, applied as-is to a brand-new database. An existing database is brought up
-- to date by the numbered migrations in app/db/connection.py instead (PRAGMA user_version).

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    display_name TEXT NOT NULL,
    -- The language pair the learner is on right now: one of their user_pairs.
    native_lang TEXT NOT NULL,
    target_lang TEXT NOT NULL,
    email TEXT,
    last_proactive_sent_at TEXT,
    -- Daily reminder email at reminder_time (HH:MM) in timezone (NULL: the server's default);
    -- last_reminder_on is the learner's local date of the last one, so it goes out once a day.
    reminder_enabled INTEGER NOT NULL DEFAULT 1,
    reminder_time TEXT NOT NULL DEFAULT '12:00',
    timezone TEXT,
    last_reminder_on TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- Every language pair a learner learns (French -> Japanese and English -> Japanese are two), with the
-- settings that belong to it. A conversation belongs to a pair through its native_lang and its persona's
-- target_lang; progress through the pair's skill items.
-- reading_help: NULL for the language pair's default, 'off', or a reading_help_options key.
CREATE TABLE IF NOT EXISTS user_pairs (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    native_lang TEXT NOT NULL,
    target_lang TEXT NOT NULL,
    -- How well they say they know it (see app/curriculum/levels.py): where their conversations start.
    proficiency TEXT NOT NULL DEFAULT 'beginner'
        CHECK (proficiency IN ('complete_beginner', 'beginner', 'intermediate', 'upper_intermediate', 'advanced')),
    reading_help TEXT,
    -- How picky the corrector is (app/conversation/mistakes.py).
    strictness TEXT NOT NULL DEFAULT 'relaxed' CHECK (strictness IN ('relaxed', 'standard', 'strict')),
    added_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (user_id, native_lang, target_lang)
);

CREATE TABLE IF NOT EXISTS interests (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    topic TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 1.0,
    PRIMARY KEY (user_id, topic)
);

-- Language-independent sequence of communicative milestones; skill_items deliver each one per
-- language pair, and the milestone DAG gates which items are reachable.
CREATE TABLE IF NOT EXISTS milestones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT NOT NULL,
    cefr_level TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS milestone_prerequisites (
    milestone_id INTEGER NOT NULL REFERENCES milestones(id) ON DELETE CASCADE,
    prerequisite_id INTEGER NOT NULL REFERENCES milestones(id) ON DELETE CASCADE,
    PRIMARY KEY (milestone_id, prerequisite_id)
);

-- target_form is only ever target-language text (what a persona models in conversation); notes is
-- English guidance for the model (meaning, usage, the trap for this native language) - never shown
-- to the learner, and never something a persona should recite.
CREATE TABLE IF NOT EXISTS skill_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type TEXT NOT NULL CHECK (type IN ('vocab', 'grammar', 'syntax', 'phonetic', 'register')),
    native_lang TEXT NOT NULL,
    target_lang TEXT NOT NULL,
    milestone_id INTEGER NOT NULL REFERENCES milestones(id),
    target_form TEXT NOT NULL,
    notes TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS skill_item_prerequisites (
    item_id INTEGER NOT NULL REFERENCES skill_items(id) ON DELETE CASCADE,
    prerequisite_id INTEGER NOT NULL REFERENCES skill_items(id) ON DELETE CASCADE,
    PRIMARY KEY (item_id, prerequisite_id)
);

CREATE TABLE IF NOT EXISTS personas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_lang TEXT NOT NULL,
    name TEXT NOT NULL,
    origin TEXT NOT NULL,
    age INTEGER NOT NULL,
    background TEXT NOT NULL,
    physical_description TEXT NOT NULL,
    psychological_profile TEXT NOT NULL,
    social_habits TEXT NOT NULL,
    explanation_style TEXT NOT NULL,
    teaching_philosophy TEXT NOT NULL,
    correction_style TEXT NOT NULL,
    preferred_medium TEXT NOT NULL,
    vocabulary_strictness TEXT NOT NULL,
    cultural_depth TEXT NOT NULL,
    timezone TEXT NOT NULL,
    daily_routine TEXT NOT NULL,
    free_hours_json TEXT NOT NULL,
    is_beginner_teacher INTEGER NOT NULL DEFAULT 0,
    avatar_file TEXT,
    avatar_kind TEXT CHECK (avatar_kind IN ('selfie', 'hobby', 'random'))
);

CREATE TABLE IF NOT EXISTS persona_interests (
    persona_id INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    topic TEXT NOT NULL,
    PRIMARY KEY (persona_id, topic)
);

-- One running relationship summary per (user, persona) pair; last_summarized_message_id is the
-- high-water mark of messages already folded in.
CREATE TABLE IF NOT EXISTS persona_user_memory (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    persona_id INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
    summary TEXT NOT NULL DEFAULT '',
    last_summarized_message_id INTEGER,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (user_id, persona_id)
);

-- fsrs_card_json is an opaque fsrs.Card; due_at/reps/lapses are copied out because they're queried.
CREATE TABLE IF NOT EXISTS user_item_state (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES skill_items(id) ON DELETE CASCADE,
    fsrs_card_json TEXT NOT NULL,
    reps INTEGER NOT NULL DEFAULT 0,
    lapses INTEGER NOT NULL DEFAULT 0,
    last_reviewed_at TEXT,
    due_at TEXT NOT NULL,
    PRIMARY KEY (user_id, item_id)
);

-- A conversation is the learner's one thread with a persona in one of their pairs. Each time it's
-- (re)opened - first contact, or the persona or learner picking it back up later - it gets a fresh
-- model session and a new brief: its topic starts as the brief's and follows the conversation when the
-- subject changes; its engagement topics are fixed by the brief; its target items start from the
-- brief and grow as earlier ones get covered (conversation/replies.py). Replies
-- are produced by a background job: reply_status is 'pending' while one is queued or running, and
-- answered_through_message_id is the newest user message the persona has already replied to.
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    persona_id INTEGER NOT NULL REFERENCES personas(id),
    native_lang TEXT NOT NULL,  -- of the learner's pair; the target is the persona's language
    topic TEXT NOT NULL,
    claude_session_id TEXT,
    target_item_ids_json TEXT NOT NULL,
    engagement_topic_ids_json TEXT NOT NULL DEFAULT '[]',
    is_proactive INTEGER NOT NULL DEFAULT 0,
    reply_status TEXT NOT NULL DEFAULT 'idle' CHECK (reply_status IN ('idle', 'pending', 'failed')),
    reply_error TEXT,
    answered_through_message_id INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),  -- of the current brief
    -- A level set for this conversation alone; NULL: it follows the learner's level in the pair.
    proficiency TEXT
        CHECK (proficiency IN ('complete_beginner', 'beginner', 'intermediate', 'upper_intermediate', 'advanced'))
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    text TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS message_item_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES skill_items(id) ON DELETE CASCADE,
    outcome TEXT NOT NULL CHECK (outcome IN ('correct', 'hesitant', 'incorrect', 'avoided'))
);

-- Target items a persona's message actually used - what "introduced" means for a new item.
CREATE TABLE IF NOT EXISTS message_item_exposures (
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL REFERENCES skill_items(id) ON DELETE CASCADE,
    PRIMARY KEY (message_id, item_id)
);

-- Subjects the user engaged with noticeably more than usual, worth a persona reopening later.
-- surfaced_at is set once a conversation's brief has picked it up ("offer once").
CREATE TABLE IF NOT EXISTS engagement_topics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    topic TEXT NOT NULL,
    valence TEXT NOT NULL CHECK (valence IN ('positive', 'negative')),
    follow_up_note TEXT NOT NULL,
    surfaced_at TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- In-flight (or just-failed) on-demand content generation, keyed e.g. 'personas:jpn' or
-- 'skill_items:fra:jpn:3'. The generated rows themselves are the lasting "done" signal.
-- The kinds of reading help worth offering a learner of target_lang whose native language is native_lang
-- (kana over kanji, stress marks, romanization, IPA, ...), generated once per pair (app/readings/options.py).
-- A pair row with no options means none are useful.
CREATE TABLE IF NOT EXISTS reading_help_pairs (
    native_lang TEXT NOT NULL,
    target_lang TEXT NOT NULL,
    generated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (native_lang, target_lang)
);

CREATE TABLE IF NOT EXISTS reading_help_options (
    native_lang TEXT NOT NULL,
    target_lang TEXT NOT NULL,
    key TEXT NOT NULL,
    position INTEGER NOT NULL,
    label TEXT NOT NULL,
    description TEXT NOT NULL,
    example TEXT NOT NULL,
    instructions TEXT NOT NULL,
    applies_to TEXT NOT NULL CHECK (applies_to IN ('logographs', 'words')),
    display TEXT NOT NULL CHECK (display IN ('above', 'inline')),
    is_default INTEGER NOT NULL DEFAULT 0,
    -- When the instructions were reworked into a full rulebook (app/readings/refine.py); NULL: still the
    -- quick first draft, which the app refines in the background.
    refined_at TEXT,
    PRIMARY KEY (native_lang, target_lang, key),
    FOREIGN KEY (native_lang, target_lang) REFERENCES reading_help_pairs (native_lang, target_lang) ON DELETE CASCADE
);

-- A persona message's reading help of one kind: the text split into spans, each with its help where
-- there is some. spans_json NULL: done, nothing to show.
CREATE TABLE IF NOT EXISTS message_readings (
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    help_key TEXT NOT NULL,
    spans_json TEXT,
    PRIMARY KEY (message_id, help_key)
);

-- The corrector's note under a learner message (conversation/correction.py): kind 'none' records that
-- the message was checked and needed nothing.
CREATE TABLE IF NOT EXISTS message_corrections (
    message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('none', 'fix', 'better', 'praise')),
    corrected TEXT NOT NULL DEFAULT '',
    explanation TEXT NOT NULL DEFAULT ''
);
-- A kind of mistake a learner makes in one language pair (app/conversation/mistakes.py), shared by all
-- its conversations and personas. fsrs_card_json/due_at schedule working on it again, like a skill item.
CREATE TABLE IF NOT EXISTS learner_mistakes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    native_lang TEXT NOT NULL,
    target_lang TEXT NOT NULL,
    label TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    wrong TEXT NOT NULL DEFAULT '',
    "right" TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL DEFAULT 'short' CHECK (stage IN ('short', 'long', 'learned')),
    times_wrong INTEGER NOT NULL DEFAULT 0,
    times_right INTEGER NOT NULL DEFAULT 0,
    fsrs_card_json TEXT NOT NULL,
    due_at TEXT NOT NULL,
    first_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    last_seen_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_learner_mistakes_pair ON learner_mistakes (user_id, native_lang, target_lang, stage);

-- A learner message that got one of their mistakes wrong again, or right.
CREATE TABLE IF NOT EXISTS learner_mistake_events (
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    mistake_id INTEGER NOT NULL REFERENCES learner_mistakes(id) ON DELETE CASCADE,
    outcome TEXT NOT NULL CHECK (outcome IN ('wrong', 'right')),
    PRIMARY KEY (message_id, mistake_id)
);

-- The persona was asked to work on this mistake in its reply to this learner message.
CREATE TABLE IF NOT EXISTS learner_mistake_prompts (
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    mistake_id INTEGER NOT NULL REFERENCES learner_mistakes(id) ON DELETE CASCADE,
    PRIMARY KEY (message_id, mistake_id)
);

CREATE TABLE IF NOT EXISTS message_photos (
    message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    description TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'ready', 'failed')),
    file TEXT,
    error TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_message_photos_created ON message_photos (created_at);

CREATE TABLE IF NOT EXISTS generation_jobs (
    key TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('running', 'failed')),
    started_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    error TEXT
);

CREATE INDEX IF NOT EXISTS idx_skill_items_pair ON skill_items (native_lang, target_lang, milestone_id);
CREATE INDEX IF NOT EXISTS idx_user_item_state_due ON user_item_state (user_id, due_at);
CREATE INDEX IF NOT EXISTS idx_conversations_user ON conversations (user_id, started_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_conversations_thread ON conversations (user_id, persona_id, native_lang);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages (conversation_id, id);
CREATE INDEX IF NOT EXISTS idx_engagement_topics_unsurfaced ON engagement_topics (user_id, surfaced_at);
