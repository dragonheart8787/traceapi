-- A5: Step-level cache for partial replay / resume
-- Key: (snapshot_hash, pipeline_hash, step_idx) -> output_sha256
CREATE TABLE IF NOT EXISTS step_cache (
    cache_key TEXT PRIMARY KEY,
    snapshot_hash TEXT NOT NULL,
    pipeline_hash TEXT NOT NULL,
    step_idx INTEGER NOT NULL,
    output_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_step_cache_lookup ON step_cache(snapshot_hash, pipeline_hash, step_idx);
