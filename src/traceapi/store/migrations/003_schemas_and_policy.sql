-- Schema registry and dataset schema_policy (v3)
CREATE TABLE IF NOT EXISTS schemas (
    id              TEXT PRIMARY KEY,
    dataset_id      TEXT NOT NULL,
    version         INTEGER NOT NULL,
    schema_json     TEXT NOT NULL,
    schema_sha256   TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    FOREIGN KEY (dataset_id) REFERENCES datasets(id) ON DELETE CASCADE,
    UNIQUE (dataset_id, version)
);
CREATE INDEX IF NOT EXISTS idx_schemas_dataset ON schemas(dataset_id);
