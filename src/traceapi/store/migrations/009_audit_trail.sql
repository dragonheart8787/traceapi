-- Append-only audit trail (decoupled from dataset.description for high-write scenarios)
CREATE TABLE IF NOT EXISTS audit_trail (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    dataset_id  TEXT NOT NULL,
    action      TEXT NOT NULL,
    at          TEXT NOT NULL,
    details     TEXT,
    FOREIGN KEY (dataset_id) REFERENCES datasets(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_audit_trail_dataset_at ON audit_trail(dataset_id, at);
