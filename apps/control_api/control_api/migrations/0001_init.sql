-- Computer 1 (control) schema. All times are UTC RFC 3339 text.

CREATE TABLE users (
    id            TEXT PRIMARY KEY,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('operator', 'administrator')),
    disabled      INTEGER NOT NULL DEFAULT 0 CHECK (disabled IN (0, 1)),
    created_at    TEXT NOT NULL
);

-- One row per user. confirmed_at IS NULL means enrollment has not been proven
-- with a correct code yet and the credential cannot be used to sign in.
CREATE TABLE mfa_credentials (
    user_id            TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    secret_encrypted   TEXT NOT NULL,   -- AES-256-GCM, key held outside the database
    confirmed_at       TEXT,
    last_accepted_step INTEGER NOT NULL DEFAULT 0,
    created_at         TEXT NOT NULL
);

CREATE TABLE recovery_codes (
    id         INTEGER PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    code_hash  TEXT NOT NULL UNIQUE,
    used_at    TEXT
);

-- kind = 'preauth': password verified only; may enroll/verify MFA and log out.
-- kind = 'full'   : MFA completed; the only kind accepted by protected APIs.
CREATE TABLE sessions (
    token_hash      TEXT PRIMARY KEY,
    user_id         TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL CHECK (kind IN ('preauth', 'full')),
    csrf_token      TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    last_seen_at    TEXT NOT NULL,
    expires_at      TEXT NOT NULL,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    revoked_at      TEXT
);
CREATE INDEX sessions_user ON sessions(user_id);

CREATE TABLE auth_attempts (
    id        INTEGER PRIMARY KEY,
    scope_key TEXT NOT NULL,     -- 'acct:<username>' or 'src:<address>'
    at        TEXT NOT NULL
);
CREATE INDEX auth_attempts_key ON auth_attempts(scope_key, at);

CREATE TABLE alerts (
    id              TEXT PRIMARY KEY,
    identifier      TEXT NOT NULL UNIQUE,
    status          TEXT NOT NULL CHECK (status IN ('draft', 'valid', 'rejected', 'expired')),
    current_version INTEGER NOT NULL,
    created_by      TEXT NOT NULL REFERENCES users(id),
    created_at      TEXT NOT NULL
);

CREATE TABLE alert_versions (
    alert_id      TEXT NOT NULL REFERENCES alerts(id) ON DELETE CASCADE,
    version       INTEGER NOT NULL,
    input_json    TEXT NOT NULL,
    xml           TEXT,            -- NULL when the input could not be serialised
    xml_digest    TEXT,
    issues_json   TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    PRIMARY KEY (alert_id, version)
);

CREATE TABLE dispatches (
    run_id            TEXT PRIMARY KEY,
    idempotency_key   TEXT NOT NULL UNIQUE,
    alert_id          TEXT NOT NULL REFERENCES alerts(id),
    alert_version     INTEGER NOT NULL,
    command_digest    TEXT NOT NULL,
    command_json      TEXT NOT NULL,
    state             TEXT NOT NULL CHECK (state IN ('created', 'accepted', 'unavailable', 'rejected')),
    reject_code       TEXT,
    attempts          INTEGER NOT NULL DEFAULT 0,
    last_status_json  TEXT,
    last_status_at    TEXT,
    created_by        TEXT NOT NULL REFERENCES users(id),
    created_at        TEXT NOT NULL
);

-- Every nonce ever used under a payload key. The primary key is the collision check.
CREATE TABLE nonce_log (
    key_id  TEXT NOT NULL,
    nonce   BLOB NOT NULL,
    used_at TEXT NOT NULL,
    PRIMARY KEY (key_id, nonce)
);

CREATE TABLE audit_events (
    id             INTEGER PRIMARY KEY,
    at             TEXT NOT NULL,
    actor_user_id  TEXT,
    action         TEXT NOT NULL,
    target         TEXT,
    outcome        TEXT NOT NULL,
    correlation_id TEXT,
    detail_json    TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX audit_events_at ON audit_events(at);
