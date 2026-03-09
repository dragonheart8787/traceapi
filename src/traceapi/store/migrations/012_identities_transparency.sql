-- D1: Identity Registry — key bound to org/name/role
CREATE TABLE IF NOT EXISTS identities (
    id              TEXT PRIMARY KEY,
    public_key      TEXT NOT NULL UNIQUE,
    org             TEXT,
    name            TEXT,
    role            TEXT,
    revoked_at       TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_identities_key ON identities(public_key);
CREATE INDEX IF NOT EXISTS idx_identities_revoked ON identities(revoked_at);

-- D2: Proof Transparency Log — append-only index (local WAL)
CREATE TABLE IF NOT EXISTS proof_log (
    seq             INTEGER PRIMARY KEY AUTOINCREMENT,
    proof_id        TEXT NOT NULL,
    proof_sha256    TEXT NOT NULL,
    run_id          TEXT NOT NULL,
    dataset_id      TEXT NOT NULL,
    logged_at       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_proof_log_proof ON proof_log(proof_id);
CREATE INDEX IF NOT EXISTS idx_proof_log_dataset ON proof_log(dataset_id, logged_at);
