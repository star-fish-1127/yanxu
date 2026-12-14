import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Job, JobEvent, Quote, ResearchVersion, Security, Source
from ..schemas import JobCreate
from .jsonutil import canonical, hash_json
from .thresholds import resolve_thresholds
from .time_rules import HK, validate_submission

RUNNING_STATES = {"queued", "resolving", "collecting", "modeling", "validating"}
ACTIVE_STATES = RUNNING_STATES | {"pending_review"}


def add_event(db: Session, job: Job, state: str, message: str, data: dict | None = None) -> JobEvent:
    seq = (db.scalar(select(func.max(JobEvent.seq)).where(JobEvent.job_id == job.id)) or 0) + 1
    event = JobEvent(job_id=job.id, seq=seq, state=state, message=message, data=data or {})
    db.add(event)
    db.flush()
    return event


def job_dict(job: Job, security: Security | None = None) -> dict:
    return {
        "id": str(job.id), "security_id": str(job.security_id), "security_name": security.name if security else None,
        "kind": job.kind, "state": job.state, "as_of": job.as_of.isoformat(), "engine": job.engine,
        "focus": job.focus, "target_return": str(job.target_return), "margin_required": str(job.margin_required),
        "base_version_id": str(job.base_version_id) if job.base_version_id else None,
        "parent_job_id": str(job.parent_job_id) if job.parent_job_id else None,
        "version_id": str(job.version_id) if job.version_id else None,
        "error_code": job.error_code, "error_message": job.error_message, "retryable": job.retryable,
        "created_at": job.created_at.isoformat(), "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


def normalized_quote(payload: JobCreate) -> dict:
    raw = payload.quote
    if raw is None:
        raise ValueError("quote_required")
    quoted_at = raw.quoted_at.astimezone(timezone.utc)
    # Decimal.normalize removes presentation-only trailing zeroes; UTC removes
    # presentation-only timezone offsets. Neither changes the economic quote.
    price = format(raw.price.normalize(), "f")
    fx_rate = format(raw.fx_rate.normalize(), "f") if raw.fx_rate is not None else None
    return {
        "security_id": str(payload.security_id), "price": price,
        "quoted_at": quoted_at.isoformat(timespec="microseconds"), "source_url": raw.source_url.strip(),
        "source_title": raw.source_title.strip(), "currency": "HKD",
        "fx_rate": fx_rate, "fx_direction": "HKD_TO_CNY",
    }


def canonical_request(payload: JobCreate, effective_thresholds: dict | None = None) -> dict:
    """Request fingerprint and quote fingerprint must describe the same business input."""
    request = json.loads(canonical(payload.model_dump(mode="json")))
    if effective_thresholds:
        for key in ("target_return", "margin_required"):
            request[key] = format(Decimal(str(effective_thresholds[key])).normalize(), "f")
    if payload.quote is not None:
        request["quote"] = normalized_quote(payload)
    return request


def _snapshot_quote(db: Session, security: Security, payload: JobCreate) -> Quote:
    raw = payload.quote
    if raw is None:
        raise ValueError("quote_required")
    validate_submission(as_of=payload.as_of, quoted_at=raw.quoted_at)
    normalized = normalized_quote(payload)
    digest = hash_json(normalized)
    existing = db.scalar(select(Quote).where(Quote.request_hash == digest))
    if existing:
        return existing
    quoted_at = raw.quoted_at
    source = Source(security_id=security.id, url=normalized["source_url"], title=normalized["source_title"],
                    locator="用户提交的有来源行情快照", published_at=quoted_at.astimezone(HK).date(), status="user_supplied",
                    sha256=digest, raw={"normalized_quote": normalized}, raw_excerpt=f"{security.name} {normalized['price']} HKD @ {normalized['quoted_at']}")
    db.add(source)
    db.flush()
    quote = Quote(security_id=security.id, quoted_at=quoted_at, price=raw.price, currency="HKD",
                  source_id=source.id, fx_rate=raw.fx_rate, fx_direction="HKD_TO_CNY",
                  request_hash=digest, source_status="linked")
    db.add(quote)
    db.flush()
    return quote


def create_job(db: Session, payload: JobCreate, idempotency_key: str, parent: Job | None = None, *, deduplicate_completed: bool = True) -> tuple[Job, bool]:
    effective_thresholds = None
    if payload.kind == "market_snapshot" and payload.base_version_id:
        base = db.get(ResearchVersion, payload.base_version_id)
        if base:
            resolved = resolve_thresholds(base)
            if not resolved["unknown"]:
                effective_thresholds = {key: resolved[key] for key in ("target_return", "margin_required")}
                for key in ("target_return", "margin_required"):
                    requested = getattr(payload, key)
                    if requested is not None and Decimal(str(requested)) != Decimal(str(effective_thresholds[key])):
                        raise ValueError("snapshot_threshold_immutable")
    request = canonical_request(payload, effective_thresholds)
    request_hash = hash_json(request)
    existing = db.scalar(select(Job).where(Job.idempotency_key == idempotency_key))
    if existing:
        if existing.request_hash != request_hash:
            raise ValueError("idempotency_conflict")
        return existing, True
    security = db.get(Security, payload.security_id)
    if not security or not security.is_active:
        raise LookupError("security_not_found")
    if not security.verified_at:
        raise PermissionError("security_unverified")
    if payload.fact_bindings and payload.kind not in {"initial", "financial_update"}:
        raise ValueError("fact_bindings_research_only")
    if payload.kind != "initial" and not payload.base_version_id:
        raise ValueError("base_version_required")
    if payload.kind == "initial" and payload.base_version_id:
        raise ValueError("initial_base_forbidden")
    if payload.base_version_id:
        base = db.get(ResearchVersion, payload.base_version_id)
        if not base or base.security_id != security.id or base.status != "published":
            raise ValueError("invalid_base_version")
    if payload.kind in {"price_refresh", "market_snapshot"} and not payload.quote:
        raise ValueError("quote_required")
    if payload.kind == "market_snapshot":
        if not security.snapshot_write_enabled:
            raise ValueError("snapshot_write_disabled")
        if deduplicate_completed:
            existing_content = db.scalar(select(Job).where(Job.security_id == security.id, Job.kind == "market_snapshot", Job.request_hash == request_hash).order_by(Job.created_at))
            if existing_content:
                return existing_content, True
        latest = db.scalar(select(ResearchVersion).where(ResearchVersion.security_id == security.id, ResearchVersion.status == "published").order_by(ResearchVersion.number.desc()).limit(1))
        if not latest or latest.id != payload.base_version_id:
            raise ValueError("snapshot_base_not_latest")
    active = db.scalar(select(Job).where(Job.security_id == security.id, Job.kind == payload.kind, Job.state.in_(ACTIVE_STATES)))
    if active:
        if active.request_hash == request_hash:
            return active, True
        if active.idempotency_key == idempotency_key:
            raise ValueError("idempotency_conflict")
        raise ValueError("similar_job_active")
    try:
        quote_record = _snapshot_quote(db, security, payload) if payload.kind == "market_snapshot" else None
    except IntegrityError:
        # A concurrent request may commit the same normalized quote before its job
        # becomes visible. Re-read both after rollback instead of leaking a 500.
        db.rollback()
        same_content = db.scalar(select(Job).where(Job.security_id == security.id, Job.kind == payload.kind, Job.request_hash == request_hash))
        if same_content:
            return same_content, True
        quote_record = db.scalar(select(Quote).where(Quote.request_hash == hash_json(normalized_quote(payload))))
        if not quote_record:
            raise
    if quote_record:
        request["quote_id"] = str(quote_record.id)
    job = Job(security_id=security.id, kind=payload.kind, as_of=payload.as_of, engine=None if payload.kind in {"price_refresh", "market_snapshot"} else payload.engine, model=payload.model, focus=payload.focus,
        target_return=Decimal(str(effective_thresholds["target_return"])) if effective_thresholds else payload.target_return,
        margin_required=Decimal(str(effective_thresholds["margin_required"])) if effective_thresholds else payload.margin_required,
        base_version_id=payload.base_version_id, request=request, request_hash=request_hash, idempotency_key=idempotency_key, parent_job_id=parent.id if parent else None)
    db.add(job)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(Job).where(Job.idempotency_key == idempotency_key))
        if existing:
            if existing.request_hash != request_hash:
                raise ValueError("idempotency_conflict")
            return existing, True
        same_content = db.scalar(select(Job).where(Job.security_id == security.id, Job.kind == payload.kind, Job.request_hash == request_hash))
        if same_content:
            return same_content, True
        if db.scalar(select(Job).where(Job.security_id == security.id, Job.kind == payload.kind, Job.state.in_(ACTIVE_STATES))):
            raise ValueError("similar_job_active")
        raise
    add_event(db, job, "queued", "任务已排队；等待独立 worker 领取", {"parent_job_id": str(job.parent_job_id) if job.parent_job_id else None})
    job_dir = get_settings().var_dir / "jobs" / str(job.id)
    for child in ("input", "work", "output", "logs"):
        (job_dir / child).mkdir(parents=True, exist_ok=True)
    db.commit()
    return job, False


