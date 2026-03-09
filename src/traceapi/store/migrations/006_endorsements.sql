-- Evidence Network: proof endorsements / cross-references (v6)

CREATE TABLE IF NOT EXISTS endorsements (
    id              TEXT PRIMARY KEY,
    proof_id        TEXT NOT NULL,
    endorser_key    TEXT NOT NULL,
    endorser_name   TEXT,
    signature       TEXT NOT NULL,
    comment         TEXT,
    trust_score     REAL NOT NULL DEFAULT 1.0,
    created_at      TEXT NOT NULL,
    FOREIGN KEY (proof_id) REFERENCES proofs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_endorsements_proof ON endorsements(proof_id);
