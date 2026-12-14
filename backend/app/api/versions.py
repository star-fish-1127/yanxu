import copy
import csv
import io
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import (ActualRecord, Artifact, Forecast, Holding, Job, ResearchVersion, Review, Security, Signal,
                      Validation, Valuation, ValuationSnapshot)
from ..schemas import ActualCreate, ReviewCreate
from ..services.calculations import discount_cap, prediction_variance
from ..services.jsonutil import hash_json, json_ready, sha256_file
from ..services.research_service import NUMERIC_SUMMARY_FIELDS, numeric_summary
from ..services.snapshot_service import apply_current_validity, current_research_state, snapshot_dict
from ..services.thresholds import resolve_thresholds
from .helpers import error

router = APIRouter(tags=["research"])


def artifact_rows(db: Session, version_id) -> list[dict]:
    rows = db.scalars(select(Artifact).where(Artifact.version_id == version_id).order_by(Artifact.relative_path)).all()
    return [{"id": str(row.id), "kind": row.kind, "name": Path(row.relative_path).name, "relative_path": row.relative_path, "sha256": row.sha256, "size": row.size, "mime": row.mime, "download_url": f"/api/v1/versions/{version_id}/artifacts/{row.id}"} for row in rows]


def normalize_summary(version: ResearchVersion, db: Session | None = None) -> dict:
    """Read-only field contract with traceable thresholds; unknown never means pass/fail."""
    summary = copy.deepcopy(version.summary or {})
    summary["as_of"] = summary.get("as_of") or version.as_of.isoformat()
    holding = summary.get("holding") or {}
    resolved = resolve_thresholds(version)
    target, required = resolved["target_return"], resolved["margin_required"]
    summary["target_return"] = target
    summary["margin_required"] = required
    summary["threshold_sources"] = resolved["sources"]
    margin = summary.get("safety_margin", summary.get("margin"))
    explicit_margin_pass = summary.get("margin_pass")
    if explicit_margin_pass is None and margin is not None and required is not None:
        explicit_margin_pass = float(margin) >= float(required)
    summary["margin_pass"] = explicit_margin_pass
    anchor = summary.get("anchor")
    if summary.get("discount_cap") is None and anchor is not None and required is not None:
        cap = discount_cap(__import__("decimal").Decimal(str(anchor)), __import__("decimal").Decimal(str(required)))
        summary["discount_cap"] = float(cap) if cap is not None else None
    lights = []
    for index, raw in enumerate(summary.get("lights") or []):
        item = dict(raw or {})
        state = item.get("state") or item.get("result") or "未知"
        observed = item.get("observed")
        if observed is None:
            observed = item.get("value") if not str(item.get("value", "")).startswith("=") else "见原 Skill 信号公式"
        lights.append({
            "name": item.get("name") or f"信号 {index + 1}", "state": state, "result": state,
            "as_of": item.get("as_of") or item.get("asof") or summary["as_of"], "asof": item.get("as_of") or item.get("asof") or summary["as_of"],
            "observed": observed if observed is not None and observed != "" else "未记录",
            "threshold": item.get("threshold") or item.get("green") or item.get("test") or "按原 Skill 信号公式",
            "blocker": bool(item.get("blocker")),
            "note": item.get("note") or item.get("reason") or item.get("yellow") or "详见来源与质量验收记录",
        })
    summary["lights"] = lights
    if summary.get("risk_blocked") and not summary.get("blocking_reasons"):
        red = [row["name"] for row in lights if row["state"] == "红"]
        summary["blocking_reasons"] = [f"红灯或关键风险：{'、'.join(red)}"] if red else ["存在未通过信号，请查看信号灯与验收记录"]
    return numeric_summary(summary)


def version_brief(db: Session, version: ResearchVersion) -> dict:
    security = db.get(Security, version.security_id)
    return {"id": str(version.id), "security_id": str(version.security_id), "security_name": security.name, "ticker": f"{security.code}.HK", "number": version.number, "kind": version.kind, "status": version.status, "as_of": version.as_of.isoformat(), "revision": version.revision, "model_version": version.model_version, "comparison_basis": version.comparison_basis, "is_demo": security.is_demo, "summary": normalize_summary(version, db), "published_at": version.published_at.isoformat() if version.published_at else None}


