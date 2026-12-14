"""Deterministic finance facts, lineage, revisions and forecast/actual comparison."""
import re
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (ActualRecord, Fact, Forecast, LegacyRepairRun, MetricDefinition,
                      ResearchFact, ResearchVersion, Security, Source)
from .jsonutil import hash_json, json_ready
from .time_rules import HK


def hk_day(value: datetime | None) -> date | None:
    """All disclosure/cutoff comparisons use the Hong Kong civil calendar."""
    return value.astimezone(HK).date() if value else None


def period_bounds(label: str) -> tuple[date | None, date | None]:
    text = str(label or "").upper().strip()
    match = re.search(r"(20\d{2}|19\d{2})", text)
    if not match:
        return None, None
    year = int(match.group(1))
    if "H1" in text or "中期" in text:
        return date(year, 1, 1), date(year, 6, 30)
    if "H2" in text or "下半年" in text:
        return date(year, 7, 1), date(year, 12, 31)
    quarter = re.search(r"Q([1-4])", text)
    if quarter:
        q = int(quarter.group(1))
        start = date(year, (q - 1) * 3 + 1, 1)
        end = date(year + 1, 1, 1) if q == 4 else date(year, q * 3 + 1, 1)
        return start, end.fromordinal(end.toordinal() - 1)
    return date(year, 1, 1), date(year, 12, 31)


def definition_for(db: Session, metric: str, version: int = 1) -> MetricDefinition | None:
    row = db.get(MetricDefinition, (metric, version))
    if row:
        return row
    return next((item for item in db.scalars(select(MetricDefinition).where(MetricDefinition.definition_version == version)).all()
                 if metric in (item.aliases or [])), None)


def normalize_unit(unit: str) -> str:
    text = str(unit or "").strip()
    compact = re.sub(r"\s+", "", text).upper()
    aliases = {"CNY100M": "亿元", "CNY1E8": "亿元", "RMB100M": "亿元", "CNY10K": "万元", "CNY1E4": "万元",
               "HKD/SHARE": "HKD/share", "CNY/SHARE": "元/股"}
    return aliases.get(compact, text)


def normalize_value(definition: MetricDefinition, value: Decimal, unit: str, original_currency: str,
                    target_currency: str, fx_rate: Decimal | None) -> tuple[Decimal, dict]:
    if not value.is_finite():
        raise ValueError("fact_value_invalid")
    source_unit = normalize_unit(unit)
    multipliers = definition.unit_multipliers or {definition.canonical_unit: definition.multiplier}
    if source_unit not in multipliers:
        raise ValueError("unit_mismatch")
    source_currency = original_currency.upper()
    target = target_currency.upper()
    fx_direction = None
    fx_factor = Decimal("1")
    if source_currency != target:
        if fx_rate is None:
            raise ValueError("currency_mismatch")
        if source_currency == "HKD" and target == "CNY":
            fx_factor = fx_rate
            fx_direction = "HKD_TO_CNY"
        elif source_currency == "CNY" and target == "HKD":
            fx_factor = Decimal("1") / fx_rate
            fx_direction = "HKD_TO_CNY_DIVIDE"
        else:
            raise ValueError("currency_mismatch")
    multiplier = Decimal(str(multipliers[source_unit]))
    normalized = value * multiplier * fx_factor
    return normalized, {"source_unit": source_unit, "source_multiplier": str(multiplier),
        "canonical_unit": definition.canonical_unit, "original_currency": source_currency,
        "normalized_currency": target, "fx_rate": str(fx_rate) if fx_rate is not None else None,
        "fx_direction": fx_direction, "calculation_rule_version": definition.calculation_rule_version}


MODEL_FACT_FIELDS = {
    "deep.hist.revenue": ("revenue", "revenue", "亿元"),
    "deep.hist.np": ("net_profit", "np", "亿元"),
}
# The only fields a fact may be attached to, per role. A legacy repair is an audited
# disclosure trace, so an "assumption" role can never be used to smuggle a hand-typed
# converted value into the lineage.
MODEL_FIELD_BY_METRIC = {spec[0]: path for path, spec in MODEL_FACT_FIELDS.items()}
LINK_ROLE_FIELDS = {"input": set(MODEL_FACT_FIELDS), "actual": set(MODEL_FACT_FIELDS), "assumption": set()}


