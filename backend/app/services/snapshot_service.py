import copy
import json
from datetime import date, datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..models import Job, Quote, ResearchVersion, Review, Security, Signal, ValuationSnapshot
from .job_service import add_event
from .jsonutil import json_ready
from .research_service import numeric_summary, research_summary, signal_rows
from .time_rules import HK, hong_kong_today

SNAPSHOT_FORMULA_VERSION = "yanxu-skills-v1.1+snapshot-v1"


def make_summary(cfg: dict, built: dict, target_return: float, margin_required: float, evaluation_date: date) -> dict:
    summary = research_summary(cfg, built["values"], target_return, margin_required, evaluation_date)
    summary["research_as_of"] = (cfg.get("meta") or {}).get("asof")
    summary["evaluation_as_of"] = evaluation_date.isoformat()
    summary["cashflows"] = built.get("cashflows") or {}
    summary["target_xirr_at_max_price"] = built.get("target_checks") or {}
    checks = []
    for scenario in ("bear", "base", "bull"):
        flows = summary["cashflows"].get(scenario) or []
        observed = summary["target_xirr_at_max_price"].get(scenario)
        valid = len(flows) >= 2 and observed is not None and abs(float(observed) - target_return) <= 0.0001
        checks.append({"scenario": scenario, "cashflow_count": len(flows), "target_xirr": observed, "passed": valid})
        if not valid:
            scenario_holding = (summary.get("holding_scenarios") or {}).setdefault(scenario, {})
            scenario_holding["irr"] = None
            scenario_holding["max_price"] = None
    summary["cashflow_checks"] = checks
    calculation_valid = all(row["passed"] for row in checks)
    summary["calculation_valid"] = calculation_valid
    if not calculation_valid:
        base = summary["holding_scenarios"]["base"]
        summary["irr"] = None
        summary["max_price"] = None
        summary["holding"]["irr"] = None
        summary["holding"]["max_price"] = None
        summary["return_pass"] = None
        summary["qualified"] = False
        summary["blocking_reasons"] = [*(summary.get("blocking_reasons") or []), "逐笔现金流或目标 XIRR 无法核验"]
    return json_ready(summary)


def snapshot_dict(db: Session, row: ValuationSnapshot) -> dict:
    quote = db.get(Quote, row.quote_id)
    return json_ready({
        "id": str(row.id), "version_id": str(row.version_id), "security_id": str(row.security_id),
        "job_id": str(row.job_id), "quote_id": str(row.quote_id), "state": row.state,
        "invalid_reason": row.invalid_reason, "revision": row.revision, "as_of": row.as_of.isoformat(),
        "research_as_of": row.summary.get("research_as_of"), "evaluation_as_of": row.as_of.isoformat(),
        "input_hash": row.input_hash, "formula_version": row.formula_version, "skill_hash": row.skill_hash,
        "created_at": row.created_at.isoformat(), "confirmed_at": row.confirmed_at.isoformat() if row.confirmed_at else None,
        "quote": {"price": quote.price, "currency": quote.currency, "quoted_at": quote.quoted_at.isoformat(),
                  "fx_rate": quote.fx_rate, "source_status": quote.source_status} if quote else None,
        "summary": row.summary,
    })


def effective_snapshot(db: Session, version_id) -> ValuationSnapshot | None:
    return db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.version_id == version_id,
        ValuationSnapshot.state == "effective", ValuationSnapshot.invalid_reason.is_(None)))


def calculation_issues(summary: dict, on: date) -> list[str]:
    reasons = []
    checks = summary.get("cashflow_checks")
    if not summary.get("calculation_valid", False) or not isinstance(checks, list) or len(checks) != 3 or any(not item.get("passed") for item in checks):
        reasons.append("逐笔现金流或目标 XIRR 未通过核验")
    fx = (summary.get("caliber") or {}).get("fx")
    if not isinstance(fx, (int, float)) or fx <= 0:
        reasons.append("汇率缺失或无效")
    if not (summary.get("entry_gate") or {}).get("items"):
        reasons.append("投资准入规则缺失")
    anchor = summary.get("anchor")
    if not isinstance(anchor, (int, float)) or anchor <= 0:
        reasons.append("主锚缺失或非正，模型不适用")
    exit_date = (summary.get("holding") or {}).get("exit_date")
    try:
        if not exit_date or date.fromisoformat(exit_date) <= on:
            reasons.append("已到或超过假设退出日")
    except (TypeError, ValueError):
        reasons.append("假设退出日无效")
    return reasons


def read_validity(db: Session, row: ValuationSnapshot, on: date | None = None, *, include_state: bool = True) -> dict:
    current_date = on or hong_kong_today()
    reasons = []
    quote = db.get(Quote, row.quote_id)
    if include_state and (row.state != "effective" or row.invalid_reason):
        reasons.append(row.invalid_reason or f"快照状态为 {row.state}")
    if row.as_of < current_date:
        reasons.append("评估日已跨日，当前资格失效")
    if row.as_of > current_date:
        reasons.append("评估日晚于当前香港日期")
    reasons.extend(calculation_issues(row.summary, current_date))
    if not quote or quote.source_status != "linked":
        reasons.append("报价来源不可用")
    for item in (row.summary.get("entry_gate") or {}).get("items") or []:
        if item.get("permanent") or item.get("kind") != "disclosure":
            continue
        next_review = item.get("next_review")
        if not next_review:
            reasons.append("关键证据缺少复核日期")
        elif date.fromisoformat(next_review) < current_date:
            reasons.append("关键证据已过期")
    reasons = list(dict.fromkeys(reasons))
    return {"is_current": not reasons, "invalid_reasons": reasons, "read_date": current_date.isoformat()}


