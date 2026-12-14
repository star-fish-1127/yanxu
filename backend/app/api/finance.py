import hashlib
import uuid
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import (ActualRecord, Fact, Forecast, Holding, HoldingCashflow, MetricDefinition,
                      ResearchFact, ResearchVersion, Source)
from ..schemas import (ActualCompareCreate, FactBackfillLink, FactCreate, LegacyCandidateCreate,
                       LegacyRepairCreate, MetricCreate, ResearchFactLink, SourceCreate)
from ..services.finance_service import (actual_dict, backfill_fact, compare_actual, create_fact,
    definition_for, fact_dict, hk_day, legacy_candidates, link_fact, repair_dict, repair_legacy)
from ..services.jsonutil import json_ready
from .helpers import error

router = APIRouter(prefix="/finance", tags=["finance-lineage"])


def metric_dict(row: MetricDefinition) -> dict:
    return json_ready({"metric_code": row.metric_code, "definition_version": row.definition_version,
        "name": row.name, "aliases": row.aliases, "dimension": row.dimension, "canonical_unit": row.canonical_unit,
        "multiplier": row.multiplier, "unit_multipliers": row.unit_multipliers, "period_type": row.period_type,
        "basis": row.basis, "applicable_models": row.applicable_models, "explanation": row.explanation,
        "calculation_rule_version": row.calculation_rule_version})


@router.get("/metrics")
def metrics(q: str | None = None, db: Session = Depends(get_db)):
    rows = db.scalars(select(MetricDefinition).order_by(MetricDefinition.metric_code, MetricDefinition.definition_version)).all()
    if q:
        text = q.strip().lower()
        rows = [row for row in rows if text in row.metric_code.lower() or text in row.name.lower()
                or any(text in alias.lower() for alias in row.aliases) or text in row.explanation.lower()]
    return {"metrics": [metric_dict(row) for row in rows], "count": len(rows)}


@router.post("/metrics", status_code=201)
def create_metric(payload: MetricCreate, db: Session = Depends(get_db)):
    if db.get(MetricDefinition, (payload.metric_code, payload.definition_version)):
        error(409, "metric_definition_exists", "该指标及定义版本已存在")
    row = MetricDefinition(**payload.model_dump())
    db.add(row)
    db.commit()
    return metric_dict(row)


@router.post("/sources", status_code=201)
def create_source(payload: SourceCreate, db: Session = Depends(get_db)):
    raw = {"raw_excerpt": payload.raw_excerpt}
    row = Source(security_id=payload.security_id, url=payload.url, title=payload.title,
        locator=payload.locator, raw_excerpt=payload.raw_excerpt, published_at=payload.published_at,
        retrieved_at=datetime.now(timezone.utc), sha256=hashlib.sha256(payload.raw_excerpt.encode()).hexdigest(),
        status="linked", raw=raw)
    db.add(row)
    db.commit()
    return {"id": str(row.id), "security_id": str(row.security_id), "url": row.url, "title": row.title,
        "locator": row.locator, "raw_excerpt": row.raw_excerpt, "sha256": row.sha256}


@router.get("/facts")
def facts(security_id: uuid.UUID | None = None, period_label: str | None = None,
          verification_status: str | None = None, db: Session = Depends(get_db)):
    query = select(Fact).order_by(Fact.metric, Fact.period_end, Fact.revision)
    if security_id:
        query = query.where(Fact.security_id == security_id)
    if period_label:
        query = query.where(Fact.period_label == period_label)
    if verification_status:
        query = query.where(Fact.verification_status == verification_status)
    rows = db.scalars(query).all()
    return {"facts": [fact_dict(db, row) for row in rows], "count": len(rows)}


@router.get("/facts/available")
def available_fact(security_id: uuid.UUID, metric_code: str, period_end: date,
                   as_of: datetime, basis: str | None = None, definition_version: int = 1,
                   db: Session = Depends(get_db)):
    definition = definition_for(db, metric_code, definition_version)
    if not definition:
        error(404, "metric_definition_missing", "指标定义不存在")
    query = select(Fact).where(Fact.security_id == security_id, Fact.metric == definition.metric_code,
        Fact.period_end == period_end, Fact.verification_status == "verified")
    if basis:
        query = query.where(Fact.basis == basis)
    rows = [row for row in db.scalars(query).all() if row.disclosed_at and row.known_at and hk_day(row.disclosed_at) <= hk_day(as_of) and hk_day(row.known_at) <= hk_day(as_of)]
    if not rows:
        return {"fact": None}
    row = max(rows, key=lambda item: (item.revision, item.disclosed_at))
    return {"fact": fact_dict(db, row, with_trace=True)}


@router.post("/facts", status_code=201)
def register_fact(payload: FactCreate, db: Session = Depends(get_db)):
    try:
        row = create_fact(db, payload)
        db.commit()
    except ValueError as exc:
        db.rollback()
        error(422, str(exc), "事实单位、币种、期间、披露时点或修订口径不符合契约")
    except LookupError as exc:
        db.rollback()
        error(404, str(exc), "证券、来源或被更正事实不存在")
    return fact_dict(db, row, with_trace=True)


@router.get("/facts/{fact_id}/trace")
def trace(fact_id: uuid.UUID, db: Session = Depends(get_db)):
    row = db.get(Fact, fact_id)
    if not row:
        error(404, "fact_not_found", "财务事实不存在")
    return fact_dict(db, row, with_trace=True)


