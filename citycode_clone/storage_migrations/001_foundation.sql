PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS migration_versions (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    telegram_id INTEGER PRIMARY KEY,
    username TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    created_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS passports (
    telegram_id INTEGER PRIMARY KEY REFERENCES users(telegram_id) ON DELETE RESTRICT,
    passport_id TEXT NOT NULL UNIQUE,
    xp INTEGER NOT NULL CHECK (xp >= 0),
    status TEXT NOT NULL DEFAULT 'GUEST',
    member_until TEXT,
    payload_json TEXT NOT NULL,
    imported_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS referrals (
    invitee_id INTEGER PRIMARY KEY REFERENCES users(telegram_id) ON DELETE RESTRICT,
    inviter_id INTEGER NOT NULL,
    created_at TEXT,
    status TEXT NOT NULL DEFAULT 'legacy_unverified',
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS xp_events (
    source_event_id TEXT PRIMARY KEY,
    telegram_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE RESTRICT,
    event_type TEXT NOT NULL,
    amount INTEGER NOT NULL,
    occurred_at TEXT,
    entity_id TEXT,
    idempotency_key TEXT NOT NULL UNIQUE,
    provenance TEXT NOT NULL DEFAULT 'legacy_snapshot'
);

-- Lossless archive for fields not mapped in this first rehearsal.
-- It is a migration aid, not a second runtime source of truth.
CREATE TABLE IF NOT EXISTS legacy_snapshots (
    snapshot_key TEXT PRIMARY KEY CHECK (snapshot_key = 'bot_state'),
    payload_json TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    imported_at TEXT NOT NULL
);