def compile_selected_facts(db: Session, security_id, bindings: list[dict], cfg: dict, cutoff: date) -> list[dict]:
    """Compile verified facts into a new input before workbook execution; never mutate an old version."""
    compiled = []
    used_fields = set()
    hist = (cfg.get("deep") or {}).get("hist") or {}
    hist_period = str(hist.get("year") or "").upper()
    for raw in bindings:
        fact_id = raw.get("fact_id")
        field_path = raw.get("field_path")
        if field_path in used_fields:
            raise ValueError("duplicate_fact_field")
        used_fields.add(field_path)
        if field_path not in MODEL_FACT_FIELDS:
            raise ValueError("fact_field_not_compilable")
        metric, field, target_unit = MODEL_FACT_FIELDS[field_path]
        fact = db.get(Fact, fact_id)
        if not fact or fact.security_id != security_id:
            raise ValueError("fact_security_mismatch")
        if fact.verification_status != "verified" or fact.normalized_value is None:
            raise ValueError("fact_not_verified")
        if fact.metric != metric or str(fact.period_label).upper() != hist_period:
            raise ValueError("fact_period_or_metric_mismatch")
        if not fact.disclosed_at or not fact.known_at or hk_day(fact.disclosed_at) > cutoff or hk_day(fact.known_at) > cutoff:
            raise ValueError("fact_outside_research_cutoff")
        if fact.basis != "disclosed":
            raise ValueError("fact_basis_mismatch")
        newer = db.scalars(select(Fact).where(Fact.security_id == fact.security_id, Fact.metric == fact.metric,
            Fact.period_start == fact.period_start, Fact.period_end == fact.period_end, Fact.basis == fact.basis,
            Fact.revision > fact.revision)).all()
        if any(hk_day(item.disclosed_at) <= cutoff and hk_day(item.known_at) <= cutoff for item in newer):
            raise ValueError("fact_revision_not_current")
        if fact.currency != "CNY" or fact.normalized_unit != "元":
            raise ValueError("fact_model_currency_or_unit_mismatch")
        definition = definition_for(db, fact.metric, fact.definition_version)
        multiplier = Decimal(str((definition.unit_multipliers or {}).get(target_unit, "100000000")))
        if multiplier <= 0:
            raise ValueError("fact_target_multiplier_invalid")
        converted = fact.normalized_value / multiplier
        cfg["deep"]["hist"][field] = float(converted)
        compiled.append({"fact_id": str(fact.id), "field_path": field_path, "role": "input",
            "converted_value": converted, "converted_unit": "亿元人民币", "converted_currency": "CNY",
            "conversion": {"normalized_value": str(fact.normalized_value), "normalized_unit": fact.normalized_unit,
                "target_multiplier": str(multiplier), "definition_version": fact.definition_version,
                "cutoff": cutoff.isoformat()}})
    return compiled


def fact_dict(db: Session, row: Fact, *, with_trace: bool = False) -> dict:
    source = db.get(Source, row.source_id) if row.source_id else None
    result = {"id": str(row.id), "security_id": str(row.security_id), "metric_code": row.metric,
        "definition_version": row.definition_version, "period_start": row.period_start,
        "period_end": row.period_end, "period_label": row.period_label, "basis": row.basis,
        "original_value": row.original_value, "original_unit": row.unit, "original_currency": row.conversion_basis.get("original_currency", row.currency),
        "value": row.value, "normalized_value": row.normalized_value, "normalized_unit": row.normalized_unit,
        "currency": row.currency, "revision": row.revision, "verification_status": row.verification_status,
        "disclosed_at": row.disclosed_at, "known_at": row.known_at, "supersedes_fact_id": str(row.supersedes_fact_id) if row.supersedes_fact_id else None,
        "conversion_basis": row.conversion_basis, "source_id": str(row.source_id) if row.source_id else None}
    if with_trace:
        result["trace"] = {"url": source.url if source else None, "title": source.title if source else None,
            "locator": source.locator if source else None, "raw_excerpt": (source.raw_excerpt or source.raw.get("raw_excerpt")) if source else None,
            "archive_path": source.archive_path if source else None, "published_at": source.published_at if source else None,
            "source_sha256": source.sha256 if source else None}
    return json_ready(result)


