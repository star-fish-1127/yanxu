import argparse
import hashlib
import json
import os
import shutil
import threading
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError

from .config import get_settings
from .db import SessionLocal
from .models import Artifact, Fact, Forecast, Holding, HoldingCashflow, Job, Quote, ResearchFact, ResearchVersion, Review, Security, Signal, Source, Validation, Valuation, ValuationSnapshot
from .services.agent_service import AgentError, DoubaoAgent, redact
from .services.draft_service import apply_draft, collect_evidence, resolve_model_type
from .services.finance_service import compile_selected_facts, definition_for, forecast_period, normalize_value, period_bounds
from .services.job_service import RUNNING_STATES, add_event, heartbeat_job, mark_finished
from .services.jsonutil import hash_json, json_default, json_ready, sha256_file
from .services.research_service import research_summary, signal_rows
from .services.skill_service import SkillError, SkillService
from .services.snapshot_service import SNAPSHOT_FORMULA_VERSION, make_summary
from .services.thresholds import resolve_thresholds
from .services.time_rules import HK

ACTIVE = set(RUNNING_STATES) - {"queued"}
LEASE_SECONDS = 900


def _lock_active(db, job_id: uuid.UUID, token: str) -> Job | None:
    """Refresh a possibly stale Worker object under row lock and token/state conditions."""
    return db.scalar(select(Job).where(Job.id == job_id, Job.run_token == token,
                                      Job.state.in_(RUNNING_STATES)).with_for_update().execution_options(populate_existing=True))


def _assert_active(db, job: Job, token: str):
    marker = get_settings().var_dir / "jobs" / str(job.id) / "CANCELLED"
    if marker.exists() or _lock_active(db, job.id, token) is None:
        raise AgentError("cancelled", "任务已取消、被接管或运行令牌失效")


def _transition_job(db, job: Job, token: str, state: str, message: str, data: dict | None = None):
    result = db.execute(update(Job).where(Job.id == job.id, Job.run_token == token,
                                          Job.state.in_(RUNNING_STATES)).values(state=state, heartbeat=datetime.now(timezone.utc)).execution_options(synchronize_session=False))
    if result.rowcount != 1:
        db.rollback()
        raise AgentError("cancelled", "任务状态或运行令牌已变化，拒绝阶段更新")
    db.refresh(job)
    add_event(db, job, state, message, data)
    db.commit()


def recover_expired_jobs(db) -> int:
    now = datetime.now(timezone.utc)
    rows = db.scalars(select(Job).where(Job.state.in_(ACTIVE), Job.lease_until < now).with_for_update(skip_locked=True)).all()
    for job in rows:
        old_token = job.run_token
        job.state = "failed"
        job.error_code = "lease_expired_external_unknown"
        job.error_message = "执行租约过期，旧外部进程状态未知；未自动重发，请人工确认后重试"
        job.retryable = True
        job.finished_at = now
        job.lease_until = None
        job.run_token = None
        add_event(db, job, "failed", job.error_message, {"invalidated_token": old_token, "manual_recovery_required": True})
    if rows:
        db.commit()
    return len(rows)


def claim_next() -> tuple[uuid.UUID, str] | None:
    with SessionLocal() as db:
        recover_expired_jobs(db)
        job = db.scalar(select(Job).where(Job.state == "queued").order_by(Job.created_at).with_for_update(skip_locked=True))
        if not job:
            return None
        token = uuid.uuid4().hex
        job.run_token = token
        job.state = "resolving"
        job.started_at = datetime.now(timezone.utc)
        job.heartbeat = job.started_at
        job.lease_until = job.started_at + timedelta(seconds=LEASE_SECONDS)
        add_event(db, job, "resolving", "worker 已领取任务并分配运行令牌")
        db.commit()
        return job.id, token


def _heartbeat_loop(job_id: uuid.UUID, token: str, stop: threading.Event):
    while not stop.wait(LEASE_SECONDS / 3):
        try:
            with SessionLocal() as db:
                if not heartbeat_job(db, job_id, token, LEASE_SECONDS):
                    return
        except Exception:
            return


def _artifact(db, version: ResearchVersion, job: Job, source: Path, staging: Path, relative: str, kind: str):
    target = staging / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(target.name + f".tmp-{uuid.uuid4().hex}")
    shutil.copyfile(source, temporary)
    os.replace(temporary, target)
    mime = {".json": "application/json", ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".md": "text/markdown", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".log": "text/plain"}.get(target.suffix, "application/octet-stream")
    db.add(Artifact(version_id=version.id, job_id=job.id, kind=kind, relative_path=relative, sha256=sha256_file(target), size=target.stat().st_size, mime=mime))


