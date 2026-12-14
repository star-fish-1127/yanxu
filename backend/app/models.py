import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def uid() -> uuid.UUID:
    return uuid.uuid4()


def now() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, nullable=False)


class Security(Base, TimestampMixin):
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
    snapshot_read_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    snapshot_write_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class SecurityAlias(Base):
    __tablename__ = "security_alias"
    __table_args__ = (Index("ix_security_alias_normalized", "normalized"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    security_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security.id", ondelete="CASCADE"), nullable=False)
    alias: Mapped[str] = mapped_column(String(160), nullable=False)
    normalized: Mapped[str] = mapped_column(String(160), nullable=False)


class Source(Base, TimestampMixin):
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
    raw_excerpt: Mapped[str | None] = mapped_column(Text)


class Quote(Base):
    __tablename__ = "quote"
    __table_args__ = (UniqueConstraint("security_id", "quoted_at", "source_id", name="uq_quote_security_time_source"), UniqueConstraint("id", "security_id", name="uq_quote_id_security"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    security_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security.id", ondelete="CASCADE"), nullable=False)
    quoted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="HKD", nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source.id"))
    fx_rate: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    fx_direction: Mapped[str | None] = mapped_column(String(32))
    request_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    source_status: Mapped[str] = mapped_column(String(32), default="linked", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, nullable=False)


class Fact(Base):
    __tablename__ = "fact"
    __table_args__ = (Index("ix_fact_security_metric_period", "security_id", "metric", "period_end", "known_at"), UniqueConstraint("id", "security_id", name="uq_fact_id_security"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    security_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security.id", ondelete="CASCADE"), nullable=False)
    metric: Mapped[str] = mapped_column(String(120), nullable=False)
    period_start: Mapped[date | None] = mapped_column(Date)
    period_end: Mapped[date | None] = mapped_column(Date)
    period_label: Mapped[str] = mapped_column(String(80), nullable=False)
    basis: Mapped[str] = mapped_column(String(120), nullable=False)
    value: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    original_value: Mapped[str | None] = mapped_column(Text)
    unit: Mapped[str] = mapped_column(String(40), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source.id"))
    known_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    definition_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    normalized_value: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    normalized_unit: Mapped[str | None] = mapped_column(String(40))
    verification_status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    disclosed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    supersedes_fact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("fact.id"))
    conversion_basis: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    evidence_type: Mapped[str] = mapped_column(String(32), default="disclosed", nullable=False)
    missing_reason: Mapped[str | None] = mapped_column(Text)


class AgentProfile(Base):
    __tablename__ = "agent_profile"
    provider: Mapped[str] = mapped_column(String(32), primary_key=True)
    executable: Mapped[str] = mapped_column(Text, default="", nullable=False)
    detected_version: Mapped[str | None] = mapped_column(String(120))
    capabilities: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    last_check: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(40), default="unchecked", nullable=False)
    auth_status: Mapped[str] = mapped_column(String(40), default="unknown", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class Job(Base, TimestampMixin):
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
    target_return: Mapped[Decimal] = mapped_column(Numeric(12, 8), default=Decimal("0.10"), nullable=False)
    margin_required: Mapped[Decimal] = mapped_column(Numeric(12, 8), default=Decimal("0.20"), nullable=False)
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


class JobEvent(Base):
    __tablename__ = "job_event"
    __table_args__ = (UniqueConstraint("job_id", "seq", name="uq_job_event_seq"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("job.id", ondelete="CASCADE"), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, nullable=False)


class ResearchVersion(Base, TimestampMixin):
    __tablename__ = "research_version"
    __table_args__ = (UniqueConstraint("security_id", "number", name="uq_research_version_security_number"), UniqueConstraint("id", "security_id", name="uq_research_version_id_security"), Index("ix_version_security_status_number", "security_id", "status", "number"),)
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


class MetricDefinition(Base):
    __tablename__ = "metric_definition"
    metric_code: Mapped[str] = mapped_column(String(80), primary_key=True)
    definition_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    aliases: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    dimension: Mapped[str] = mapped_column(String(32), nullable=False)
    canonical_unit: Mapped[str] = mapped_column(String(40), nullable=False)
    multiplier: Mapped[Decimal] = mapped_column(Numeric(38, 18), default=Decimal("1"), nullable=False)
    unit_multipliers: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    period_type: Mapped[str] = mapped_column(String(32), default="duration", nullable=False)
    basis: Mapped[str] = mapped_column(String(120), default="disclosed", nullable=False)
    applicable_models: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, default="", nullable=False)
    calculation_rule_version: Mapped[str] = mapped_column(String(120), nullable=False)


class ResearchFact(Base):
    __tablename__ = "research_fact"
    __table_args__ = (UniqueConstraint("version_id", "field_path", "fact_id", name="uq_research_fact_version_path_fact"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    fact_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    security_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    field_path: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="input", nullable=False)
    conversion: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    converted_value: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    converted_unit: Mapped[str | None] = mapped_column(String(40))
    converted_currency: Mapped[str | None] = mapped_column(String(8))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, nullable=False)
    __table_args__ += (
        ForeignKeyConstraint(["version_id", "security_id"], ["research_version.id", "research_version.security_id"], name="fk_research_fact_version_security", ondelete="CASCADE"),
        ForeignKeyConstraint(["fact_id", "security_id"], ["fact.id", "fact.security_id"], name="fk_research_fact_fact_security"),
    )


class Forecast(Base):
    __tablename__ = "forecast"
    __table_args__ = (Index("ix_forecast_version_scenario_period", "version_id", "scenario", "period"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"), nullable=False)
    scenario: Mapped[str] = mapped_column(String(16), nullable=False)
    period: Mapped[str] = mapped_column(String(32), nullable=False)
    metric: Mapped[str] = mapped_column(String(80), nullable=False)
    value: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    unit: Mapped[str] = mapped_column(String(40), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    basis: Mapped[str] = mapped_column(String(120), default="assumption", nullable=False)
    # Original workbook column (e.g. bear27) and whether its period could be resolved.
    source_key: Mapped[str | None] = mapped_column(String(48))
    period_status: Mapped[str] = mapped_column(String(16), default="resolved", nullable=False)


class Valuation(Base):
    __tablename__ = "valuation"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"), nullable=False)
    scenario: Mapped[str] = mapped_column(String(16), default="base", nullable=False)
    method: Mapped[str] = mapped_column(String(80), nullable=False)
    value: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    currency: Mapped[str] = mapped_column(String(8), default="HKD", nullable=False)
    basis: Mapped[str] = mapped_column(Text, default="", nullable=False)


class Holding(Base):
    __tablename__ = "holding"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"), nullable=False)
    scenario: Mapped[str] = mapped_column(String(16), nullable=False)
    irr: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    cumulative_return: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    max_price: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    exit_value: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    cashflows: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    basis: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)


class HoldingCashflow(Base):
    __tablename__ = "holding_cashflow"
    __table_args__ = (UniqueConstraint("holding_id", "scenario", "sequence", name="uq_holding_cashflow_sequence"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    holding_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("holding.id", ondelete="CASCADE"), nullable=False)
    scenario: Mapped[str] = mapped_column(String(16), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    flow_date: Mapped[date] = mapped_column(Date, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    ex_date: Mapped[date | None] = mapped_column(Date)
    payment_date: Mapped[date | None] = mapped_column(Date)
    fee_rate: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    tax_rate: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    details: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    rule_version: Mapped[str] = mapped_column(String(120), nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, nullable=False)


class ValuationSnapshot(Base, TimestampMixin):
    __tablename__ = "valuation_snapshot"
    __table_args__ = (
        Index("uq_valuation_snapshot_input_active", "input_hash", "formula_version", unique=True, postgresql_where=text("state IN ('pending_review','effective')")),
        ForeignKeyConstraint(["version_id", "security_id"], ["research_version.id", "research_version.security_id"], name="fk_snapshot_version_security"),
        ForeignKeyConstraint(["quote_id", "security_id"], ["quote.id", "quote.security_id"], name="fk_snapshot_quote_security"),
        Index("ix_snapshot_security_state_asof", "security_id", "state", "as_of"),
        Index("ix_snapshot_version_asof", "version_id", "as_of"),
        Index("uq_snapshot_effective_version", "version_id", unique=True, postgresql_where=text("state = 'effective' AND invalid_reason IS NULL")),
    )
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"), nullable=False)
    security_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security.id", ondelete="CASCADE"), nullable=False)
    quote_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("quote.id"), nullable=False)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("job.id", ondelete="CASCADE"), unique=True, nullable=False)
    as_of: Mapped[date] = mapped_column(Date, nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    formula_version: Mapped[str] = mapped_column(String(120), nullable=False)
    skill_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    state: Mapped[str] = mapped_column(String(32), default="pending_review", nullable=False)
    invalid_reason: Mapped[str | None] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Signal(Base):
    __tablename__ = "signal"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"), nullable=False)
    quote_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("quote.id"))
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("valuation_snapshot.id", ondelete="CASCADE"))
    rule: Mapped[str] = mapped_column(String(80), nullable=False)
    threshold: Mapped[str | None] = mapped_column(Text)
    observed: Mapped[str | None] = mapped_column(Text)
    evidence_expiry: Mapped[date | None] = mapped_column(Date)
    result: Mapped[str] = mapped_column(String(24), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Validation(Base, TimestampMixin):
    __tablename__ = "validation"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"))
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("job.id", ondelete="CASCADE"))
    check_name: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    log_path: Mapped[str | None] = mapped_column(Text)


class Artifact(Base, TimestampMixin):
    __tablename__ = "artifact"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"))
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("job.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    relative_path: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size: Mapped[int] = mapped_column(Integer, nullable=False)
    mime: Mapped[str] = mapped_column(String(120), nullable=False)


class Review(Base, TimestampMixin):
    __tablename__ = "review"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"), nullable=False)
    job_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("job.id"))
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("valuation_snapshot.id", ondelete="CASCADE"))
    reviewer: Mapped[str] = mapped_column(String(80), default="local-user", nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    expected_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)


class Simulation(Base, TimestampMixin):
    __tablename__ = "simulation"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"), nullable=False)
    scenario: Mapped[str] = mapped_column(String(16), nullable=False)
    overrides: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    results: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    heatmap: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class ActualRecord(Base, TimestampMixin):
    __tablename__ = "actual_record"
    __table_args__ = (UniqueConstraint("forecast_id", "fact_id", name="uq_actual_forecast_fact"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"), nullable=False)
    metric: Mapped[str] = mapped_column(String(80), nullable=False)
    period: Mapped[str] = mapped_column(String(32), nullable=False)
    basis: Mapped[str] = mapped_column(String(120), nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(38, 18), nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("source.id"))
    forecast_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("forecast.id"))
    fact_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("fact.id"))
    scenario: Mapped[str | None] = mapped_column(String(16))
    difference: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    rate: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    comparison_status: Mapped[str] = mapped_column(String(32), default="legacy_unmatched", nullable=False)
    comparison_reason: Mapped[str | None] = mapped_column(Text)
    # B02: every entry carries its own unit/currency plus a canonical 元 reading, so two
    # write paths can never be rendered as the same unitless number again.
    value_unit: Mapped[str | None] = mapped_column(String(40))
    value_currency: Mapped[str | None] = mapped_column(String(8))
    metric_code: Mapped[str | None] = mapped_column(String(80))
    normalized_value: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    normalized_unit: Mapped[str | None] = mapped_column(String(40))
    normalized_currency: Mapped[str | None] = mapped_column(String(8))
    normalized_difference: Mapped[Decimal | None] = mapped_column(Numeric(38, 18))
    entry_type: Mapped[str] = mapped_column(String(24), default="legacy_archive", nullable=False)
    unit_status: Mapped[str] = mapped_column(String(24), default="pending_review", nullable=False)


class LegacyRepairRun(Base):
    __tablename__ = "legacy_repair_run"
    __table_args__ = (UniqueConstraint("security_id", "version_id", "period_label", "input_hash", name="uq_legacy_repair_input"),)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uid)
    security_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("security.id"), nullable=False)
    version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("research_version.id", ondelete="CASCADE"), nullable=False)
    period_label: Mapped[str] = mapped_column(String(80), nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    verified_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pending_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    conflict_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    details: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, nullable=False)