def create_fact(db: Session, payload) -> Fact:
    security = db.get(Security, payload.security_id)
    source = db.get(Source, payload.source_id)
    if not security or not source or source.security_id != security.id:
        raise LookupError("fact_security_or_source_invalid")
    definition = definition_for(db, payload.metric_code, payload.definition_version)
    if not definition:
        raise ValueError("metric_definition_missing")
    period_start, period_end = payload.period_start, payload.period_end
    inferred_start, inferred_end = period_bounds(payload.period_label)
    period_start = period_start or inferred_start
    period_end = period_end or inferred_end
    if not period_start or not period_end or period_start > period_end:
        raise ValueError("fact_period_invalid")
    # A label, a period and a disclosure date describe one and the same report.
    # Any pair that contradicts the third is a data defect, not a formatting choice.
    if inferred_start and inferred_end and (period_start, period_end) != (inferred_start, inferred_end):
        raise ValueError("fact_period_label_mismatch")
    disclosed_at = payload.disclosed_at
    known_at = payload.known_at or datetime.now(timezone.utc)
    if disclosed_at.tzinfo is None or known_at.tzinfo is None:
        raise ValueError("fact_timestamp_timezone_required")
    if known_at.astimezone(timezone.utc) < disclosed_at.astimezone(timezone.utc):
        raise ValueError("fact_known_before_disclosure")
    if hk_day(disclosed_at) < period_end:
        raise ValueError("fact_disclosed_before_period_end")
    if source.published_at and hk_day(disclosed_at) < source.published_at:
        raise ValueError("fact_source_date_mismatch")
    original_currency = (payload.original_currency or payload.currency).upper()
    normalized, conversion = normalize_value(definition, payload.value, payload.unit, original_currency, payload.currency, payload.fx_rate)
    supersedes = db.get(Fact, payload.supersedes_fact_id) if payload.supersedes_fact_id else None
    if payload.supersedes_fact_id and not supersedes:
        raise LookupError("superseded_fact_not_found")
    if supersedes and (supersedes.security_id != security.id or supersedes.metric != definition.metric_code
                       or supersedes.period_start != period_start or supersedes.period_end != period_end or supersedes.basis != payload.basis):
        raise ValueError("revision_basis_mismatch")
    row = Fact(security_id=security.id, metric=definition.metric_code, definition_version=definition.definition_version,
        period_start=period_start, period_end=period_end, period_label=payload.period_label, basis=payload.basis,
        value=payload.value, original_value=str(payload.value), unit=normalize_unit(payload.unit), currency=payload.currency.upper(),
        normalized_value=normalized, normalized_unit=definition.canonical_unit, verification_status="verified",
        disclosed_at=disclosed_at, known_at=known_at, revision=(supersedes.revision + 1) if supersedes else 1,
        supersedes_fact_id=supersedes.id if supersedes else None, conversion_basis=conversion,
        source_id=source.id, evidence_type="disclosed")
    db.add(row)
    db.flush()
    return row


def resolved_conversion(db: Session, fact: Fact, field_path: str) -> tuple[Decimal | None, str | None, str | None]:
    """Recompute the model-side value on the server; client supplied values are never trusted."""
    spec = MODEL_FACT_FIELDS.get(field_path)
    if not spec:
        return None, None, None
    _, _, target_unit = spec
    definition = definition_for(db, fact.metric, fact.definition_version)
    multiplier = Decimal(str(((definition.unit_multipliers if definition else {}) or {}).get(target_unit, "100000000")))
    if multiplier <= 0 or fact.normalized_value is None:
        raise ValueError("fact_conversion_unavailable")
    return fact.normalized_value / multiplier, "亿元人民币", "CNY"