def _copy_baseline_artifacts(base: ResearchVersion | None, job_dir: Path, company_json: Path):
    """Reuse only a calibrated spec, never an old report or machine result."""
    if not base:
        return
    cfg = json.loads(company_json.read_text(encoding="utf-8"))
    old_target = ((base.inputs.get("deep") or {}).get("holding") or {}).get("target_irr", 0.10)
    new_target = (cfg.get("deep") or {}).get("holding", {}).get("target_irr", 0.10)
    if float(old_target) != float(new_target):
        return
    target = Path(cfg["deep"]["report_path"]).with_suffix(".spec.json")
    artifacts = db_rows = None
    with SessionLocal() as db:
        artifacts = db.query(Artifact).filter(Artifact.version_id == base.id, Artifact.kind == "spec_json").all()
        for old in artifacts:
            source = get_settings().var_dir / "versions" / str(base.id) / old.relative_path
            if not source.is_file() or sha256_file(source) != old.sha256:
                raise SkillError("baseline_artifact_invalid", "基线 spec 缺失或哈希不一致")
            _artifact_target = target
            _artifact_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, _artifact_target)
            return


def _persist_sources(db, security: Security, draft: dict, evidence: list[dict]) -> dict[str, uuid.UUID]:
    ids = {}
    evidence_by_id = {row["id"]: row for row in evidence}
    for raw in draft.get("sources", []):
        record = evidence_by_id[raw["id"]]
        source = Source(security_id=security.id, title=raw["title"], url=raw["reference"], archive_path=record["stored_path"], locator=raw["locator"], published_at=datetime.strptime(raw["published_at"], "%Y-%m-%d").date(), sha256=record["sha256"], status="collected", raw={"source_id": raw["id"], "acquisition": record["acquisition"], "bytes": record["bytes"]})
        db.add(source)
        db.flush()
        ids[raw["id"]] = source.id
    return ids


def _new_version(db, job: Job, status: str, inputs: dict, summary: dict | None = None) -> ResearchVersion:
    security = db.scalar(select(Security).where(Security.id == job.security_id).with_for_update())
    number = (db.scalar(select(ResearchVersion.number).where(ResearchVersion.security_id == security.id).order_by(ResearchVersion.number.desc()).limit(1)) or 0) + 1
    digest = hashlib.sha256(json.dumps(inputs, ensure_ascii=False, sort_keys=True, default=json_default).encode()).hexdigest()
    version = ResearchVersion(security_id=security.id, job_id=job.id, base_version_id=job.base_version_id, number=number, kind=job.kind, as_of=job.as_of, status=status, inputs=json_ready(inputs), model_version="evidence-draft-v2" if status == "needs_data" else f"{summary['model']}:skill-v1.1+entry-v2", skill_hash=SkillService().skill_hash(), content_hash=digest, summary=json_ready(summary or {"qualified": False}), comparison_basis=(summary or {}).get("comparison_basis", ""))
    db.add(version)
    db.flush()
    return version


def _save_needs_data(db, job: Job, token: str, draft: dict, evidence: list[dict], reason: str) -> ResearchVersion | None:
    locked = _lock_active(db, job.id, token)
    if not locked:
        db.rollback()
        return None
    security = db.get(Security, locked.security_id)
    summary = {"company": security.name, "ticker": f"{security.code}.HK", "model": draft.get("model", "unsupported"), "conclusion": draft.get("analysis"), "gaps": draft.get("gaps", []), "qualified": False, "risk_blocked": True, "status": "needs_data", "as_of": locked.as_of.isoformat()}
    version = _new_version(db, locked, "needs_data", {"agent_draft": draft}, summary)
    staging = get_settings().var_dir / "versions" / f".tmp-{version.id}"
    staging.mkdir(parents=True, exist_ok=False)
    result_path = get_settings().var_dir / "jobs" / str(locked.id) / "output/agent-result.json"
    if not result_path.is_file():
        result_path.parent.mkdir(parents=True, exist_ok=True)
        result_path.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
    _artifact(db, version, locked, result_path, staging, "agent-result.json", "machine_result")
    manifest = get_settings().var_dir / "jobs" / str(locked.id) / "input/evidence/evidence-manifest.json"
    if manifest.is_file():
        _artifact(db, version, locked, manifest, staging, "evidence-manifest.json", "evidence_manifest")
    os.replace(staging, get_settings().var_dir / "versions" / str(version.id))
    source_ids = _persist_sources(db, security, draft, evidence)
    for raw in draft.get("facts", []):
        db.add(Fact(security_id=security.id, metric=raw["metric"], period_label=raw["period"], basis=raw["basis"], value=Decimal(raw["value"]), original_value=raw["value"], unit=raw["unit"], currency=security.currency, source_id=source_ids.get(raw["source_id"]), evidence_type="agent_draft", missing_reason="仅为 Agent 草稿，未进入模型，禁止发布"))
    locked.version_id = version.id
    locked.state = "needs_data"
    locked.error_code = "needs_data"
    locked.error_message = reason
    locked.retryable = True
    locked.finished_at = datetime.now(timezone.utc)
    locked.lease_until = None
    locked.run_token = None
    add_event(db, locked, "needs_data", reason, {"version_id": str(version.id), "evidence_count": len(evidence)})
    db.commit()
    return version


