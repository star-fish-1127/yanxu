from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class SecurityDraft(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    code: str
    counter: str = "HKD"
    currency: str = "HKD"

    @field_validator("code")
    @classmethod
    def valid_code(cls, value: str) -> str:
        from .services.identity import normalize_code
        normalized = normalize_code(value)
        if not normalized:
            raise ValueError("港股代码须为 1–5 位非零数字")
        return normalized


class SecurityVerify(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    code: str
    counter: str = "HKD"
    source_title: str = Field(min_length=1, max_length=300)
    source_url: str = Field(min_length=8)
    locator: str = Field(min_length=1, max_length=500)

    @field_validator("code")
    @classmethod
    def valid_code(cls, value: str) -> str:
        from .services.identity import normalize_code
        normalized = normalize_code(value)
        if not normalized:
            raise ValueError("港股代码须为 1–5 位非零数字")
        return normalized


class QuoteInput(BaseModel):
    price: Decimal = Field(gt=0)
    quoted_at: datetime
    source_url: str = Field(min_length=8)
    source_title: str = Field(min_length=1)
    fx_rate: Decimal | None = Field(default=None, gt=0)


class FactBinding(BaseModel):
    fact_id: UUID
    field_path: Literal["deep.hist.revenue", "deep.hist.np"]


class JobCreate(BaseModel):
    security_id: UUID
    kind: Literal["initial", "financial_update", "price_refresh", "market_snapshot", "review"]
    as_of: date
    engine: Literal["doubao"] | None = "doubao"
    model: str = "auto"
    focus: str = Field(default="", max_length=1000)
    fact_bindings: list[FactBinding] = Field(default_factory=list, max_length=20)
    target_return: Decimal = Field(default=Decimal("0.10"), ge=Decimal("-0.99"), le=Decimal("10"))
    margin_required: Decimal = Field(default=Decimal("0.20"), ge=0, lt=1)
    base_version_id: UUID | None = None
    quote: QuoteInput | None = None
    input_snapshot_id: UUID | None = None


class SnapshotMode(BaseModel):
    read_enabled: bool
    write_enabled: bool


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    security_id: UUID
    kind: str
    state: str
    parent_job_id: UUID | None
    version_id: UUID | None
    error_code: str | None
    error_message: str | None
    created_at: datetime


class ReviewCreate(BaseModel):
    action: Literal["approve", "reject"]
    reason: str = Field(min_length=1, max_length=2000)
    expected_revision: int = Field(ge=1)


class SimulationCreate(BaseModel):
    version_id: UUID
    scenario: Literal["bear", "base", "bull"] = "base"
    drivers: dict[str, dict] = Field(default_factory=dict)
    primary: dict[str, Decimal | str] = Field(default_factory=dict)
    mid_cycle: dict[str, Decimal] = Field(default_factory=dict)
    price: Decimal | None = Field(default=None, gt=0)
    fx_rate: Decimal | None = Field(default=None, gt=0)
    target_return: Decimal | None = Field(default=None, ge=Decimal("-0.99"), le=Decimal("10"))
    margin_required: Decimal | None = Field(default=None, ge=0, lt=1)
    evaluation_date: date | None = None
    include_heatmap: bool = True


class ActualCreate(BaseModel):
    metric: str = Field(min_length=1, max_length=80)
    period: str = Field(min_length=1, max_length=32)
    basis: str = Field(min_length=1, max_length=120)
    value: Decimal
    source_id: UUID | None = None
    # Optional legacy compatibility: without it the value is archived only and no
    # scenario/difference is guessed from an arbitrary matching forecast.
    forecast_id: UUID | None = None


class MetricCreate(BaseModel):
    metric_code: str = Field(min_length=1, max_length=80, pattern=r"^[a-z][a-z0-9_]*$")
    definition_version: int = Field(default=1, ge=1)
    name: str = Field(min_length=1, max_length=160)
    aliases: list[str] = Field(default_factory=list)
    dimension: str = Field(min_length=1, max_length=32)
    canonical_unit: str = Field(min_length=1, max_length=40)
    multiplier: Decimal = Field(default=Decimal("1"), gt=0)
    unit_multipliers: dict[str, Decimal]
    period_type: str = "duration"
    basis: str = "disclosed"
    applicable_models: list[str] = Field(default_factory=list)
    explanation: str = ""
    calculation_rule_version: str = Field(min_length=1, max_length=120)


class SourceCreate(BaseModel):
    security_id: UUID
    url: str = Field(min_length=8)
    title: str = Field(min_length=1, max_length=500)
    locator: str = Field(min_length=1, max_length=1000)
    raw_excerpt: str = Field(min_length=1)
    published_at: date | None = None


class FactCreate(BaseModel):
    security_id: UUID
    metric_code: str
    definition_version: int = Field(default=1, ge=1)
    period_start: date | None = None
    period_end: date | None = None
    period_label: str = Field(min_length=1, max_length=80)
    basis: str = Field(min_length=1, max_length=120)
    value: Decimal
    unit: str = Field(min_length=1, max_length=40)
    currency: str = Field(default="CNY", min_length=3, max_length=8)
    original_currency: str | None = Field(default=None, min_length=3, max_length=8)
    fx_rate: Decimal | None = Field(default=None, gt=0)
    source_id: UUID
    disclosed_at: datetime
    known_at: datetime | None = None
    supersedes_fact_id: UUID | None = None


class ResearchFactLink(BaseModel):
    fact_id: UUID
    field_path: str = Field(min_length=1)
    role: Literal["input", "assumption", "actual"] = "input"
    conversion: dict = Field(default_factory=dict)
    converted_value: Decimal | None = None
    converted_unit: str | None = None
    converted_currency: str | None = None


class FactBackfillLink(BaseModel):
    fact_id: UUID
    field_path: str = Field(min_length=1)
    role: Literal["input", "assumption", "actual"] = "input"
    review_reason: str = Field(min_length=4, max_length=400)
    expected_input_hash: str = Field(min_length=64, max_length=64)


class ActualCompareCreate(BaseModel):
    version_id: UUID
    forecast_id: UUID
    fact_id: UUID


class LegacyCandidateCreate(BaseModel):
    security_id: UUID
    period_label: str | None = None


class LegacyRepairCreate(BaseModel):
    version_id: UUID
    period_label: str
    links: list[ResearchFactLink]


class ErrorOut(BaseModel):
    code: str
    message: str
    retryable: bool = False
    job_id: UUID | None = None
    redacted_fields: list[str] = Field(default_factory=list)