def validate_fact_binding(db: Session, version: ResearchVersion, fact: Fact, field_path: str, role: str,
                          *, require_frozen: bool = True) -> None:
    """One gate for ordinary links, published backfill and legacy repair.

    A trace link must explain the number that is actually frozen in the workbook.
    Anything that only resembles the right metric remains a read-only candidate.
    Every role shares the same field/metric gate; only the frozen-value equality is
    specific to the input role, so a mislabelled role can no longer skip validation.
    """
    if field_path not in LINK_ROLE_FIELDS.get(role, set()):
        raise ValueError("fact_role_field_not_allowed")
    spec = MODEL_FACT_FIELDS.get(field_path)
    if not spec:
        raise ValueError("fact_field_not_compilable")
    metric, field, _ = spec
    hist = ((version.inputs or {}).get("deep") or {}).get("hist") or {}
    if fact.metric != metric or str(fact.period_label).upper() != str(hist.get("year") or "").upper():
        raise ValueError("fact_period_or_metric_mismatch")
    if fact.basis != "disclosed":
        raise ValueError("fact_basis_mismatch")
    if fact.verification_status != "verified" or fact.normalized_value is None or not fact.source_id:
        raise ValueError("fact_not_verified")
    if not fact.disclosed_at or not fact.known_at or hk_day(fact.disclosed_at) > version.as_of or hk_day(fact.known_at) > version.as_of:
        raise ValueError("fact_outside_research_cutoff")
    if fact.currency != "CNY" or fact.normalized_unit != "元":
        raise ValueError("fact_model_currency_or_unit_mismatch")
    # A superseded revision cannot be attached when a later correction was already
    # knowable on the research cutoff date.
    revisions = db.scalars(select(Fact).where(Fact.security_id == fact.security_id, Fact.metric == fact.metric,
        Fact.period_start == fact.period_start, Fact.period_end == fact.period_end, Fact.basis == fact.basis,
        Fact.revision > fact.revision)).all()
    if any(hk_day(item.disclosed_at) <= version.as_of and hk_day(item.known_at) <= version.as_of for item in revisions):
        raise ValueError("fact_revision_not_current")
    if not require_frozen or role != "input":
        # An "actual" trace documents what was disclosed for that metric/period; it is
        # not required to reproduce the frozen assumption the model was built on.
        return
    converted, _, _ = resolved_conversion(db, fact, field_path)
    frozen = hist.get(field)
    if frozen is None:
        raise ValueError("fact_frozen_field_missing")
    if Decimal(str(frozen)) != converted:
        raise ValueError("fact_frozen_value_mismatch")


def link_fact(db: Session, version: ResearchVersion, payload, *, allow_published: bool = False) -> tuple[ResearchFact, bool]:
    if version.status == "published" and not allow_published:
        # A published version is a frozen record: its inputs may only change through
        # the audited backfill path, never through the ordinary linking call.
        raise PermissionError("research_version_immutable")
    fact = db.get(Fact, payload.fact_id)
    if not fact or fact.security_id != version.security_id:
        raise LookupError("research_fact_security_mismatch")
    if fact.verification_status != "verified" or fact.normalized_value is None:
        raise ValueError("fact_not_verified")
    if hk_day(fact.known_at) > version.as_of or hk_day(fact.disclosed_at) > version.as_of:
        raise ValueError("fact_outside_research_cutoff")
    # Every role goes through the same field/metric gate; the client never supplies the
    # model-side number, so a hand-typed converted_value cannot become lineage evidence.
    validate_fact_binding(db, version, fact, payload.field_path, payload.role)
    converted, converted_unit, converted_currency = resolved_conversion(db, fact, payload.field_path)
    if converted is None:
        raise ValueError("fact_conversion_unavailable")
    existing = db.scalar(select(ResearchFact).where(ResearchFact.version_id == version.id,
        ResearchFact.field_path == payload.field_path, ResearchFact.fact_id == fact.id))
    if existing:
        return existing, False
    row = ResearchFact(version_id=version.id, fact_id=fact.id, security_id=version.security_id,
        field_path=payload.field_path, role=payload.role,
        conversion={**(payload.conversion or {}), "server_recomputed": True},
        converted_value=converted, converted_unit=converted_unit, converted_currency=converted_currency)
    db.add(row)
    db.flush()
    return row, True