@router.get("/versions")
def versions(security_id: uuid.UUID | None = None, status: str | None = None, limit: int = Query(default=100, le=500), db: Session = Depends(get_db)):
    query = select(ResearchVersion).order_by(ResearchVersion.created_at.desc()).limit(limit)
    if security_id:
        query = query.where(ResearchVersion.security_id == security_id)
    if status:
        query = query.where(ResearchVersion.status == status)
    return {"versions": [version_brief(db, row) for row in db.scalars(query).all()]}


@router.get("/versions/{version_id}")
def version_detail(version_id: uuid.UUID, db: Session = Depends(get_db)):
    version = db.get(ResearchVersion, version_id)
    if not version:
        error(404, "version_not_found", "研究版本不存在")
    forecasts = db.scalars(select(Forecast).where(Forecast.version_id == version_id)).all()
    valuations = db.scalars(select(Valuation).where(Valuation.version_id == version_id)).all()
    holdings = db.scalars(select(Holding).where(Holding.version_id == version_id)).all()
    validations = db.scalars(select(Validation).where(Validation.version_id == version_id)).all()
    reviews = db.scalars(select(Review).where(Review.version_id == version_id, Review.snapshot_id.is_(None)).order_by(Review.created_at.desc())).all()
    snapshot_reviews = db.scalars(select(Review).where(Review.version_id == version_id, Review.snapshot_id.is_not(None)).order_by(Review.created_at.desc())).all()
    signals = db.scalars(select(Signal).where(Signal.version_id == version_id, Signal.snapshot_id.is_(None))).all()
    snapshots = db.scalars(select(ValuationSnapshot).where(ValuationSnapshot.version_id == version_id).order_by(ValuationSnapshot.created_at.desc())).all()
    return json_ready({**version_brief(db, version), "job_id": str(version.job_id) if version.job_id else None, "base_version_id": str(version.base_version_id) if version.base_version_id else None, "inputs": version.inputs, "skill_hash": version.skill_hash, "content_hash": version.content_hash,
        "forecasts": [{"scenario": row.scenario, "period": row.period, "source_key": row.source_key, "period_status": row.period_status, "metric": row.metric, "value": row.value, "unit": row.unit, "currency": row.currency, "basis": row.basis} for row in forecasts],
        "valuations": [{"scenario": row.scenario, "method": row.method, "value": row.value, "currency": row.currency, "basis": row.basis} for row in valuations],
        "holdings": [{"scenario": row.scenario, "irr": row.irr, "cumulative_return": row.cumulative_return, "max_price": row.max_price, "exit_value": row.exit_value, "cashflows": row.cashflows, "basis": row.basis} for row in holdings],
        "validations": [{"check_name": row.check_name, "status": row.status, "details": row.details, "log_path": row.log_path, "created_at": row.created_at.isoformat()} for row in validations],
        "signals": [{"rule": row.rule, "threshold": row.threshold, "observed": row.observed, "result": row.result, "reason": row.reason} for row in signals],
        "reviews": [{"id": str(row.id), "job_id": str(row.job_id) if row.job_id else None, "reviewer": row.reviewer, "action": row.action, "reason": row.reason, "details": row.details, "created_at": row.created_at.isoformat(), "expected_revision": row.expected_revision} for row in reviews],
        "snapshot_reviews": [{"id": str(row.id), "snapshot_id": str(row.snapshot_id), "reviewer": row.reviewer, "action": row.action, "reason": row.reason, "created_at": row.created_at.isoformat()} for row in snapshot_reviews],
        "current_state": current_research_state(db, version), "snapshots": [snapshot_dict(db, row) for row in snapshots], "artifacts": artifact_rows(db, version_id)})


@router.get("/securities/{security_id}/research")
def security_research(security_id: uuid.UUID, db: Session = Depends(get_db)):
    rows = db.scalars(select(ResearchVersion).where(ResearchVersion.security_id == security_id).order_by(ResearchVersion.number.desc())).all()
    return {"versions": [version_brief(db, row) for row in rows]}


@router.get("/versions/{version_id}/artifacts/{artifact_id}")
def download(version_id: uuid.UUID, artifact_id: uuid.UUID, db: Session = Depends(get_db)):
    row = db.get(Artifact, artifact_id)
    if not row or row.version_id != version_id:
        error(404, "artifact_not_found", "成果不存在")
    root = (get_settings().var_dir / "versions" / str(version_id)).resolve()
    path = (root / row.relative_path).resolve()
    try:
        path.relative_to(root)
    except ValueError:
        error(403, "path_escape", "非法成果路径")
    if path.is_symlink() or not path.is_file():
        error(404, "artifact_missing", "成果文件缺失或路径不安全")
    if sha256_file(path) != row.sha256:
        error(409, "artifact_tampered", "成果哈希不匹配，已阻断下载")
    return FileResponse(path, media_type=row.mime, filename=path.name)


