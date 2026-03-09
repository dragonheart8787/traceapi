PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- ===================== Meta =====================

CREATE TABLE IF NOT EXISTS schema_version (
    version     INTEGER NOT NULL,
    applied_at  TEXT NOT NULL
);

INSERT OR IGNORE INTO schema_version (version, applied_at)
    SELECT 2, datetime('now') WHERE NOT EXISTS (SELECT 1 FROM schema_version);

-- ===================== Auth =====================

CREATE TABLE IF NOT EXISTS api_keys (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    key_hash    TEXT NOT NULL,
    scopes      TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    revoked_at  TEXT
);

-- ===================== Domain Objects =====================

CREATE TABLE IF NOT EXISTS datasets (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    slug        TEXT NOT NULL UNIQUE,
    description TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sources (
    id          TEXT PRIMARY KEY,
    type        TEXT NOT NULL,
    config_json TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pipelines (
    id          TEXT NOT NULL,
    version     INTEGER NOT NULL,
    name        TEXT NOT NULL,
    spec_json   TEXT NOT NULL,
    spec_sha256 TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    PRIMARY KEY (id, version)
);

CREATE TABLE IF NOT EXISTS dataset_binding (
    dataset_id       TEXT NOT NULL,
    source_id        TEXT NOT NULL,
    pipeline_id      TEXT NOT NULL,
    pipeline_version INTEGER NOT NULL,
    active           INTEGER NOT NULL DEFAULT 1,
    created_at       TEXT NOT NULL,
    PRIMARY KEY (dataset_id),
    FOREIGN KEY (dataset_id) REFERENCES datasets(id) ON DELETE CASCADE,
    FOREIGN KEY (source_id) REFERENCES sources(id) ON DELETE RESTRICT,
    FOREIGN KEY (pipeline_id, pipeline_version) REFERENCES pipelines(id, version) ON DELETE RESTRICT
);

-- ===================== Scheduling =====================

CREATE TABLE IF NOT EXISTS schedules (
    id              TEXT PRIMARY KEY,
    dataset_id      TEXT NOT NULL,
    cron_expr       TEXT NOT NULL,
    timezone        TEXT NOT NULL DEFAULT 'UTC',
    enabled         INTEGER NOT NULL DEFAULT 1,
    last_run_at     TEXT,
    next_run_at     TEXT,
    catch_up        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    FOREIGN KEY (dataset_id) REFERENCES datasets(id) ON DELETE CASCADE
);

-- ===================== Execution / Evidence =====================

CREATE TABLE IF NOT EXISTS snapshots (
    id                TEXT PRIMARY KEY,
    source_id         TEXT NOT NULL,
    captured_at       TEXT NOT NULL,
    raw_sha256        TEXT NOT NULL,
    normalized_sha256 TEXT,
    raw_ref           TEXT NOT NULL,
    headers_json      TEXT,
    fetch_meta_json   TEXT NOT NULL,
    FOREIGN KEY (source_id) REFERENCES sources(id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS run_requests (
    idempotency_key TEXT PRIMARY KEY,
    run_id          TEXT NOT NULL,
    created_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id               TEXT PRIMARY KEY,
    dataset_id       TEXT NOT NULL,
    pipeline_id      TEXT NOT NULL,
    pipeline_version INTEGER NOT NULL,
    snapshot_id      TEXT,
    status           TEXT NOT NULL,
    started_at       TEXT NOT NULL,
    finished_at      TEXT,
    error_code       TEXT,
    error_detail     TEXT,
    run_sha256       TEXT,
    lease_owner      TEXT,
    lease_expires_at TEXT,
    retry_count      INTEGER NOT NULL DEFAULT 0,
    max_retries      INTEGER NOT NULL DEFAULT 3,
    idempotency_key  TEXT,
    parent_proof_id  TEXT,
    FOREIGN KEY (dataset_id) REFERENCES datasets(id) ON DELETE CASCADE,
    FOREIGN KEY (pipeline_id, pipeline_version) REFERENCES pipelines(id, version) ON DELETE RESTRICT,
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS run_steps (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        TEXT NOT NULL,
    idx           INTEGER NOT NULL,
    step_name     TEXT NOT NULL,
    input_sha256  TEXT,
    output_sha256 TEXT,
    logs_sha256   TEXT,
    status        TEXT NOT NULL,
    started_at    TEXT NOT NULL,
    finished_at   TEXT,
    duration_ms   INTEGER,
    bytes_processed INTEGER DEFAULT 0,
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS artifacts (
    id          TEXT PRIMARY KEY,
    run_id      TEXT NOT NULL,
    type        TEXT NOT NULL,
    sha256      TEXT NOT NULL,
    ref         TEXT NOT NULL,
    size_bytes  INTEGER NOT NULL,
    created_at  TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE
);

-- ===================== Proof / Diff / Signatures =====================

CREATE TABLE IF NOT EXISTS signatures (
    id          TEXT PRIMARY KEY,
    public_key  TEXT NOT NULL,
    algorithm   TEXT NOT NULL DEFAULT 'ed25519',
    signature   TEXT NOT NULL,
    signed_data TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS proofs (
    id              TEXT PRIMARY KEY,
    run_id          TEXT NOT NULL,
    snapshot_id     TEXT NOT NULL,
    proof_sha256    TEXT NOT NULL,
    visibility      TEXT NOT NULL,
    evidence_level  INTEGER NOT NULL DEFAULT 2,
    signature_id    TEXT,
    created_at      TEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES runs(id) ON DELETE CASCADE,
    FOREIGN KEY (snapshot_id) REFERENCES snapshots(id) ON DELETE RESTRICT,
    FOREIGN KEY (signature_id) REFERENCES signatures(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS diffs (
    id          TEXT PRIMARY KEY,
    dataset_id  TEXT NOT NULL,
    from_run_id TEXT NOT NULL,
    to_run_id   TEXT NOT NULL,
    diff_type   TEXT NOT NULL,
    diff_sha256 TEXT NOT NULL,
    diff_ref    TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    FOREIGN KEY (dataset_id) REFERENCES datasets(id) ON DELETE CASCADE,
    FOREIGN KEY (from_run_id) REFERENCES runs(id) ON DELETE CASCADE,
    FOREIGN KEY (to_run_id) REFERENCES runs(id) ON DELETE CASCADE
);

-- ===================== Storage Policies =====================

CREATE TABLE IF NOT EXISTS storage_policies (
    id              TEXT PRIMARY KEY,
    dataset_id      TEXT,
    artifact_type   TEXT,
    retention_days  INTEGER,
    max_runs        INTEGER,
    compress        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    FOREIGN KEY (dataset_id) REFERENCES datasets(id) ON DELETE CASCADE
);

-- ===================== Indexes =====================

CREATE INDEX IF NOT EXISTS idx_runs_dataset_started ON runs(dataset_id, started_at);
CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status);
CREATE INDEX IF NOT EXISTS idx_runs_lease ON runs(status, lease_expires_at);
CREATE INDEX IF NOT EXISTS idx_runs_idempotency ON runs(idempotency_key);
CREATE INDEX IF NOT EXISTS idx_artifacts_run_type ON artifacts(run_id, type);
CREATE INDEX IF NOT EXISTS idx_proofs_run ON proofs(run_id);
CREATE INDEX IF NOT EXISTS idx_diffs_dataset ON diffs(dataset_id);
CREATE INDEX IF NOT EXISTS idx_snapshots_source ON snapshots(source_id, captured_at);
CREATE INDEX IF NOT EXISTS idx_schedules_next ON schedules(enabled, next_run_at);