def backfill_fact(db: Session, version: ResearchVersion, payload) -> tuple[ResearchFact, bool, LegacyRepairRun]:
    """Audited historical backfill for a published version; original inputs stay untouched."""
    if version.status != "published":
        raise ValueError("backfill_requires_published_version")
    if hash_json(version.inputs or {}) != payload.expected_input_hash:
        raise ValueError("backfill_input_hash_mismatch")
    fact = db.get(Fact, payload.fact_id)
    if not fact or fact.security_id != version.security_id:
        raise LookupError("research_fact_security_mismatch")
    if fact.verification_status != "verified" or fact.normalized_value is None:
        raise ValueError("fact_not_verified")
    if not fact.source_id or not fact.disclosed_at or hk_day(fact.known_at) > version.as_of:
        raise ValueError("fact_outside_research_cutoff")
    validate_fact_binding(db, version, fact, payload.field_path, payload.role or "input")
    converted, converted_unit, converted_currency = resolved_conversion(db, fact, payload.field_path)
    existing = db.scalar(select(ResearchFact).where(ResearchFact.version_id == version.id,
        ResearchFact.field_path == payload.field_path, ResearchFact.fact_id == fact.id))
    created = existing is None
    if created:
        row = ResearchFact(version_id=version.id, fact_id=fact.id, security_id=version.security_id,
            field_path=payload.field_path, role=payload.role or "input",
            conversion={"backfill": True, "review_reason": payload.review_reason, "source_id": str(fact.source_id),
                        "fact_revision": fact.revision, "server_recomputed": True},
            converted_value=converted, converted_unit=converted_unit, converted_currency=converted_currency)
        db.add(row)
        db.flush()
    else:
        row = existing
    digest = hash_json({"version_id": str(version.id), "version_content": version.content_hash,
        "fact_id": str(fact.id), "field_path": payload.field_path, "reason": payload.review_reason})
    run = db.scalar(select(LegacyRepairRun).where(LegacyRepairRun.version_id == version.id,
        LegacyRepairRun.input_hash == digest))
    if not run:
        run = LegacyRepairRun(security_id=version.security_id, version_id=version.id,
            period_label=fact.period_label, input_hash=digest, verified_count=1, pending_count=0,
            conflict_count=0, details={"kind": "published_backfill", "review_reason": payload.review_reason,
                "fact_id": str(fact.id), "field_path": payload.field_path, "created": created,
                "converted_value": str(converted), "version_content_hash": version.content_hash})
        db.add(run)
        db.flush()
    return row, created, run


def forecast_period(label: str, model_years: list[str] | None = None) -> tuple[str, str | None, str]:
    """Map a workbook column key to a real reporting period.

    Workbook columns such as ``bear27`` pack scenario and year together. Keeping the
    key as the period would make the value impossible to compare with a disclosure,
    so the year is unpacked here and the original key is stored separately.
    """
    text = str(label or "").strip()
    if period_bounds(text)[0]:
        return text, None, "resolved"
    match = re.match(r"^(bear|bull)(27)?$", text, re.I)
    if match:
        scenario = match.group(1).lower()
        years = [str(item) for item in model_years or [] if period_bounds(str(item))[0]]
        if years:
            # Workbook F/H are the penultimate forecast columns; G/I are the final
            # columns. The literal suffix "27" is a historical column name, not a year.
            index = -2 if match.group(2) else -1
            if len(years) >= abs(index):
                return years[index], scenario, "resolved"
            return text, None, "pending_review"
        # Read compatibility for pre-contract rows that only stored bear27/bull27.
        if match.group(2):
            return "2027E", scenario, "resolved"
    return text, None, "pending_review"


def forecast_period_bounds(forecast) -> tuple[date | None, date | None]:
    start, end = period_bounds(forecast.period)
    if start and end:
        return start, end
    label, _, status = forecast_period(getattr(forecast, "source_key", None) or forecast.period)
    if status == "resolved":
        return period_bounds(label)
    return None, None


def _forecast_normalized(db: Session, forecast: Forecast, fact: Fact) -> Decimal:
    definition = definition_for(db, forecast.metric, fact.definition_version)
    if not definition or definition.metric_code != fact.metric:
        raise ValueError("comparison_metric_mismatch")
    multipliers = definition.unit_multipliers or {}
    unit = normalize_unit(forecast.unit)
    if unit not in multipliers:
        raise ValueError("comparison_unit_mismatch")
    if forecast.currency.upper() != fact.currency.upper():
        raise ValueError("comparison_currency_mismatch")
    if forecast.basis != fact.basis:
        raise ValueError("comparison_basis_mismatch")
    forecast_dates = forecast_period_bounds(forecast)
    if forecast_dates[0] is None:
        raise ValueError("comparison_period_pending_review")
    fact_dates = (fact.period_start, fact.period_end)
    if forecast_dates != fact_dates:
        raise ValueError("comparison_period_mismatch")
    return forecast.value * Decimal(str(multipliers[unit]))