def _publication_errors(db: Session, version: ResearchVersion) -> list[str]:
    errors = []
    job = db.get(Job, version.job_id) if version.job_id else None
    if not job or job.version_id != version.id or job.state != "pending_review" or job.run_token is not None:
        errors.append("版本与任务归属、待复核状态或运行令牌不一致")
        return errors
    if job.base_version_id != version.base_version_id or job.kind != version.kind:
        errors.append("版本基线或任务类型不一致")
    artifacts = db.scalars(select(Artifact).where(Artifact.version_id == version.id)).all()
    checks = db.scalars(select(Validation).where(Validation.version_id == version.id)).all()
    required_artifacts = {"input_json", "xlsx", "md", "docx", "spec_json", "machine_result", "mapping_json"}
    kinds = [row.kind for row in artifacts]
    for kind in sorted(required_artifacts - set(kinds)):
        errors.append(f"缺少成果类型 {kind}")
    for kind in required_artifacts:
        if kinds.count(kind) != 1 and kind in kinds:
            errors.append(f"成果类型 {kind} 重复")
    if any(row.job_id != job.id for row in artifacts):
        errors.append("存在不属于本任务的成果")
    required_checks = {"build_tracker", "report_builder", "verify_tracker", "verify_deep_acceptance", "verify_report", "verify_holding", "entry_gate_semantics"}
    if (version.summary or {}).get("model") == "cyclical":
        required_checks.add("verify_cyclical")
    strategy = str((version.summary or {}).get("report_strategy", ""))
    if strategy.startswith("generic:") or strategy in {"special:build_report_netease.py", "special:build_report_tsingtao.py"}:
        required_checks.add("verify_report_context")
    check_map = {row.check_name: row for row in checks}
    if len(check_map) != len(checks):
        errors.append("验收项目存在重复记录")
    for name in sorted(required_checks - set(check_map)):
        errors.append(f"缺少验收 {name}")
    for row in checks:
        if row.job_id != job.id:
            errors.append(f"验收 {row.check_name} 不属于本任务")
        if row.status != "passed":
            errors.append(f"验收 {row.check_name} 未通过")
    artifact_map = {row.relative_path: row for row in artifacts}
    for name in sorted(required_checks - {"entry_gate_semantics"}):
        check = check_map.get(name)
        if not check or not check.log_path or check.log_path not in artifact_map:
            errors.append(f"验收 {name} 缺少同版本日志")
    root = get_settings().var_dir / "versions" / str(version.id)
    for row in artifacts:
        path = (root / row.relative_path).resolve()
        try:
            path.relative_to(root.resolve())
        except ValueError:
            errors.append(f"成果路径越界：{row.relative_path}")
            continue
        if not path.is_file() or path.is_symlink() or sha256_file(path) != row.sha256:
            errors.append(f"成果缺失或哈希变化：{row.relative_path}")
    if errors:
        return errors
    try:
        machine = next(row for row in artifacts if row.kind == "machine_result")
        result = json.loads((root / machine.relative_path).read_text(encoding="utf-8"))
        if result.get("version_id") != str(version.id) or result.get("job_id") != str(job.id):
            errors.append("机器结果的版本或任务号不一致")
        if result.get("summary", {}).get("input_hash") != hash_json(version.inputs):
            errors.append("机器结果与版本输入哈希不一致")
        workbook = next(row for row in artifacts if row.kind == "xlsx")
        if result.get("summary", {}).get("workbook_hash") != workbook.sha256:
            errors.append("机器结果与工作簿哈希不一致")
        if not isinstance(result.get("mappings"), list):
            errors.append("机器结果缺少字段映射")
        if job.kind in {"initial", "financial_update"} and not result.get("mappings"):
            errors.append("首次研究或财报更新没有实际入模字段")
        spec_artifact = next(row for row in artifacts if row.kind == "spec_json")
        spec = json.loads((root / spec_artifact.relative_path).read_text(encoding="utf-8"))
        expected = {"workbook": workbook.relative_path, "md": next(row.relative_path for row in artifacts if row.kind == "md"), "docx": next(row.relative_path for row in artifacts if row.kind == "docx")}
        for key, relative in expected.items():
            if spec.get(key) != relative:
                errors.append(f"spec.{key} 与本版本成果不一致")
    except (ValueError, TypeError, KeyError, StopIteration) as exc:
        errors.append(f"机器结果或 spec 无法核验：{type(exc).__name__}")
    return errors