CURRENT_RULE_FLAGS = ("price_to_line", "return_pass", "margin_pass", "fundamental_pass", "evidence_pass")


def apply_current_validity(summary: dict, is_current: bool, reasons: list[str]) -> dict:
    """Apply one current-qualification contract to detail, pool, signals and CSV."""
    if is_current:
        return summary
    for flag in CURRENT_RULE_FLAGS:
        summary[flag] = None
    summary.update(qualified=False, risk_blocked=True, current_qualified=False, current_is_valid=False)
    summary["blocking_reasons"] = list(dict.fromkeys([*(summary.get("blocking_reasons") or []), *reasons]))
    return summary


def current_research_state(db: Session, version: ResearchVersion, on: date | None = None) -> dict:
    from ..api.versions import normalize_summary
    security = db.get(Security, version.security_id)
    enabled = bool(security and security.snapshot_read_enabled)
    published = normalize_summary(version, db)
    row = effective_snapshot(db, version.id) if enabled else None
    if not row:
        reason = "快照读取已关闭，当前资格不可得" if not enabled else "尚无有效当前快照，发布时资格不代表当前资格"
        return {"published": published, "current": None, "snapshot": None, "read_enabled": enabled,
                "current_qualified": False, "current_is_valid": False, "current_unavailable_reason": reason}
    validity = read_validity(db, row, on)
    current = numeric_summary(copy.deepcopy(row.summary))
    current = apply_current_validity(current, validity["is_current"], validity["invalid_reasons"])
    current["current_qualified"] = current["qualified"]
    current["current_is_valid"] = validity["is_current"]
    return {"published": published, "current": json_ready(current),
            "snapshot": {**snapshot_dict(db, row), "validity": validity}, "read_enabled": enabled,
            "current_qualified": current["qualified"], "current_is_valid": validity["is_current"],
            "current_unavailable_reason": None if validity["is_current"] else "；".join(validity["invalid_reasons"])}


def review_snapshot(db: Session, snapshot_id, action: str, reason: str, expected_revision: int) -> ValuationSnapshot | None:
    original = db.get(ValuationSnapshot, snapshot_id)
    if not original:
        return None
    # All financial and snapshot commit paths lock job -> security -> version.
    job = db.scalar(select(Job).where(Job.id == original.job_id).with_for_update().execution_options(populate_existing=True))
    security = db.scalar(select(Security).where(Security.id == original.security_id).with_for_update())
    base = db.scalar(select(ResearchVersion).where(ResearchVersion.id == original.version_id).with_for_update().execution_options(populate_existing=True))
    row = db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.id == snapshot_id).with_for_update().execution_options(populate_existing=True))
    if not job or not security or not base or not row or row.revision != expected_revision or row.state != "pending_review":
        raise ValueError("snapshot_revision_conflict")
    if job.state != "pending_review" or job.run_token is not None:
        raise ValueError("snapshot_job_not_reviewable")
    if action == "approve" and not security.snapshot_write_enabled:
        raise ValueError("snapshot_mode_disabled")
    latest = db.scalar(select(ResearchVersion).where(ResearchVersion.security_id == security.id,
        ResearchVersion.status == "published").order_by(ResearchVersion.number.desc()).limit(1))
    quote = db.get(Quote, row.quote_id)
    if not latest or latest.id != base.id or base.status != "published":
        raise ValueError("snapshot_base_changed")
    if not quote or quote.security_id != security.id or quote.quoted_at.astimezone(HK).date() != row.as_of:
        raise ValueError("snapshot_quote_invalid")
    if action == "approve":
        validity = read_validity(db, row, include_state=False)
        if validity["invalid_reasons"]:
            if row.as_of != hong_kong_today():
                raise ValueError("snapshot_expired")
            raise ValueError("snapshot_calculation_invalid")
        current = db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.version_id == base.id,
            ValuationSnapshot.state == "effective", ValuationSnapshot.id != row.id))
        if current:
            current_quote = db.get(Quote, current.quote_id)
            if current_quote and current_quote.quoted_at > quote.quoted_at:
                raise ValueError("snapshot_quote_stale")
            if current_quote and current_quote.quoted_at == quote.quoted_at and current_quote.request_hash != quote.request_hash:
                raise ValueError("snapshot_quote_conflict")
    # Validity, including cross-day and evidence expiry, was checked above under locks.
    now = datetime.now(timezone.utc)
    if action == "approve":
        db.execute(update(ValuationSnapshot).where(ValuationSnapshot.version_id == base.id,
            ValuationSnapshot.state == "effective", ValuationSnapshot.id != row.id).values(
            state="superseded", invalid_reason=f"由快照 {row.id} 替代"))
        row.state = "effective"
        row.confirmed_at = now
        job.state = "published"
        for item in signal_rows(row.summary):
            db.add(Signal(version_id=base.id, snapshot_id=row.id, quote_id=quote.id, rule=item["rule"],
                threshold=item["threshold"], observed=json.dumps(item["observed"], ensure_ascii=False),
                result="pass" if item["passed"] else "blocked", reason=item["reason"], reviewed_at=now))
    else:
        row.state = "rejected"
        job.state = "rejected"
    row.revision += 1
    job.finished_at = now
    job.lease_until = None
    job.run_token = None
    db.add(Review(version_id=base.id, job_id=job.id, snapshot_id=row.id,
                  action="snapshot_approved" if action == "approve" else "snapshot_rejected",
                  reason=reason, expected_revision=expected_revision,
                  details={"input_hash": row.input_hash, "quote_id": str(quote.id)}))
    add_event(db, job, job.state, reason, {"snapshot_id": str(row.id), "base_version_id": str(base.id)})
    db.commit()
    return row
