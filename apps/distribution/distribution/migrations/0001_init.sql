-- Computer 2 (distribution) schema. All times are UTC RFC 3339 text.

CREATE TABLE scenarios (
    id         TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    seed       INTEGER NOT NULL,
    body_json  TEXT NOT NULL,      -- full scenario document as loaded
    digest     TEXT NOT NULL,
    loaded_at  TEXT NOT NULL
);

CREATE TABLE cells (
    scenario_id  TEXT NOT NULL REFERENCES scenarios(id) ON DELETE CASCADE,
    cell_id      TEXT NOT NULL,
    polygon_json TEXT NOT NULL,
    available    INTEGER NOT NULL CHECK (available IN (0, 1)),
    PRIMARY KEY (scenario_id, cell_id)
);

CREATE TABLE receivers (
    scenario_id  TEXT NOT NULL,
    receiver_id  TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('virtual', 'phone', 'billboard', 'tv', 'radio')),
    cell_id      TEXT NOT NULL,
    x            REAL,
    y            REAL,
    PRIMARY KEY (scenario_id, receiver_id),
    FOREIGN KEY (scenario_id, cell_id) REFERENCES cells(scenario_id, cell_id)
);

-- scenario_snapshot_json freezes topology, availability, receiver mapping and seed
-- for this run. Later scenario edits never rewrite an old result.
CREATE TABLE runs (
    run_id                 TEXT PRIMARY KEY,
    alert_id               TEXT NOT NULL,
    alert_identifier       TEXT NOT NULL,
    alert_xml              TEXT NOT NULL,
    alert_digest           TEXT NOT NULL,
    scenario_id            TEXT NOT NULL,
    scenario_snapshot_json TEXT NOT NULL,
    seed                   INTEGER NOT NULL,
    channels_json          TEXT NOT NULL,
    disabled_cells_json    TEXT NOT NULL,
    sms_mode               TEXT NOT NULL CHECK (sms_mode IN ('mock', 'real')),
    command_digest         TEXT NOT NULL,
    correlation_id         TEXT NOT NULL,
    software_version       TEXT NOT NULL,
    state                  TEXT NOT NULL CHECK (state IN ('accepted', 'running', 'completed', 'stopped', 'failed', 'interrupted')),
    summary                TEXT,
    selected_cells_json    TEXT,
    operational_cells_json TEXT,
    metrics_json           TEXT,
    expires_at             TEXT NOT NULL,
    accepted_at            TEXT NOT NULL,
    started_at             TEXT,
    ended_at               TEXT
);
-- At most one run may be accepted or running at any time.
CREATE UNIQUE INDEX runs_one_active ON runs ((1)) WHERE state IN ('accepted', 'running');

CREATE TABLE run_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id    TEXT NOT NULL UNIQUE,
    run_id      TEXT NOT NULL REFERENCES runs(run_id),
    sequence    INTEGER NOT NULL,
    alert_id    TEXT NOT NULL,
    source      TEXT NOT NULL,
    channel     TEXT,
    receiver_id TEXT,
    event_type  TEXT NOT NULL,
    at          TEXT NOT NULL,
    duration_ms INTEGER,
    status      TEXT NOT NULL,
    error_code  TEXT,
    detail_json TEXT NOT NULL DEFAULT '{}',
    dedupe_key  TEXT UNIQUE,          -- makes repeated receipts a no-op
    UNIQUE (run_id, sequence)
);
CREATE INDEX run_events_receiver ON run_events(receiver_id, id);

CREATE TABLE channel_deliveries (
    id             INTEGER PRIMARY KEY,
    run_id         TEXT NOT NULL REFERENCES runs(run_id),
    channel        TEXT NOT NULL,
    target_id      TEXT NOT NULL,     -- receiver ID, or SMS recipient ID for the sms channel
    state          TEXT NOT NULL CHECK (state IN ('pending', 'attempted', 'displayed', 'completed', 'failed', 'skipped')),
    evidence       TEXT,
    error_code     TEXT,
    attempted_at   TEXT,
    completed_at   TEXT,
    UNIQUE (run_id, channel, target_id)
);

CREATE TABLE sms_recipients (
    id          TEXT PRIMARY KEY,
    label       TEXT NOT NULL,
    phone_e164  TEXT NOT NULL UNIQUE,
    receiver_id TEXT NOT NULL,        -- the simulated phone whose cell decides eligibility
    consent_at  TEXT NOT NULL,
    enabled     INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    created_at  TEXT NOT NULL
);

-- Durable outbox. The uniqueness rule is what prevents duplicate (and duplicate paid) SMS.
CREATE TABLE sms_jobs (
    id                  TEXT PRIMARY KEY,
    run_id              TEXT NOT NULL REFERENCES runs(run_id),
    recipient_id        TEXT NOT NULL REFERENCES sms_recipients(id),
    channel             TEXT NOT NULL DEFAULT 'sms',
    mode                TEXT NOT NULL CHECK (mode IN ('mock', 'real')),
    state               TEXT NOT NULL CHECK (state IN ('mock', 'pending', 'submitting', 'accepted', 'sent',
                            'delivered', 'failed', 'undelivered', 'unknown', 'canceled-before-submit')),
    body                TEXT NOT NULL,
    provider_message_id TEXT,
    raw_status          TEXT,
    error_code          TEXT,
    needs_review        INTEGER NOT NULL DEFAULT 0,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL,
    UNIQUE (run_id, recipient_id, channel)
);

CREATE TABLE sms_attempts (
    id                INTEGER PRIMARY KEY,
    job_id            TEXT NOT NULL REFERENCES sms_jobs(id),
    at                TEXT NOT NULL,
    action            TEXT NOT NULL,   -- submit | reconcile
    raw_status        TEXT,
    normalized_status TEXT NOT NULL,
    error_code        TEXT
);

-- Replay and idempotency record for every authenticated command.
CREATE TABLE accepted_messages (
    message_id  TEXT PRIMARY KEY,
    run_id      TEXT NOT NULL,
    kind        TEXT NOT NULL,
    digest      TEXT NOT NULL,
    accepted_at TEXT NOT NULL
);

CREATE TABLE intake_rejections (
    id         INTEGER PRIMARY KEY,
    at         TEXT NOT NULL,
    code       TEXT NOT NULL,
    message_id TEXT,
    run_id     TEXT
);

CREATE TABLE client_credentials (
    id          TEXT PRIMARY KEY,
    receiver_id TEXT NOT NULL,
    token_hash  TEXT NOT NULL UNIQUE,
    created_at  TEXT NOT NULL,
    revoked_at  TEXT
);
