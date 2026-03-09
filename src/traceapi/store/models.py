"""SQLAlchemy ORM models for TraceAPI metadata."""

from __future__ import annotations

from sqlalchemy import Column, ForeignKey, ForeignKeyConstraint, Index, Integer, Text
from sqlalchemy.orm import DeclarativeBase, relationship


class Base(DeclarativeBase):
    pass


class SchemaVersion(Base):
    __tablename__ = "schema_version"
    version = Column(Integer, primary_key=True)
    applied_at = Column(Text, nullable=False)


class ApiKey(Base):
    __tablename__ = "api_keys"
    id = Column(Text, primary_key=True)
    name = Column(Text, nullable=False)
    key_hash = Column(Text, nullable=False)
    scopes = Column(Text, nullable=False)
    created_at = Column(Text, nullable=False)
    revoked_at = Column(Text, nullable=True)


class Dataset(Base):
    __tablename__ = "datasets"
    id = Column(Text, primary_key=True)
    name = Column(Text, nullable=False)
    slug = Column(Text, nullable=False, unique=True)
    description = Column(Text, nullable=True)
    created_at = Column(Text, nullable=False)
    updated_at = Column(Text, nullable=False)
    schema_policy = Column(Text, nullable=True, default="warn")  # strict | warn | auto_migrate
    ignore_rules = Column(Text, nullable=True)  # JSON: {"ignore_fields":[], "ignore_regex":[], "significance_threshold":0.0}
    binding = relationship("DatasetBinding", back_populates="dataset", uselist=False, lazy="joined")
    runs = relationship("Run", back_populates="dataset", lazy="select")
    schedules = relationship("Schedule", back_populates="dataset", lazy="select")
    schemas = relationship("DatasetSchema", back_populates="dataset", lazy="select")


class DatasetSchema(Base):
    __tablename__ = "schemas"
    id = Column(Text, primary_key=True)
    dataset_id = Column(Text, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False)
    version = Column(Integer, nullable=False)
    schema_json = Column(Text, nullable=False)
    schema_sha256 = Column(Text, nullable=False)
    created_at = Column(Text, nullable=False)
    dataset = relationship("Dataset", back_populates="schemas")


class Source(Base):
    __tablename__ = "sources"
    id = Column(Text, primary_key=True)
    type = Column(Text, nullable=False)
    config_json = Column(Text, nullable=False)
    created_at = Column(Text, nullable=False)


class FetchCache(Base):
    __tablename__ = "fetch_cache"
    source_id = Column(Text, ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True)
    etag = Column(Text, nullable=True)
    last_modified = Column(Text, nullable=True)
    updated_at = Column(Text, nullable=False)


class StepCache(Base):
    """A5: Step-level cache for partial replay / resume."""
    __tablename__ = "step_cache"
    cache_key = Column(Text, primary_key=True)
    snapshot_hash = Column(Text, nullable=False)
    pipeline_hash = Column(Text, nullable=False)
    step_idx = Column(Integer, nullable=False)
    output_sha256 = Column(Text, nullable=False)
    created_at = Column(Text, nullable=False)


class Pipeline(Base):
    __tablename__ = "pipelines"
    id = Column(Text, primary_key=True)
    version = Column(Integer, primary_key=True)
    name = Column(Text, nullable=False)
    spec_json = Column(Text, nullable=False)
    spec_sha256 = Column(Text, nullable=False)
    created_at = Column(Text, nullable=False)


class DatasetBinding(Base):
    __tablename__ = "dataset_binding"
    dataset_id = Column(Text, ForeignKey("datasets.id", ondelete="CASCADE"), primary_key=True)
    source_id = Column(Text, ForeignKey("sources.id", ondelete="RESTRICT"), nullable=False)
    pipeline_id = Column(Text, nullable=False)
    pipeline_version = Column(Integer, nullable=False)
    active = Column(Integer, nullable=False, default=1)
    created_at = Column(Text, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(
            ["pipeline_id", "pipeline_version"],
            ["pipelines.id", "pipelines.version"],
            ondelete="RESTRICT",
        ),
    )
    dataset = relationship("Dataset", back_populates="binding")


