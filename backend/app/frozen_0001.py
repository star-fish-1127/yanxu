"""Frozen 0001 schema. Never import current application models here."""
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def uid() -> uuid.UUID:
    return uuid.uuid4()


def now() -> datetime:
    return datetime.now(timezone.utc)


class FrozenBase(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, nullable=False)


class Security(FrozenBase, TimestampMixin):
    __tablename__ = "security"
    __table_args__ = (UniqueConstraint("market", "code", "counter", name="uq_security_market_code_counter"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    issuer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uid, nullable=False)
    market: Mapped[str] = mapped_column(String(16), default="HKEX", nullable=False)
    code: Mapped[str] = mapped_column(String(5), nullable=False)
    counter: Mapped[str] = mapped_column(String(16), default="HKD", nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="HKD", nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class SecurityAlias(FrozenBase):
    __tablename__ = "security_alias"
    __table_args__ = (Index("ix_security_alias_normalized", "normalized"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    security_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security.id", ondelete="CASCADE"), nullable=False)
    alias: Mapped[str] = mapped_column(String(160), nullable=False)
    normalized: Mapped[str] = mapped_column(String(160), nullable=False)


class Source(FrozenBase, TimestampMixin):
    __tablename__ = "source"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    security_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("security.id", ondelete="CASCADE"))
    url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    archive_path: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    locator: Mapped[str] = mapped_column(Text, default="", nullable=False)
    published_at: Mapped[date | None] = mapped_column(Date)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="linked", nullable=False)
    raw: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)


class Quote(FrozenBase):
    __tablename__ = "quote"
    __table_args__ = (UniqueConstraint("security_id", "quoted_at", "source_id", name="uq_quote_security_time_source"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    security_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security.id", ondelete="CASCADE"), nullable=False)
    quoted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    price: Mapped[float] = mapped_column(Numeric(38, 18), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="HKD", nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source.id"))
    fx_rate: Mapped[float | None] = mapped_column(Numeric(38, 18))
    fx_direction: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, nullable=False)


class Fact(FrozenBase):
    __tablename__ = "fact"
    __table_args__ = (Index("ix_fact_security_metric_period", "security_id", "metric", "period_end", "known_at"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    security_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security.id", ondelete="CASCADE"), nullable=False)
    metric: Mapped[str] = mapped_column(String(120), nullable=False)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    period_label: Mapped[str] = mapped_column(String(80), nullable=False)
    basis: Mapped[str] = mapped_column(String(120), nullable=False)
    value: Mapped[float | None] = mapped_column(Numeric(38, 18))
    original_value: Mapped[str | None] = mapped_column(Text)
    unit: Mapped[str] = mapped_column(String(40), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source.id"))
    known_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    evidence_type: Mapped[str] = mapped_column(String(32), default="disclosed", nullable=False)
    missing_reason: Mapped[str | None] = mapped_column(Text)


class AgentProfile(FrozenBase):
    __tablename__ = "agent_profile"
    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    executable: Mapped[str] = mapped_column(Text, default="", nullable=False)
    detected_version: Mapped[str | None] = mapped_column(String(120))
    capabilities: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    last_check: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(40), default="unchecked", nullable=False)
    auth_status: Mapped[str] = mapped_column(String(40), default="unknown", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Job(FrozenBase, TimestampMixin):
    __tablename__ = "job"
    __table_args__ = (Index("ix_job_state_created", "state", "created_at"), Index("ix_job_security_kind_state", "security_id", "kind", "state"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    security_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security.id"), nullable=False)
    initiating_user: Mapped[str] = mapped_column(String(80), default="local-user", nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    as_of: Mapped[date] = mapped_column(Date, nullable=False)
    engine: Mapped[str | None] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(32), default="auto", nullable=False)
    focus: Mapped[str] = mapped_column(Text, default="", nullable=False)
    target_return: Mapped[float] = mapped_column(Numeric(12, 8), default=0.10, nullable=False)
    margin_required: Mapped[float] = mapped_column(Numeric(12, 8), default=0.20, nullable=False)
    base_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("research_version.id", use_alter=True, name="fk_job_base_version"))
    request: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    state: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    run_token: Mapped[str | None] = mapped_column(String(64))
    parent_job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("job.id"))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    retryable: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("research_version.id", use_alter=True, name="fk_job_version"))


class JobEvent(FrozenBase):
    __tablename__ = "job_event"
    __table_args__ = (UniqueConstraint("job_id", "seq", name="uq_job_event_seq"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("job.id", ondelete="CASCADE"), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, nullable=False)


class ResearchVersion(FrozenBase, TimestampMixin):
    __tablename__ = "research_version"
    __table_args__ = (UniqueConstraint("security_id", "number", name="uq_research_version_security_number"), Index("ix_version_security_status_number", "security_id", "status", "number"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    security_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security.id"), nullable=False)
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("job.id"))
    base_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("research_version.id"))
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    as_of: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="draft", nullable=False)
    inputs: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    model_version: Mapped[str] = mapped_column(String(120), nullable=False)
    skill_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_ids: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    summary: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    comparison_basis: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Forecast(FrozenBase):
    __tablename__ = "forecast"
    __table_args__ = (Index("ix_forecast_version_scenario_period", "version_id", "scenario", "period"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"), nullable=False)
    scenario: Mapped[str] = mapped_column(String(16), nullable=False)
    period: Mapped[str] = mapped_column(String(32), nullable=False)
    metric: Mapped[str] = mapped_column(String(80), nullable=False)
    value: Mapped[float | None] = mapped_column(Numeric(38, 18))
    unit: Mapped[str] = mapped_column(String(40), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    basis: Mapped[str] = mapped_column(String(120), default="assumption", nullable=False)


class Valuation(FrozenBase):
    __tablename__ = "valuation"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"), nullable=False)
    scenario: Mapped[str] = mapped_column(String(16), default="base", nullable=False)
    method: Mapped[str] = mapped_column(String(80), nullable=False)
    value: Mapped[float | None] = mapped_column(Numeric(38, 18))
    currency: Mapped[str] = mapped_column(String(8), default="HKD", nullable=False)
    basis: Mapped[str] = mapped_column(Text, default="", nullable=False)


class Holding(FrozenBase):
    __tablename__ = "holding"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"), nullable=False)
    scenario: Mapped[str] = mapped_column(String(16), nullable=False)
    irr: Mapped[float | None] = mapped_column(Numeric(38, 18))
    cumulative_return: Mapped[float | None] = mapped_column(Numeric(38, 18))
    max_price: Mapped[float | None] = mapped_column(Numeric(38, 18))
    exit_value: Mapped[float | None] = mapped_column(Numeric(38, 18))
    cashflows: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    basis: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)


class Signal(FrozenBase):
    __tablename__ = "signal"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"), nullable=False)
    quote_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("quote.id"))
    rule: Mapped[str] = mapped_column(String(80), nullable=False)
    threshold: Mapped[str | None] = mapped_column(Text)
    observed: Mapped[str | None] = mapped_column(Text)
    evidence_expiry: Mapped[date | None] = mapped_column(Date)
    result: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Validation(FrozenBase, TimestampMixin):
    __tablename__ = "validation"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"))
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("job.id", ondelete="CASCADE"))
    check_name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    log_path: Mapped[str | None] = mapped_column(Text)


class Artifact(FrozenBase, TimestampMixin):
    __tablename__ = "artifact"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"))
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("job.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    relative_path: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    mime: Mapped[str] = mapped_column(String(120), nullable=False)


class Review(FrozenBase, TimestampMixin):
    __tablename__ = "review"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"), nullable=False)
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("job.id"))
    reviewer: Mapped[str] = mapped_column(String(80), default="local-user", nullable=False)
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    expected_revision: Mapped[int] = mapped_column(Integer, nullable=False)


class Simulation(FrozenBase, TimestampMixin):
    __tablename__ = "simulation"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"), nullable=False)
    scenario: Mapped[str] = mapped_column(String(16), nullable=False)
    overrides: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    results: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    heatmap: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class ActualRecord(FrozenBase, TimestampMixin):
    __tablename__ = "actual_record"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"), nullable=False)
    metric: Mapped[str] = mapped_column(String(80), nullable=False)
    period: Mapped[str] = mapped_column(String(32), nullable=False)
    basis: Mapped[str] = mapped_column(String(120), nullable=False)
    value: Mapped[float] = mapped_column(Numeric(38, 18), nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source.id"))