def _save_review(db, job: Job, token: str, draft: dict) -> Review | None:
    locked = _lock_active(db, job.id, token)
    if not locked or locked.kind != "review" or not locked.base_version_id:
        db.rollback()
        return None
    base = db.get(ResearchVersion, locked.base_version_id)
    if not base or base.status != "published":
        db.rollback()
        return None
    details = {"as_of": locked.as_of.isoformat(), "analysis": draft.get("analysis"),
               "sources": draft.get("sources", []), "facts": draft.get("facts", []),
               "assumptions": draft.get("assumptions", []), "gaps": draft.get("gaps", []),
               "base_content_hash": base.content_hash, "base_summary": base.summary}
    pending = Review(version_id=base.id, job_id=locked.id, action="independent_pending",
                     reason="独立复核已完成，等待人工确认或驳回", expected_revision=1,
                     details=json_ready(details))
    db.add(pending)
    locked.version_id = base.id
    locked.state = "pending_review"
    locked.finished_at = datetime.now(timezone.utc)
    locked.lease_until = None
    locked.run_token = None
    add_event(db, locked, "pending_review", "独立复核已追加为单独记录，等待人工结论", {"version_id": str(base.id)})
    db.commit()
    return pending


def _save_calculated(db, job: Job, token: str, built: dict, target_return: float, margin_required: float, draft: dict, evidence: list[dict], mappings: list[dict], quote_request: dict | None = None) -> ResearchVersion:
    # Version, files, validations, signals and pending_review are one locked commit.
    locked = _lock_active(db, job.id, token)
    if not locked:
        db.rollback()
        raise AgentError("cancelled", "任务已取消、被接管或运行令牌失效；拒绝最终写入")
    cfg = built["config"]
    summary = research_summary(cfg, built["values"], target_return, margin_required, evaluation_date=locked.as_of)
    summary["workbook_hash"] = sha256_file(Path(cfg["meta"]["output_path"]))
    summary["cashflows"] = built.get("cashflows") or {}
    summary["target_xirr_at_max_price"] = built.get("target_checks") or {}
    summary["report_strategy"] = built["report_strategy"]
    version = _new_version(db, locked, "pending_review", cfg, summary)
    version.as_of = datetime.strptime(cfg["meta"]["asof"], "%Y-%m-%d").date()
    staging = get_settings().var_dir / "versions" / f".tmp-{version.id}"
    staging.mkdir(parents=True, exist_ok=False)
    _artifact(db, version, locked, Path(built["input"]), staging, f"{cfg['meta']['name']}输入.json", "input_json")
    for path in sorted(Path(built["output"]).iterdir()):
        if path.is_file():
            kind = "spec_json" if path.name.endswith(".spec.json") else path.suffix.lstrip(".")
            _artifact(db, version, locked, path, staging, path.name, kind)
    checks = []
    for name, process in built["processes"].items():
        log_source = Path(process["log"])
        relative = f"logs/{log_source.name}"
        _artifact(db, version, locked, log_source, staging, relative, "validation_log")
        check = {"check_name": name, "status": "passed", "log_path": relative, "log_sha256": sha256_file(staging / relative)}
        checks.append(check)
    checks.append({"check_name": "entry_gate_semantics", "status": "passed", "log_path": None, "decision": summary["entry_gate"]})
    result = {"version_id": str(version.id), "job_id": str(locked.id), "summary": summary, "checks": checks, "mappings": mappings, "evidence": [{k: v for k, v in row.items() if k != "stored_path"} for row in evidence], "report_strategy": built["report_strategy"]}
    (staging / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, default=json_default), encoding="utf-8")
    _artifact(db, version, locked, staging / "result.json", staging, "result.json", "machine_result")
    (staging / "model-mappings.json").write_text(json.dumps(mappings, ensure_ascii=False, indent=2), encoding="utf-8")
    _artifact(db, version, locked, staging / "model-mappings.json", staging, "model-mappings.json", "mapping_json")
    manifest = [{"path": row.relative_path, "sha256": row.sha256, "size": row.size} for row in db.new if isinstance(row, Artifact) and row.version_id == version.id]
    (staging / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    final_output = get_settings().var_dir / "versions" / str(version.id)
    os.replace(staging, final_output)
    for check in checks:
        db.add(Validation(version_id=version.id, job_id=locked.id, check_name=check["check_name"], status=check["status"], details={k: v for k, v in check.items() if k not in {"check_name", "status", "log_path"}}, log_path=check.get("log_path")))
    security = db.get(Security, locked.security_id)
    for selected in built.get("selected_facts") or []:
        db.add(ResearchFact(version_id=version.id, fact_id=selected["fact_id"], security_id=security.id,
            field_path=selected["field_path"], role="input", conversion=selected["conversion"],
            converted_value=selected["converted_value"], converted_unit=selected["converted_unit"],
            converted_currency=selected["converted_currency"]))
    source_ids = _persist_sources(db, security, draft, evidence)
    version.source_ids = [str(value) for value in source_ids.values()]
    fact_mappings = [item for item in mappings if item.get("kind") == "fact"]
    for index, raw in enumerate(draft.get("facts", [])):
        source = db.get(Source, source_ids[raw["source_id"]])
        definition = definition_for(db, raw["metric"], 1)
        period_start, period_end = period_bounds(raw["period"])
        currency = raw.get("currency", cfg["meta"].get("currency", "CNY"))
        normalized = None
        normalized_unit = None
        conversion = {}
        try:
            if not definition:
                raise ValueError("metric_definition_missing")
            normalized, conversion = normalize_value(definition, Decimal(str(raw["value"])), raw["unit"], currency, currency, None)
            normalized_unit = definition.canonical_unit
        except ValueError as exc:
            conversion = {"normalization_pending": str(exc)}
        disclosed_at = datetime(source.published_at.year, source.published_at.month, source.published_at.day, tzinfo=HK) if source and source.published_at else None
        verified = bool(definition and normalized is not None and period_start and period_end and source and source.locator
                        and (source.raw_excerpt or source.raw) and disclosed_at)
        fact = Fact(security_id=security.id, metric=definition.metric_code if definition else raw["metric"],
            period_start=period_start, period_end=period_end, period_label=raw["period"], basis=raw["basis"],
            value=Decimal(str(raw["value"])), original_value=str(raw["value"]), unit=raw["unit"], currency=currency,
            source_id=source.id, disclosed_at=disclosed_at, known_at=locked.started_at or datetime.now(timezone.utc),
            normalized_value=normalized, normalized_unit=normalized_unit,
            verification_status="verified" if verified else "pending", conversion_basis=conversion, evidence_type="agent_mapped")
        db.add(fact)
        db.flush()
        if index < len(fact_mappings):
            mapped = fact_mappings[index]
            db.add(ResearchFact(version_id=version.id, fact_id=fact.id, security_id=security.id,
                field_path=mapped["path"], role="input", conversion={key: mapped.get(key) for key in ("original_value", "original_unit", "original_currency", "fx_rate", "source_id")},
                converted_value=Decimal(str(mapped["value"])), converted_unit=mapped.get("model_unit"), converted_currency=mapped.get("model_currency")))
    values = built["values"]
    forecast_years = [str(item) for item in ((cfg.get("deep") or {}).get("years") or ["2026E", "2027E", "2028E"])]
    for metric in ("rev", "np", "gaap", "opnp", "ocf", "fcf", "dps"):
        for source_key in [*forecast_years, "bear27", "bear", "bull27", "bull"]:
            key = f"{metric}_{source_key}"
            if key not in values:
                continue
            period, scenario_hint, period_status = forecast_period(source_key, forecast_years)
            scenario = scenario_hint or "base"
            db.add(Forecast(version_id=version.id, scenario=scenario, period=period, source_key=source_key,
                period_status=period_status, metric=metric, value=json_default(values[key]),
                unit="HKD/share" if metric == "dps" else "CNY 100m", currency="HKD" if metric == "dps" else "CNY", basis="disclosed"))
    for method, key in (("primary", "anchor"), ("check", "check"), ("low", "low"), ("high", "high"), ("stress", "stress"), ("external", "ext")):
        db.add(Valuation(version_id=version.id, method=method, value=json_default(values.get(key)), basis=(cfg.get("deep") or {}).get("valuation", {}).get("independence_note", "")))
    for scenario in ("base", "bear", "bull"):
        flows = (built.get("cashflows") or {}).get(scenario) or []
        holding = Holding(version_id=version.id, scenario=scenario, irr=json_default(values.get(f"h_irr_{scenario}")),
            cumulative_return=json_default(values.get(f"h_ret_{scenario}")), max_price=json_default(values.get(f"h_pmax_{scenario}")),
            exit_value=json_default(values.get(f"h_exit_{scenario}")), cashflows=json_ready(flows),
            basis={"source": "Recalc", "target_irr": target_return, "margin_required": margin_required})
        db.add(holding)
        db.flush()
        flow_hash = hash_json({"version_content": version.content_hash, "scenario": scenario, "cashflows": flows})
        for sequence, flow in enumerate(flows):
            db.add(HoldingCashflow(holding_id=holding.id, scenario=scenario, sequence=sequence,
                flow_date=datetime.strptime(flow["date"], "%Y-%m-%d").date(), kind=flow.get("kind") or ("buy" if sequence == 0 else "cashflow"),
                amount=Decimal(str(flow["amount"])), currency=flow.get("currency") or "HKD",
                ex_date=datetime.strptime(flow["ex_date"], "%Y-%m-%d").date() if flow.get("ex_date") else None,
                payment_date=datetime.strptime(flow["payment_date"], "%Y-%m-%d").date() if flow.get("payment_date") else None,
                fee_rate=Decimal(str(flow["fee_rate"])) if flow.get("fee_rate") is not None else None,
                tax_rate=Decimal(str(flow["tax_rate"])) if flow.get("tax_rate") is not None else None,
                details={"workbook_date": flow["date"]}, rule_version="yanxu-skills-v1.1+cashflow-v1", input_hash=flow_hash))
    quote_id = None
    if quote_request:
        raw_quote = quote_request["quote"]
        quote_time = datetime.fromisoformat(raw_quote["quoted_at"].replace("Z", "+00:00"))
        quote_source = Source(security_id=security.id, url=raw_quote["source_url"], title=raw_quote["source_title"], locator="价格刷新用户提交的公开行情", published_at=quote_time.date(), status="user_supplied", sha256=hashlib.sha256(json.dumps(raw_quote, sort_keys=True).encode()).hexdigest())
        db.add(quote_source)
        db.flush()
        quote = Quote(security_id=security.id, quoted_at=quote_time, price=Decimal(str(raw_quote["price"])), source_id=quote_source.id, fx_rate=Decimal(str(raw_quote["fx_rate"])) if raw_quote.get("fx_rate") else Decimal(str(cfg["inputs"]["fx"]["value"])), fx_direction="HKD_TO_CNY")
        db.add(quote)
        db.flush()
        quote_id = quote.id
    for row in signal_rows(summary):
        db.add(Signal(version_id=version.id, quote_id=quote_id, rule=row["rule"], threshold=row["threshold"], observed=json.dumps(row["observed"], ensure_ascii=False, default=json_default), result="pass" if row["passed"] else "blocked", reason=row["reason"], reviewed_at=datetime.now(timezone.utc)))
    locked.version_id = version.id
    locked.state = "pending_review"
    locked.error_code = None
    locked.error_message = None
    locked.finished_at = datetime.now(timezone.utc)
    locked.lease_until = None
    locked.run_token = None
    add_event(db, locked, "pending_review", "真实计算与完整验收完成，等待人工复核", {"version_id": str(version.id), "qualified": summary["qualified"], "target_return": target_return, "margin_required": margin_required})
    try:
        db.commit()
    except Exception as exc:
        try:
            db.rollback()
        except Exception:
            pass
        orphan_root = get_settings().var_dir / "orphans"
        orphan_root.mkdir(parents=True, exist_ok=True)
        orphan = orphan_root / f"{version.id}-{uuid.uuid4().hex[:8]}"
        shutil.move(str(final_output), str(orphan))
        (orphan / "failure.json").write_text(json.dumps({"version_id": str(version.id), "job_id": str(job.id), "reason": "database_commit_failed", "error_type": type(exc).__name__}, ensure_ascii=False, indent=2), encoding="utf-8")
        raise
    return version


def _save_snapshot(db: Session, job: Job, token: str, base: ResearchVersion, built: dict) -> ValuationSnapshot:
    locked = _lock_active(db, job.id, token)
    if not locked or locked.kind != "market_snapshot":
        db.rollback()
        raise AgentError("cancelled", "任务已取消、被接管或运行令牌失效；拒绝提交快照")
    security = db.scalar(select(Security).where(Security.id == locked.security_id).with_for_update())
    locked_base = db.scalar(select(ResearchVersion).where(ResearchVersion.id == base.id).with_for_update())
    latest = db.scalar(select(ResearchVersion).where(ResearchVersion.security_id == security.id,
        ResearchVersion.status == "published").order_by(ResearchVersion.number.desc()).limit(1))
    if not locked_base or not latest or latest.id != locked_base.id or locked_base.status != "published":
        raise AgentError("snapshot_base_changed", "计算期间出现新发布版本，旧基线快照禁止提交")
    quote = db.get(Quote, locked.request.get("quote_id"))
    if not quote or quote.security_id != security.id or quote.quoted_at.astimezone(HK).date() != locked.as_of:
        raise AgentError("snapshot_quote_invalid", "快照报价不存在、证券不一致或报价日不等于评估日")
    target_return = float(resolve_thresholds(locked_base)["target_return"])
    margin_required = float(resolve_thresholds(locked_base)["margin_required"])
    summary = make_summary(built["config"], built, target_return, margin_required, locked.as_of)
    summary["threshold_sources"] = resolve_thresholds(locked_base)["sources"]
    input_hash = hash_json({"version_id": str(locked_base.id), "version_content": locked_base.content_hash,
        "quote_hash": quote.request_hash, "target_return": format(Decimal(str(target_return)).normalize(), "f"),
        "margin_required": format(Decimal(str(margin_required)).normalize(), "f"), "as_of": locked.as_of.isoformat(),
        "formula_version": SNAPSHOT_FORMULA_VERSION})
    row = ValuationSnapshot(version_id=locked_base.id, security_id=security.id, quote_id=quote.id,
        job_id=locked.id, as_of=locked.as_of, input_hash=input_hash, formula_version=SNAPSHOT_FORMULA_VERSION,
        skill_hash=SkillService().skill_hash(), summary=summary, state="pending_review")
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        # Two equivalent submissions may race on the snapshot uniqueness key. The
        # second one re-reads the winner instead of failing and tainting the quote.
        db.rollback()
        existing = db.scalar(select(ValuationSnapshot).where(
            ValuationSnapshot.input_hash == input_hash,
            ValuationSnapshot.formula_version == SNAPSHOT_FORMULA_VERSION,
            ValuationSnapshot.state.in_(("pending_review", "effective"))))
        if not existing:
            raise
        replay = db.get(Job, job.id)
        if replay:
            replay.state = "published" if existing.state == "effective" else "pending_review"
            replay.version_id = existing.version_id
            replay.request = {**(replay.request or {}), "reused_snapshot_id": str(existing.id)}
            replay.error_code = None
            replay.error_message = None
            replay.finished_at = datetime.now(timezone.utc)
            replay.lease_until = None
            replay.run_token = None
            add_event(db, replay, "duplicate_reused", "同一输入快照已存在，复用既有快照，不重复写入",
                      {"snapshot_id": str(existing.id)})
            db.commit()
        return existing
    locked.state = "pending_review"
    locked.error_code = None
    locked.error_message = None
    locked.finished_at = datetime.now(timezone.utc)
    locked.lease_until = None
    locked.run_token = None
    add_event(db, locked, "pending_review", "行情快照已完成真实重算，等待人工确认",
              {"snapshot_id": str(row.id), "version_id": str(locked_base.id), "qualified": summary.get("qualified")})
    db.commit()
    return row


def _agent_request(job: Job, security: Security, base: ResearchVersion | None) -> dict:
    baseline = json.loads(json.dumps(base.inputs, default=json_default)) if base and job.kind != "review" else None
    model = resolve_model_type(baseline, job.model) if baseline else job.model
    return {"kind": job.kind, "ticker": f"{security.code}.HK", "security_name": security.name,
            "as_of": job.as_of.isoformat(), "model": model, "focus": job.focus,
            "target_return": float(job.target_return), "margin_required": float(job.margin_required),
            "baseline": baseline, "base_version_id": str(base.id) if base else None,
            "known_sources": (base.inputs.get("sources") or {}).get("links", []) if base else [], "evidence": []}


def process_job(job_id: uuid.UUID, token: str):
    stop_heartbeat = threading.Event()
    heartbeat = threading.Thread(target=_heartbeat_loop, args=(job_id, token, stop_heartbeat), daemon=True)
    heartbeat.start()
    draft = None
    evidence = []
    settings = get_settings()
    try:
        with SessionLocal() as db:
            job = db.get(Job, job_id)
            if not job or job.run_token != token or job.state == "cancelled":
                return
            _assert_active(db, job, token)
            security = db.get(Security, job.security_id)
            base = db.get(ResearchVersion, job.base_version_id) if job.base_version_id else None
            if job.kind != "initial" and not base:
                raise AgentError("invalid_base_version", "基线版本不存在")
            job_dir = settings.var_dir / "jobs" / str(job.id)
            work = job_dir / "work" / token
            work.mkdir(parents=True, exist_ok=True)
            skills = SkillService()
            mappings = []
            selected_facts = []
            quote_request = None
            if job.kind == "market_snapshot":
                _transition_job(db, job, token, "modeling", "基于已发布输入副本重算行情快照；不调用 AI、不生成正式报告")
                quote = db.get(Quote, job.request.get("quote_id"))
                if not quote:
                    raise SkillError("snapshot_quote_invalid", "快照报价记录不存在")
                cfg = json.loads(json.dumps(base.inputs, default=json_default))
                cfg.setdefault("inputs", {}).setdefault("price", {})["value"] = float(quote.price)
                cfg["inputs"]["price"]["provenance"] = {"period": quote.quoted_at.date().isoformat(),
                    "source": quote.source_id and db.get(Source, quote.source_id).title or "用户提交报价",
                    "verify_status": "用户提交有来源报价"}
                if quote.fx_rate is not None:
                    cfg.setdefault("inputs", {}).setdefault("fx", {})["value"] = float(quote.fx_rate)
                if not (cfg.get("inputs", {}).get("fx") or {}).get("value"):
                    raise SkillError("snapshot_fx_missing", "冻结输入与本次报价均缺少汇率")
                cfg.setdefault("meta", {})["asof"] = base.as_of.isoformat()
                thresholds = resolve_thresholds(base)
                if thresholds["unknown"]:
                    raise AgentError("threshold_unknown", "已发布版本缺少经核验的目标收益率或安全边际，快照按未知处理并阻断资格；如需改参请发起新的试算研究")
                holding = cfg.setdefault("deep", {}).setdefault("holding", {})
                holding["target_irr"] = float(thresholds["target_return"])
                holding["buy_date"] = job.as_of.isoformat()
                company = skills.prepare_input(cfg, work)
                db.rollback()  # expensive workbook recalculation runs with no database transaction/row lock
                built = skills.calculate(company, work)
                _save_snapshot(db, job, token, base, built)
                return
            if job.kind == "price_refresh":
                raw_quote = job.request["quote"]
                quote_time = datetime.fromisoformat(raw_quote["quoted_at"].replace("Z", "+00:00"))
                if quote_time.date() > job.as_of:
                    raise SkillError("invalid_quote", "报价日期晚于任务截止日")
                _transition_job(db, job, token, "modeling", "确定性价格刷新：保留原研究日，使用本次评估日检查证据有效性")
                cfg = json.loads(json.dumps(base.inputs, default=json_default))
                cfg["inputs"]["price"] = dict(cfg["inputs"].get("price") or {})
                cfg["inputs"]["price"].update({"value": float(Decimal(str(raw_quote["price"]))), "note": f"价格刷新：{raw_quote['source_title']}，{quote_time.isoformat()}；原研究日 {base.as_of}", "provenance": {"period": quote_time.date().isoformat(), "source": raw_quote["source_title"], "verify_status": "用户提交有来源报价"}})
                cfg["meta"]["asof"] = base.as_of.isoformat()
                if raw_quote.get("fx_rate"):
                    cfg.setdefault("inputs", {}).setdefault("fx", {})["value"] = float(Decimal(str(raw_quote["fx_rate"])))
                    cfg["inputs"]["fx"]["provenance"] = {"period": quote_time.date().isoformat(), "source": raw_quote["source_title"], "verify_status": "用户提交有来源汇率"}
                refresh_thresholds = resolve_thresholds(base)
                if refresh_thresholds["unknown"]:
                    raise AgentError("threshold_unknown", "基线版本缺少经核验的目标收益率或安全边际，价格刷新按未知处理并阻断资格；如需改参请发起新的试算研究")
                cfg.setdefault("deep", {}).setdefault("holding", {})["target_irr"] = float(refresh_thresholds["target_return"])
                resolved_model = resolve_model_type(cfg, job.model)
                if resolved_model == "unsupported":
                    raise SkillError("model_unsupported", "价格刷新基线模型不受支持")
                cfg["deep"]["model_type"] = {"income": "dividend"}.get(resolved_model, resolved_model)
                quote_request = job.request
                draft = {"ticker": f"{security.code}.HK", "as_of": job.as_of.isoformat(), "model": resolved_model, "analysis": "确定性价格刷新", "sources": [], "facts": [], "assumptions": [], "gaps": []}
            else:
                _transition_job(db, job, token, "collecting", "开始公开来源采集与证据草稿生成")
                request = _agent_request(job, security, base)
                agent_result = DoubaoAgent().run_research(job_dir, request, f"{job.id}-{token}", job_dir / "CANCELLED")
                draft = agent_result["draft"]
                _assert_active(db, job, token)
                evidence = collect_evidence(draft, request, job_dir / "input/evidence")
                if job.kind == "review":
                    _save_review(db, job, token, draft)
                    return
                cfg, mappings = apply_draft(draft, request)
                try:
                    selected_facts = compile_selected_facts(db, security.id, job.request.get("fact_bindings") or [], cfg, job.as_of)
                except ValueError as exc:
                    raise SkillError("fact_binding_invalid", str(exc)) from exc
                mappings.extend({"kind": "verified_fact", "path": row["field_path"], "fact_id": row["fact_id"],
                    "value": float(row["converted_value"]), "model_unit": row["converted_unit"]} for row in selected_facts)
                _transition_job(db, job, token, "modeling", f"证据已映射到 {len(mappings)} 个模型字段，开始重算", {"mappings": mappings})
            company = skills.prepare_input(cfg, work)
            _copy_baseline_artifacts(base, work, company)
            _assert_active(db, job, token)
            _transition_job(db, job, token, "validating", "执行工作簿、报告字段、持有期及模型专项验收")
            built = skills.build(company, work)
            built["selected_facts"] = selected_facts
            _assert_active(db, job, token)
            _save_calculated(db, job, token, built, float(job.target_return), float(job.margin_required), draft, evidence, mappings, quote_request)
    except AgentError as exc:
        if exc.code == "needs_data" and draft is not None:
            with SessionLocal() as db:
                job = db.get(Job, job_id)
                if job:
                    _save_needs_data(db, job, token, draft, evidence, str(exc))
            return
        with SessionLocal() as db:
            job = db.get(Job, job_id)
            if job:
                # A failed attempt says nothing about the quote itself: the same quote
                # may already back a valid snapshot, so its source status stays intact.
                mark_finished(db, job, "failed", exc.code, str(exc), exc.retryable, run_token=token)
        log = settings.var_dir / "jobs" / str(job_id) / "logs/agent-error.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(redact(exc.log), encoding="utf-8")
    except Exception as exc:
        with SessionLocal() as db:
            job = db.get(Job, job_id)
            if job:
                # A failed attempt says nothing about the quote itself: the same quote
                # may already back a valid snapshot, so its source status stays intact.
                mark_finished(db, job, "failed", exc.code if isinstance(exc, SkillError) else "worker_error", str(exc)[:2000], isinstance(exc, SkillError) and exc.code in {"source_fetch_failed"}, run_token=token)
        log = settings.var_dir / "jobs" / str(job_id) / "logs/worker-error.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text(redact(traceback.format_exc()), encoding="utf-8")
    finally:
        stop_heartbeat.set()
        heartbeat.join(timeout=2)


def run_once() -> bool:
    claimed = claim_next()
    if not claimed:
        return False
    process_job(*claimed)
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    args = parser.parse_args()
    while True:
        worked = run_once()
        if args.once:
            break
        if not worked:
            time.sleep(args.poll_seconds)


if __name__ == "__main__":
    main()