@router.post("/versions/{version_id}/review")
def review(version_id: uuid.UUID, payload: ReviewCreate, db: Session = Depends(get_db)):
    version = db.get(ResearchVersion, version_id)
    if not version:
        error(404, "version_not_found", "研究版本不存在")
    # Same lock order as snapshot confirmation and worker final commit: job -> security -> version.
    if version.job_id:
        db.scalar(select(Job).where(Job.id == version.job_id).with_for_update())
    db.scalar(select(Security).where(Security.id == version.security_id).with_for_update())
    version = db.scalar(select(ResearchVersion).where(ResearchVersion.id == version_id).with_for_update().execution_options(populate_existing=True))
    if version.status != "pending_review" or not version.job_id:
        error(409, "version_not_reviewable", "版本不在人工复核状态")
    security = db.get(Security, version.security_id)
    if security.is_demo:
        error(422, "demo_cannot_publish", "演示或合成样本不能正式发布")
    if payload.action == "approve":
        publication_errors = _publication_errors(db, version)
        if publication_errors:
            if any("哈希变化" in item or "路径越界" in item for item in publication_errors):
                db.add(Validation(version_id=version.id, job_id=version.job_id, check_name="artifact_integrity", status="failed", details={"errors": publication_errors}))
                db.commit()
                error(409, "artifact_tampered", "成果缺失、路径越界或被篡改，禁止发布")
            if any("缺失" in item and "成果" in item for item in publication_errors):
                db.add(Validation(version_id=version.id, job_id=version.job_id, check_name="publication_completeness", status="failed", details={"errors": publication_errors}))
                db.commit()
            error(422, "publication_incomplete", "；".join(publication_errors[:8]))
    target_status = "published" if payload.action == "approve" else "rejected"
    result = db.execute(update(ResearchVersion).where(ResearchVersion.id == version_id, ResearchVersion.revision == payload.expected_revision, ResearchVersion.status == "pending_review").values(status=target_status, revision=ResearchVersion.revision + 1, reviewed_at=datetime.now(timezone.utc), published_at=datetime.now(timezone.utc) if payload.action == "approve" else None))
    if result.rowcount != 1:
        db.rollback()
        error(409, "revision_conflict", "版本已被其他复核操作更新")
    if payload.action == "approve":
        db.execute(update(ValuationSnapshot).where(ValuationSnapshot.security_id == version.security_id,
            ValuationSnapshot.state == "effective").values(state="invalidated",
            invalid_reason=f"新研究版本 V{version.number} 已发布"))
    db.add(Review(version_id=version_id, job_id=version.job_id, action=payload.action, reason=payload.reason, expected_revision=payload.expected_revision))
    job = db.get(Job, version.job_id)
    job.state = target_status
    job.finished_at = datetime.now(timezone.utc)
    db.commit()
    return {"version_id": str(version_id), "status": target_status, "revision": payload.expected_revision + 1}


@router.post("/versions/{version_id}/actuals", status_code=201)
def add_actual(version_id: uuid.UUID, payload: ActualCreate, db: Session = Depends(get_db)):
    version = db.get(ResearchVersion, version_id)
    if not version:
        error(404, "version_not_found", "研究版本不存在")
    forecast = None
    if payload.forecast_id:
        forecast = db.get(Forecast, payload.forecast_id)
        if not forecast or forecast.version_id != version.id:
            error(422, "comparison_identity_mismatch", "归档必须明确选择属于本研究版本的预测")
        if (forecast.metric, forecast.period, forecast.basis) != (payload.metric, payload.period, payload.basis):
            error(422, "basis_mismatch", "实际披露与所选预测的指标、期间或口径不一致")
    from app.services.finance_service import archive_actual
    variance = prediction_variance(payload.value, forecast.value) if forecast else {"difference": None, "rate": None}
    actual = archive_actual(db, version, forecast, payload.metric, payload.period, payload.basis, payload.value)
    actual.source_id = payload.source_id
    actual.difference, actual.rate = variance["difference"], variance["rate"]
    if forecast and variance["rate"] is None:
        actual.comparison_reason = "零基数不计算偏差率"
    db.add(actual)
    db.commit()
    return json_ready({"id": str(actual.id), "forecast_id": str(forecast.id) if forecast else None,
        "scenario": forecast.scenario if forecast else None, "comparison_status": actual.comparison_status,
        "actual_value": actual.value, "actual_unit": actual.value_unit, "actual_currency": actual.value_currency,
        "entry_type": actual.entry_type, "unit_status": actual.unit_status,
        "actual_normalized_value": actual.normalized_value, "normalized_unit": actual.normalized_unit,
        "normalized_currency": actual.normalized_currency, "normalized_difference": actual.normalized_difference,
        "unit_note": "兼容归档按录入单位显示，原始单位无法判断时标注待核验" if actual.unit_status == "pending_review" else None,
        **variance})


