-- Webhooks for external notification + Alerts for change tracking (v5)

CREATE TABLE IF NOT EXISTS webhooks (
    id          TEXT PRIMARY KEY,
    dataset_id  TEXT,
    url         TEXT NOT NULL,
    secret      TEXT,
    events      TEXT NOT NULL DEFAULT 'change,drift,failure',
    enabled     INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL,
    FOREIGN KEY (dataset_id) REFERENCES datasets(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS alerts (
    id          TEXT PRIMARY KEY,
    dataset_id  TEXT NOT NULL,
    run_id      TEXT,
    proof_id    TEXT,
    alert_type  TEXT NOT NULL,
    severity    TEXT NOT NULL DEFAULT 'info',
    title       TEXT NOT NULL,
    detail      TEXT,
    acknowledged INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL,
    FOREIGN KEY (dataset_id) REFERENCES datasets(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_alerts_dataset ON alerts(dataset_id, created_at);
CREATE INDEX IF NOT EXISTS idx_alerts_unread ON alerts(acknowledged, created_at);
CREATE INDEX IF NOT EXISTS idx_webhooks_dataset ON webhooks(dataset_id);