def compare_actual(db: Session, version: ResearchVersion, forecast: Forecast, fact: Fact) -> tuple[ActualRecord, bool]:
    if forecast.version_id != version.id or fact.security_id != version.security_id:
        raise ValueError("comparison_identity_mismatch")
    if fact.verification_status != "verified" or fact.normalized_value is None:
        raise ValueError("fact_not_verified")
    forecast_value = _forecast_normalized(db, forecast, fact)
    existing = db.scalar(select(ActualRecord).where(ActualRecord.forecast_id == forecast.id, ActualRecord.fact_id == fact.id))
    if existing:
        return existing, False
    difference = fact.normalized_value - forecast_value
    rate = difference / abs(forecast_value) if forecast_value != 0 else None
    row = ActualRecord(version_id=version.id, metric=fact.metric, period=forecast.period, basis=fact.basis,
        value=fact.normalized_value, source_id=fact.source_id, forecast_id=forecast.id, fact_id=fact.id,
        scenario=forecast.scenario, difference=difference, rate=rate, comparison_status="compared",
        comparison_reason="零基数不计算偏差率" if forecast_value == 0 else None,
        value_unit=fact.normalized_unit, value_currency=fact.currency, metric_code=fact.metric,
        normalized_value=fact.normalized_value, normalized_unit=fact.normalized_unit,
        normalized_currency=fact.currency, normalized_difference=difference,
        entry_type="standard_fact", unit_status="verified")
    db.add(row)
    db.flush()
    return row, True


def archive_actual(db: Session, version: ResearchVersion, forecast: Forecast | None, metric: str,
                   period: str, basis: str, value: Decimal) -> ActualRecord:
    """Compatibility archive entry: records the caller's own unit, never pretending 元.

    The canonical reading is filled only when the declared unit resolves through the
    metric dictionary; otherwise the row stays ``pending_review`` so the UI can say the
    unit is unverifiable instead of displaying a hundred-million-fold number.
    """
    unit = normalize_unit(forecast.unit) if forecast else None
    currency = (forecast.currency if forecast else None) or None
    definition = definition_for(db, metric) if metric else None
    normalized = normalized_unit = normalized_currency = normalized_difference = None
    status = "pending_review"
    if forecast and unit and definition:
        multipliers = definition.unit_multipliers or {}
        target = multipliers.get(unit)
        forecast_unit = multipliers.get(normalize_unit(forecast.unit))
        if target and forecast_unit and currency:
            normalized = value * Decimal(str(target))
            normalized_unit, normalized_currency, status = definition.canonical_unit, currency.upper(), "verified"
            normalized_difference = normalized - forecast.value * Decimal(str(forecast_unit))
    return ActualRecord(version_id=version.id, metric=metric, period=period, basis=basis, value=value,
        forecast_id=forecast.id if forecast else None, scenario=forecast.scenario if forecast else None,
        comparison_status="compared" if forecast else "archived_unmatched",
        comparison_reason=None if forecast else "未指定 forecast_id，仅归档，不猜测情景或偏差",
        value_unit=unit, value_currency=currency, metric_code=metric, normalized_value=normalized,
        normalized_unit=normalized_unit, normalized_currency=normalized_currency,
        normalized_difference=normalized_difference, entry_type="legacy_archive", unit_status=status)


def actual_dict(row: ActualRecord) -> dict:
    """B02: the payload names the unit of every number so two entries cannot be read alike."""
    unit_note = None
    if row.unit_status == "pending_review":
        unit_note = "兼容归档记录的是录入时的原始数值，原始单位无法从历史行判断，标注待核验"
    return json_ready({"id": str(row.id), "version_id": str(row.version_id), "forecast_id": str(row.forecast_id) if row.forecast_id else None,
        "fact_id": str(row.fact_id) if row.fact_id else None, "scenario": row.scenario, "metric": row.metric,
        "period": row.period, "basis": row.basis,
        "entry_type": row.entry_type, "unit_status": row.unit_status,
        "actual_value": row.value, "actual_unit": row.value_unit, "actual_currency": row.value_currency,
        "metric_code": row.metric_code, "canonical_unit": row.normalized_unit,
        "actual_normalized_value": row.normalized_value, "normalized_unit": row.normalized_unit,
        "normalized_currency": row.normalized_currency, "normalized_difference": row.normalized_difference,
        "difference": row.difference, "rate": row.rate, "comparison_status": row.comparison_status,
        "comparison_reason": row.comparison_reason, "unit_note": unit_note, "created_at": row.created_at})