def _pool_data(db: Session, include_demo: bool, price_to_line: bool | None, risk_blocked: bool | None, qualified: bool | None, sort: str, order: str, return_pass: bool | None = None, margin_pass: bool | None = None, fundamental_pass: bool | None = None, evidence_pass: bool | None = None) -> list[dict]:
    rows = db.scalars(select(ResearchVersion).where(ResearchVersion.status == "published").order_by(ResearchVersion.security_id, ResearchVersion.number.desc())).all()
    latest = []
    seen = set()
    for row in rows:
        if row.security_id in seen:
            continue
        seen.add(row.security_id)
        security = db.get(Security, row.security_id)
        if security.is_demo and not include_demo:
            continue
        state = current_research_state(db, row)
        published = state["published"]
        snapshot = state["snapshot"]
        summary = copy.deepcopy(state["current"] or published)
        current_valid = bool(state.get("current_is_valid"))
        unavailable_reason = state.get("current_unavailable_reason") or "；".join((snapshot or {}).get("validity", {}).get("invalid_reasons") or [])
        if not current_valid:
            summary = apply_current_validity(summary, False, [unavailable_reason or "当前快照无效"])
        if price_to_line is not None and summary.get("price_to_line") is not price_to_line:
            continue
        if risk_blocked is not None and summary.get("risk_blocked") is not risk_blocked:
            continue
        if qualified is not None and summary.get("qualified") is not qualified:
            continue
        requested = {"return_pass": return_pass, "margin_pass": margin_pass, "fundamental_pass": fundamental_pass, "evidence_pass": evidence_pass}
        if any(expected is not None and summary.get(field) is not expected for field, expected in requested.items()):
            continue
        latest.append({**version_brief(db, row),
            **{k: summary.get(k) for k in ("price", "anchor", "safety_margin", "irr", "bear_return", "max_price", "model", "conclusion", "price_to_line", "risk_blocked", "qualified", "blocking_reasons", "target_return", "margin_required", "margin_pass", "discount_cap", "return_pass", "fundamental_pass", "evidence_pass")},
            "published_summary": published, "current_summary": state["current"], "snapshot": snapshot,
            "version_id": str(row.id), "snapshot_id": snapshot["id"] if snapshot else None,
            "current_qualified": current_valid and bool(summary.get("qualified")), "current_is_valid": current_valid,
            "current_unavailable_reason": unavailable_reason or None,
            "research_as_of": row.as_of.isoformat(), "evaluation_as_of": snapshot["as_of"] if snapshot else None,
            "quote_at": snapshot["quote"]["quoted_at"] if snapshot and snapshot.get("quote") else None,
            "current_source": "valuation_snapshot" if current_valid else "unavailable"})
    allowed = {"safety_margin", "irr", "price", "anchor", "as_of", "number"}
    key = sort if sort in allowed else "safety_margin"
    if key in NUMERIC_SUMMARY_FIELDS:
        latest.sort(key=lambda row: (row.get(key) is None, float(row.get(key)) if row.get(key) is not None else 0), reverse=order == "desc")
    else:
        latest.sort(key=lambda row: (row.get(key) is None, row.get(key)), reverse=order == "desc")
    return latest


@router.get("/pool")
def pool(include_demo: bool = False, price_to_line: bool | None = None, risk_blocked: bool | None = None, qualified: bool | None = None, return_pass: bool | None = None, margin_pass: bool | None = None, fundamental_pass: bool | None = None, evidence_pass: bool | None = None, sort: str = "safety_margin", order: str = "desc", db: Session = Depends(get_db)):
    rows = _pool_data(db, include_demo, price_to_line, risk_blocked, qualified, sort, order, return_pass, margin_pass, fundamental_pass, evidence_pass)
    return {"stocks": rows, "count": len(rows), "filters": {"include_demo": include_demo, "price_to_line": price_to_line, "risk_blocked": risk_blocked, "qualified": qualified, "return_pass": return_pass, "margin_pass": margin_pass, "fundamental_pass": fundamental_pass, "evidence_pass": evidence_pass, "sort": sort, "order": order}}