@router.post("/versions/{version_id}/facts", status_code=201)
def link(version_id: uuid.UUID, payload: ResearchFactLink, db: Session = Depends(get_db)):
    version = db.get(ResearchVersion, version_id)
    if not version:
        error(404, "version_not_found", "研究版本不存在")
    try:
        row, created = link_fact(db, version, payload)
        db.commit()
    except PermissionError:
        db.rollback()
        error(409, "research_version_immutable", "已发布版本输入不可改写；历史补录请走独立的审核补录接口")
    except ValueError as exc:
        db.rollback()
        error(422, str(exc), "只有已核验、未越过研究截止日且同证券的事实可以进入研究版本")
    except LookupError as exc:
        db.rollback()
        error(404, str(exc), "事实不存在或与研究证券不一致")
    return {"id": str(row.id), "version_id": str(version.id), "fact_id": str(row.fact_id),
        "field_path": row.field_path, "role": row.role, "created": created,
        "converted_value": row.converted_value, "converted_unit": row.converted_unit}


@router.post("/versions/{version_id}/facts/backfill", status_code=201)
def backfill(version_id: uuid.UUID, payload: FactBackfillLink, db: Session = Depends(get_db)):
    """Audited historical backfill for an already published version."""
    version = db.get(ResearchVersion, version_id)
    if not version:
        error(404, "version_not_found", "研究版本不存在")
    try:
        row, created, run = backfill_fact(db, version, payload)
        db.commit()
    except ValueError as exc:
        db.rollback()
        error(422, str(exc), "补录事实必须已核验、未越过研究截止日且与版本输入哈希一致")
    except LookupError as exc:
        db.rollback()
        error(404, str(exc), "事实不存在或与研究证券不一致")
    return {"id": str(row.id), "version_id": str(version.id), "fact_id": str(row.fact_id),
        "field_path": row.field_path, "created": created, "converted_value": row.converted_value,
        "converted_unit": row.converted_unit, "audit_id": str(run.id)}


@router.get("/versions/{version_id}")
def version_finance(version_id: uuid.UUID, db: Session = Depends(get_db)):
    version = db.get(ResearchVersion, version_id)
    if not version:
        error(404, "version_not_found", "研究版本不存在")
    links = db.scalars(select(ResearchFact).where(ResearchFact.version_id == version.id)).all()
    forecasts = db.scalars(select(Forecast).where(Forecast.version_id == version.id)).all()
    actuals = db.scalars(select(ActualRecord).where(ActualRecord.version_id == version.id)).all()
    cashflows = db.scalars(select(HoldingCashflow).join(Holding, Holding.id == HoldingCashflow.holding_id)
        .where(Holding.version_id == version.id).order_by(HoldingCashflow.scenario, HoldingCashflow.sequence)).all()
    available = db.scalars(select(Fact).where(Fact.security_id == version.security_id, Fact.verification_status == "verified")).all()
    return json_ready({"version_id": str(version.id), "security_id": str(version.security_id),
        "research_facts": [{"id": str(row.id), "field_path": row.field_path, "role": row.role,
            "conversion": row.conversion, "converted_value": row.converted_value, "converted_unit": row.converted_unit,
            "converted_currency": row.converted_currency, "fact": fact_dict(db, db.get(Fact, row.fact_id), with_trace=True)} for row in links],
        "forecasts": [{"id": str(row.id), "scenario": row.scenario, "period": row.period,
            "source_key": row.source_key, "period_status": row.period_status, "metric": row.metric,
            "value": row.value, "unit": row.unit, "currency": row.currency, "basis": row.basis} for row in forecasts],
        "actual_records": [actual_dict(row) for row in actuals],
        "cashflows": [{"id": str(row.id), "holding_id": str(row.holding_id), "scenario": row.scenario,
            "sequence": row.sequence, "date": row.flow_date, "kind": row.kind, "amount": row.amount,
            "currency": row.currency, "ex_date": row.ex_date, "payment_date": row.payment_date,
            "fee_rate": row.fee_rate, "tax_rate": row.tax_rate, "details": row.details,
            "rule_version": row.rule_version, "input_hash": row.input_hash} for row in cashflows],
        "verified_facts": [fact_dict(db, row, with_trace=True) for row in available]})


@router.post("/actuals/compare")
def compare(payload: ActualCompareCreate, db: Session = Depends(get_db)):
    version = db.get(ResearchVersion, payload.version_id)
    forecast = db.get(Forecast, payload.forecast_id)
    fact = db.get(Fact, payload.fact_id)
    if not version or not forecast or not fact:
        error(404, "comparison_object_not_found", "研究、预测或事实不存在")
    try:
        row, created = compare_actual(db, version, forecast, fact)
        db.commit()
    except ValueError as exc:
        db.rollback()
        error(422, str(exc), "预测与实际的证券、指标、期间、量纲、合并范围或币种不一致")
    return actual_dict(row) | {"created": created}


@router.post("/legacy/candidates")
def candidates(payload: LegacyCandidateCreate, db: Session = Depends(get_db)):
    return legacy_candidates(db, payload.security_id, payload.period_label)


@router.post("/legacy/repair")
def repair(payload: LegacyRepairCreate, db: Session = Depends(get_db)):
    version = db.get(ResearchVersion, payload.version_id)
    if not version:
        error(404, "version_not_found", "研究版本不存在")
    try:
        run, created, is_new = repair_legacy(db, version, payload.period_label, payload.links)
        db.commit()
    except ValueError as exc:
        db.rollback()
        error(422, str(exc), "待核验或冲突事实不能直接修复入模")
    return repair_dict(run, created, not is_new)