def legacy_candidates(db: Session, security_id: uuid.UUID, period_label: str | None = None) -> dict:
    query = select(Fact).where(Fact.security_id == security_id)
    if period_label:
        query = query.where(Fact.period_label == period_label)
    rows = db.scalars(query.order_by(Fact.metric, Fact.period_end, Fact.revision)).all()
    candidates = []
    for row in rows:
        reasons = []
        peers = [peer for peer in rows if peer.id != row.id and peer.metric == row.metric and peer.period_end == row.period_end
                 and peer.basis == row.basis and peer.revision == row.revision and peer.normalized_value != row.normalized_value]
        if peers:
            status = "conflict"
            reasons.append("同指标、期间、口径和修订号存在不同数值")
        elif row.verification_status == "verified" and row.normalized_value is not None and row.source_id and row.period_end:
            status = "verified"
        else:
            status = "pending"
            if not row.source_id:
                reasons.append("缺少来源")
            if not row.period_end:
                reasons.append("缺少财期末")
            if row.normalized_value is None:
                reasons.append("缺少已核验规范值或指标定义")
            if row.verification_status != "verified":
                reasons.append("尚未核验")
        # The page may only submit the field the metric actually compiles to; anything
        # without a model field stays a read-only candidate instead of a guessed path.
        target = MODEL_FIELD_BY_METRIC.get(row.metric)
        if status == "verified" and not target:
            status = "pending"
            reasons.append("指标没有对应的模型字段，留待核验")
        candidates.append({"fact_id": str(row.id), "metric_code": row.metric, "period_label": row.period_label,
            "basis": row.basis, "revision": row.revision, "status": status, "reasons": reasons,
            "target_field_path": target, "allowed_roles": sorted(MODEL_FACT_FIELDS) if target else [],
            "original_value": row.original_value, "original_unit": row.unit, "source_id": str(row.source_id) if row.source_id else None})
    counts = {name: sum(item["status"] == name for item in candidates) for name in ("verified", "pending", "conflict")}
    return json_ready({"security_id": str(security_id), "period_label": period_label, "counts": counts, "candidates": candidates})


def repair_legacy(db: Session, version: ResearchVersion, period_label: str, links: list) -> tuple[LegacyRepairRun, int, bool]:
    security_id = version.security_id
    candidates = legacy_candidates(db, security_id, period_label)
    by_id = {item["fact_id"]: item for item in candidates["candidates"]}
    normalized_links = sorted(({"fact_id": str(item.fact_id), "field_path": item.field_path, "role": item.role,
        "conversion": item.conversion, "converted_value": str(item.converted_value) if item.converted_value is not None else None,
        "converted_unit": item.converted_unit, "converted_currency": item.converted_currency} for item in links),
        key=lambda item: (item["fact_id"], item["field_path"], item["role"]))
    for item in normalized_links:
        candidate = by_id.get(item["fact_id"])
        if not candidate or candidate["status"] != "verified":
            raise ValueError("legacy_fact_not_verified")
        if item["role"] not in ("input", "actual"):
            raise ValueError("fact_role_field_not_allowed")
        if item["field_path"] != candidate["target_field_path"]:
            raise ValueError("legacy_field_not_compilable")
    digest = hash_json({"version_id": str(version.id), "period_label": period_label, "links": normalized_links})
    existing = db.scalar(select(LegacyRepairRun).where(LegacyRepairRun.security_id == security_id,
        LegacyRepairRun.version_id == version.id, LegacyRepairRun.period_label == period_label, LegacyRepairRun.input_hash == digest))
    if existing:
        return existing, 0, False
    created = 0
    for payload in links:
        # Legacy repair has its own audit record and verified-candidate gate, so it
        # may add links to a published version without rewriting its inputs.
        _, was_created = link_fact(db, version, payload, allow_published=True)
        created += int(was_created)
    counts = candidates["counts"]
    run = LegacyRepairRun(security_id=security_id, version_id=version.id, period_label=period_label,
        input_hash=digest, verified_count=counts["verified"], pending_count=counts["pending"],
        conflict_count=counts["conflict"], details={"candidates": candidates["candidates"],
        "linked_fact_ids": [item["fact_id"] for item in normalized_links], "created_count": created})
    db.add(run)
    db.flush()
    return run, created, True


def repair_dict(run: LegacyRepairRun, created: int, duplicated: bool) -> dict:
    return json_ready({"batch_id": str(run.id), "security_id": str(run.security_id), "version_id": str(run.version_id),
        "period_label": run.period_label, "verified_count": run.verified_count, "pending_count": run.pending_count,
        "conflict_count": run.conflict_count, "created_count": created, "deduplicated": duplicated, "details": run.details})