@router.get("/pool/export.csv")
def export_pool(include_demo: bool = False, price_to_line: bool | None = None, risk_blocked: bool | None = None, qualified: bool | None = None, return_pass: bool | None = None, margin_pass: bool | None = None, fundamental_pass: bool | None = None, evidence_pass: bool | None = None, sort: str = "safety_margin", order: str = "desc", db: Session = Depends(get_db)):
    rows = _pool_data(db, include_demo, price_to_line, risk_blocked, qualified, sort, order, return_pass, margin_pass, fundamental_pass, evidence_pass)
    output = io.StringIO()
    fields = ["security_id", "version_id", "snapshot_id", "security_name", "ticker", "as_of", "research_as_of", "quote_at", "evaluation_as_of", "current_source", "current_is_valid", "current_unavailable_reason", "blocking_reasons", "model", "price", "anchor", "safety_margin", "irr", "bear_return", "max_price", "target_return", "margin_required", "discount_cap", "price_to_line", "return_pass", "margin_pass", "fundamental_pass", "evidence_pass", "risk_blocked", "qualified"]
    writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        safe = {key: ("'" + str(value) if isinstance(value, str) and value.startswith(("=", "+", "@", "\t")) else value) for key, value in row.items()}
        writer.writerow(safe)
    return StreamingResponse(iter(["\ufeff" + output.getvalue()]), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": "attachment; filename=yanxu-pool.csv"})


@router.get("/signals")
def signals(include_demo: bool = False, db: Session = Depends(get_db)):
    stocks = _pool_data(db, include_demo, None, None, None, "safety_margin", "desc")
    result = []
    for stock in stocks:
        snapshot = stock.get("snapshot")
        if snapshot:
            rows = db.scalars(select(Signal).where(Signal.snapshot_id == snapshot["id"])).all()
        else:
            rows = db.scalars(select(Signal).where(Signal.version_id == stock["id"], Signal.snapshot_id.is_(None))).all()
        for row in rows:
            current_valid = bool(stock.get("current_is_valid"))
            result.append({"security_name": stock["security_name"], "ticker": stock["ticker"], "version_id": stock["id"],
                "snapshot_id": str(row.snapshot_id) if row.snapshot_id else None, "as_of": stock["research_as_of"],
                "evaluation_as_of": stock["evaluation_as_of"], "quote_at": stock["quote_at"],
                "rule": row.rule, "threshold": row.threshold, "observed": row.observed,
                "result": row.result if current_valid else "blocked",
                "reason": row.reason if current_valid else (stock.get("current_unavailable_reason") or "当前快照无效，入库时信号不代表当前资格"),
                "current_is_valid": current_valid})
    return {"signals": result, "count": len(result), "not_advice": True}


@router.get("/compare")
def compare(from_version: uuid.UUID = Query(alias="from"), to_version: uuid.UUID = Query(alias="to"), db: Session = Depends(get_db)):
    old, new = db.get(ResearchVersion, from_version), db.get(ResearchVersion, to_version)
    if not old or not new:
        error(404, "version_not_found", "对比版本不存在")
    if old.security_id != new.security_id or old.comparison_basis != new.comparison_basis:
        error(422, "comparison_basis_mismatch", "证券、报告期、币种、模型或目标收益率不一致，禁止直接比较")
    keys = ("price", "anchor", "safety_margin", "irr", "bear_return", "max_price", "stress")
    changes = []
    for key in keys:
        before, after = old.summary.get(key), new.summary.get(key)
        try:
            difference = float(after) - float(before) if before is not None and after is not None else None
        except (TypeError, ValueError):
            difference = None
        changes.append({"metric": key, "before": before, "after": after, "difference": difference})
    return {"security_id": str(old.security_id), "from": version_brief(db, old), "to": version_brief(db, new), "changes": changes, "basis": new.comparison_basis}


@router.get("/glossary")
def glossary(q: str = ""):
    from ..services.glossary import TERMS
    return {"terms": [{"term": term, "definition": definition} for term, definition in TERMS if q.lower() in term.lower() or q in definition], "count": len(TERMS)}