class Schedule(Base):
    __tablename__ = "schedules"
    id = Column(Text, primary_key=True)
    dataset_id = Column(Text, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False)
    cron_expr = Column(Text, nullable=False)
    timezone = Column(Text, nullable=False, default="UTC")
    enabled = Column(Integer, nullable=False, default=1)
    last_run_at = Column(Text, nullable=True)
    next_run_at = Column(Text, nullable=True)
    catch_up = Column(Integer, nullable=False, default=0)
    created_at = Column(Text, nullable=False)
    updated_at = Column(Text, nullable=False)
    dataset = relationship("Dataset", back_populates="schedules")


class Snapshot(Base):
    __tablename__ = "snapshots"
    id = Column(Text, primary_key=True)
    source_id = Column(Text, ForeignKey("sources.id", ondelete="RESTRICT"), nullable=False)
    captured_at = Column(Text, nullable=False)
    raw_sha256 = Column(Text, nullable=False)
    normalized_sha256 = Column(Text, nullable=True)
    raw_ref = Column(Text, nullable=False)
    headers_json = Column(Text, nullable=True)
    fetch_meta_json = Column(Text, nullable=False)


class RunRequest(Base):
    __tablename__ = "run_requests"
    idempotency_key = Column(Text, primary_key=True)
    run_id = Column(Text, nullable=False)
    created_at = Column(Text, nullable=False)


class Run(Base):
    __tablename__ = "runs"
    id = Column(Text, primary_key=True)
    dataset_id = Column(Text, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False)
    pipeline_id = Column(Text, nullable=False)
    pipeline_version = Column(Integer, nullable=False)
    snapshot_id = Column(Text, ForeignKey("snapshots.id", ondelete="SET NULL"), nullable=True)
    status = Column(Text, nullable=False)
    started_at = Column(Text, nullable=False)
    finished_at = Column(Text, nullable=True)
    error_code = Column(Text, nullable=True)
    error_detail = Column(Text, nullable=True)
    run_sha256 = Column(Text, nullable=True)
    lease_owner = Column(Text, nullable=True)
    lease_expires_at = Column(Text, nullable=True)
    retry_count = Column(Integer, nullable=False, default=0)
    max_retries = Column(Integer, nullable=False, default=3)
    idempotency_key = Column(Text, nullable=True)
    parent_proof_id = Column(Text, nullable=True)
    priority = Column(Integer, nullable=False, default=1)  # 4=incident, 3=scheduled, 2=manual, 1=backfill
    trigger_source = Column(Text, nullable=True)  # incident, scheduled, manual, backfill
    __table_args__ = (
        ForeignKeyConstraint(
            ["pipeline_id", "pipeline_version"],
            ["pipelines.id", "pipelines.version"],
            ondelete="RESTRICT",
        ),
        Index("idx_runs_dataset_started", "dataset_id", "started_at"),
        Index("idx_runs_status", "status"),
        Index("idx_runs_lease", "status", "lease_expires_at"),
        Index("idx_runs_idempotency", "idempotency_key"),
    )
    dataset = relationship("Dataset", back_populates="runs")
    steps = relationship("RunStep", back_populates="run", lazy="select")
    artifacts = relationship("Artifact", back_populates="run", lazy="select")
    proof = relationship("Proof", back_populates="run", uselist=False, lazy="select")


