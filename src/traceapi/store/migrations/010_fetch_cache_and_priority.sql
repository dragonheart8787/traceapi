-- A4: Fetch cache for ETag/Last-Modified
CREATE TABLE IF NOT EXISTS fetch_cache (
    source_id TEXT PRIMARY KEY,
    etag TEXT,
    last_modified TEXT,
    updated_at TEXT NOT NULL
);

-- A2: Run priority and trigger_source
ALTER TABLE runs ADD COLUMN priority INTEGER NOT NULL DEFAULT 1;
ALTER TABLE runs ADD COLUMN trigger_source TEXT;