def retry_job(db: Session, old: Job) -> Job:
    if old.state not in {"failed", "cancelled", "needs_data", "rejected"}:
        raise ValueError("job_not_retryable")
    request = dict(old.request)
    payload = JobCreate(**request)
    key = f"retry-{old.id}-{uuid.uuid4()}"
    job, _ = create_job(db, payload, key, parent=old, deduplicate_completed=False)
    return job


def heartbeat_job(db: Session, job_id: uuid.UUID, run_token: str, lease_seconds: int = 900) -> bool:
    job = db.scalar(select(Job).where(Job.id == job_id, Job.run_token == run_token, Job.state.in_(RUNNING_STATES)).with_for_update().execution_options(populate_existing=True))
    if not job:
        db.rollback()
        return False
    job.heartbeat = datetime.now(timezone.utc)
    job.lease_until = job.heartbeat + timedelta(seconds=lease_seconds)
    db.commit()
    return True


def mark_finished(db: Session, job: Job, state: str, code: str | None, message: str, retryable: bool = False, run_token: str | None = None) -> bool:
    # Terminal transitions and token validation share one row lock.  A cancelled or
    # superseded attempt can therefore never overwrite the newer attempt's state.
    conditions = [Job.id == job.id, Job.state.in_(RUNNING_STATES)]
    if run_token is not None:
        conditions.append(Job.run_token == run_token)
    locked = db.scalar(select(Job).where(*conditions).with_for_update().execution_options(populate_existing=True))
    if not locked:
        db.rollback()
        return False
    locked.state = state
    locked.error_code = code
    locked.error_message = message
    locked.retryable = retryable
    locked.finished_at = datetime.now(timezone.utc)
    locked.lease_until = None
    locked.run_token = None
    add_event(db, locked, state, message, {"error_code": code, "retryable": retryable})
    db.commit()
    return True