class RunStep(Base):
    __tablename__ = "run_steps"
    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(Text, ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    idx = Column(Integer, nullable=False)
    step_name = Column(Text, nullable=False)
    input_sha256 = Column(Text, nullable=True)
    output_sha256 = Column(Text, nullable=True)
    logs_sha256 = Column(Text, nullable=True)
    status = Column(Text, nullable=False)
    started_at = Column(Text, nullable=False)
    finished_at = Column(Text, nullable=True)
    duration_ms = Column(Integer, nullable=True)
    bytes_processed = Column(Integer, nullable=True, default=0)
    run = relationship("Run", back_populates="steps")


class Artifact(Base):
    __tablename__ = "artifacts"
    id = Column(Text, primary_key=True)
    run_id = Column(Text, ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    type = Column(Text, nullable=False)
    sha256 = Column(Text, nullable=False)
    ref = Column(Text, nullable=False)
    size_bytes = Column(Integer, nullable=False)
    created_at = Column(Text, nullable=False)
    run = relationship("Run", back_populates="artifacts")


class Signature(Base):
    __tablename__ = "signatures"
    id = Column(Text, primary_key=True)
    public_key = Column(Text, nullable=False)
    algorithm = Column(Text, nullable=False, default="ed25519")
    signature = Column(Text, nullable=False)
    signed_data = Column(Text, nullable=False)
    created_at = Column(Text, nullable=False)


class Proof(Base):
    __tablename__ = "proofs"
    id = Column(Text, primary_key=True)
    run_id = Column(Text, ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    snapshot_id = Column(Text, ForeignKey("snapshots.id", ondelete="RESTRICT"), nullable=False)
    proof_sha256 = Column(Text, nullable=False)
    visibility = Column(Text, nullable=False)
    evidence_level = Column(Integer, nullable=False, default=2)
    signature_id = Column(Text, ForeignKey("signatures.id", ondelete="SET NULL"), nullable=True)
    toolchain_lock_sha256 = Column(Text, nullable=True)
    created_at = Column(Text, nullable=False)
    run = relationship("Run", back_populates="proof")


class Diff(Base):
    __tablename__ = "diffs"
    id = Column(Text, primary_key=True)
    dataset_id = Column(Text, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False)
    from_run_id = Column(Text, ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    to_run_id = Column(Text, ForeignKey("runs.id", ondelete="CASCADE"), nullable=False)
    diff_type = Column(Text, nullable=False)
    diff_sha256 = Column(Text, nullable=False)
    diff_ref = Column(Text, nullable=False)
    created_at = Column(Text, nullable=False)


class StoragePolicy(Base):
    __tablename__ = "storage_policies"
    id = Column(Text, primary_key=True)
    dataset_id = Column(Text, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=True)
    artifact_type = Column(Text, nullable=True)
    retention_days = Column(Integer, nullable=True)
    max_runs = Column(Integer, nullable=True)
    compress = Column(Integer, nullable=False, default=0)
    created_at = Column(Text, nullable=False)


class Webhook(Base):
    __tablename__ = "webhooks"
    id = Column(Text, primary_key=True)
    dataset_id = Column(Text, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=True)
    url = Column(Text, nullable=False)
    secret = Column(Text, nullable=True)
    events = Column(Text, nullable=False, default="change,drift,failure")
    enabled = Column(Integer, nullable=False, default=1)
    created_at = Column(Text, nullable=False)


class Alert(Base):
    __tablename__ = "alerts"
    id = Column(Text, primary_key=True)
    dataset_id = Column(Text, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False)
    run_id = Column(Text, nullable=True)
    proof_id = Column(Text, nullable=True)
    alert_type = Column(Text, nullable=False)
    severity = Column(Text, nullable=False, default="info")
    title = Column(Text, nullable=False)
    detail = Column(Text, nullable=True)
    acknowledged = Column(Integer, nullable=False, default=0)
    feedback = Column(Text, nullable=True)  # 'important' | 'noise' | null
    created_at = Column(Text, nullable=False)


class AuditTrail(Base):
    __tablename__ = "audit_trail"
    id = Column(Integer, primary_key=True, autoincrement=True)
    dataset_id = Column(Text, ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False)
    action = Column(Text, nullable=False)
    at = Column(Text, nullable=False)
    details = Column(Text, nullable=True)


class Identity(Base):
    """D1: Identity Registry — key bound to org/name/role."""
    __tablename__ = "identities"
    id = Column(Text, primary_key=True)
    public_key = Column(Text, nullable=False, unique=True)
    org = Column(Text, nullable=True)
    name = Column(Text, nullable=True)
    role = Column(Text, nullable=True)
    revoked_at = Column(Text, nullable=True)
    created_at = Column(Text, nullable=False)
    updated_at = Column(Text, nullable=False)


class ProofLog(Base):
    """D2: Proof Transparency Log — append-only index."""
    __tablename__ = "proof_log"
    seq = Column(Integer, primary_key=True, autoincrement=True)
    proof_id = Column(Text, nullable=False)
    proof_sha256 = Column(Text, nullable=False)
    run_id = Column(Text, nullable=False)
    dataset_id = Column(Text, nullable=False)
    logged_at = Column(Text, nullable=False)


class Endorsement(Base):
    __tablename__ = "endorsements"
    id = Column(Text, primary_key=True)
    proof_id = Column(Text, ForeignKey("proofs.id", ondelete="CASCADE"), nullable=False)
    endorser_key = Column(Text, nullable=False)
    endorser_name = Column(Text, nullable=True)
    signature = Column(Text, nullable=False)
    comment = Column(Text, nullable=True)
    trust_score = Column(Text, nullable=False, default="1.0")
    created_at = Column(Text, nullable=False)
