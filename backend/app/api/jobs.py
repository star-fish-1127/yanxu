import uuid

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy import select, update
from datetime import datetime, timezone
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import Job, JobEvent, ResearchVersion, Review, Security, ValuationSnapshot
from ..schemas import JobCreate, ReviewCreate
from ..services.job_service import add_event, create_job, job_dict, retry_job
from .helpers import error

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.post("", status_code=202)
def submit(payload: JobCreate, idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=160), db: Session = Depends(get_db)):
    try:
        job, duplicate = create_job(db, payload, idempotency_key)
    except ValueError as exc:
        code = str(exc)
        status = 409 if code in {"idempotency_conflict", "similar_job_active"} else 422
        error(status, code, {"idempotency_conflict": "同一幂等键对应不同请求", "similar_job_active": "同标的同类任务正在执行", "base_version_required": "更新、刷新与复核必须选择基线", "invalid_base_version": "基线版本无效", "quote_required": "行情评估必须提供有来源的真实报价", "snapshot_write_disabled": "该标的未开启快照写入", "snapshot_base_not_latest": "基线已不是最新发布版本", "invalid_quote": "报价缺少时区或报价日期晚于评估日", "snapshot_threshold_immutable": "行情快照只使用已发布版本的门槛；页面展示的基线值为实际生效值，改参请进入模型工作台试算"}.get(code, "任务参数无效"))
    except PermissionError:
        error(422, "security_unverified", "未核验证券不能进入正式研究")
    except LookupError:
        error(404, "security_not_found", "证券不存在")
    return {"job_id": str(job.id), "state": job.state, "deduplicated": duplicate}


@router.get("")
def list_jobs(state: str | None = None, limit: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db)):
    query = select(Job).order_by(Job.created_at.desc()).limit(limit)
    if state:
        query = query.where(Job.state == state)
    rows = db.scalars(query).all()
    return {"jobs": [job_dict(job, db.get(Security, job.security_id)) for job in rows]}


@router.get("/{job_id}")
def detail(job_id: uuid.UUID, db: Session = Depends(get_db)):
    job = db.get(Job, job_id)
    if not job:
        error(404, "job_not_found", "任务不存在")
    result = job_dict(job, db.get(Security, job.security_id))
    if job.kind == "market_snapshot":
        snapshot = db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.job_id == job.id))
        if not snapshot and (job.request or {}).get("reused_snapshot_id"):
            snapshot = db.get(ValuationSnapshot, job.request["reused_snapshot_id"])
        result["snapshot_id"] = str(snapshot.id) if snapshot else None
    return result


@router.get("/{job_id}/events")
def events(job_id: uuid.UUID, after: int = Query(default=0, ge=0), db: Session = Depends(get_db)):
    if not db.get(Job, job_id):
        error(404, "job_not_found", "任务不存在")
    rows = db.scalars(select(JobEvent).where(JobEvent.job_id == job_id, JobEvent.seq > after).order_by(JobEvent.seq)).all()
    return {"events": [{"seq": row.seq, "state": row.state, "message": row.message, "data": row.data, "created_at": row.created_at.isoformat()} for row in rows], "last_seq": rows[-1].seq if rows else after}


@router.post("/{job_id}/review")
def review_independent(job_id: uuid.UUID, payload: ReviewCreate, db: Session = Depends(get_db)):
    job = db.scalar(select(Job).where(Job.id == job_id, Job.kind == "review", Job.state == "pending_review").with_for_update().execution_options(populate_existing=True))
    if not job:
        error(409, "review_not_pending", "独立复核不在待确认状态")
    pending = db.scalar(select(Review).where(Review.job_id == job_id, Review.action == "independent_pending").with_for_update())
    if not pending or pending.expected_revision != payload.expected_revision:
        error(409, "revision_conflict", "独立复核记录已被处理或版本号不一致")
    base = db.get(ResearchVersion, job.base_version_id)
    if not base or base.status != "published" or pending.details.get("base_content_hash") != base.content_hash:
        error(409, "review_base_changed", "独立复核基线已变化，禁止确认")
    action = "independent_approved" if payload.action == "approve" else "independent_rejected"
    result = db.execute(update(Review).where(Review.id == pending.id, Review.action == "independent_pending", Review.expected_revision == payload.expected_revision).values(action=action, reason=payload.reason, expected_revision=pending.expected_revision + 1))
    if result.rowcount != 1:
        db.rollback()
        error(409, "revision_conflict", "独立复核记录已被其他操作更新")
    job.state = "published" if payload.action == "approve" else "rejected"
    job.finished_at = datetime.now(timezone.utc)
    job.run_token = None
    add_event(db, job, job.state, payload.reason, {"review_id": str(pending.id), "base_version_id": str(base.id)})
    db.commit()
    return {"job_id": str(job_id), "review_id": str(pending.id), "status": job.state, "action": action}


@router.post("/{job_id}/cancel")
def cancel(job_id: uuid.UUID, db: Session = Depends(get_db)):
    job = db.scalar(select(Job).where(Job.id == job_id).with_for_update())
    if not job:
        error(404, "job_not_found", "任务不存在")
    if job.state == "pending_review" and job.kind == "market_snapshot":
        snapshot = db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.job_id == job.id).with_for_update())
        if snapshot and snapshot.state == "pending_review":
            snapshot.state = "cancelled"
            snapshot.invalid_reason = "用户取消，未成为当前估值"
            snapshot.revision += 1
        job.state = "cancelled"
        job.error_code = "cancelled"
        job.error_message = "行情快照已取消，原发布版本保持不变"
        job.finished_at = datetime.now(timezone.utc)
        job.run_token = None
        add_event(db, job, "cancelled", job.error_message, {"snapshot_id": str(snapshot.id) if snapshot else None})
        db.commit()
        return {"job_id": str(job.id), "state": job.state, "idempotent": False}
    if job.state == "pending_review" and job.kind == "review":
        pending = db.scalar(select(Review).where(Review.job_id == job.id, Review.action == "independent_pending").with_for_update())
        if pending:
            pending.action = "independent_cancelled"
            pending.reason = "用户取消独立复核，未修改原发布版本"
        job.state = "cancelled"
        job.error_code = "cancelled"
        job.error_message = "独立复核已取消，原发布版本保持不变"
        job.finished_at = datetime.now(timezone.utc)
        add_event(db, job, "cancelled", job.error_message)
        db.commit()
        return {"job_id": str(job.id), "state": job.state, "idempotent": False}
    if job.state in {"published", "cancelled", "failed", "rejected", "needs_data", "pending_review"}:
        db.rollback()
        return {"job_id": str(job.id), "state": job.state, "idempotent": True}
    (get_settings().var_dir / "jobs" / str(job.id) / "CANCELLED").write_text("cancel requested\n", encoding="utf-8")
    job.state = "cancelled"
    job.error_code = "cancelled"
    job.error_message = "用户取消；worker 将在提交前再次核验，禁止迟到发布"
    job.run_token = None
    job.lease_until = None
    job.finished_at = datetime.now(timezone.utc)
    add_event(db, job, "cancelled", job.error_message)
    db.commit()
    return {"job_id": str(job.id), "state": job.state, "idempotent": False}


@router.post("/{job_id}/retry", status_code=202)
def retry(job_id: uuid.UUID, db: Session = Depends(get_db)):
    old = db.get(Job, job_id)
    if not old:
        error(404, "job_not_found", "任务不存在")
    try:
        job = retry_job(db, old)
    except ValueError:
        error(409, "job_not_retryable", "当前状态不能重试")
    return {"job_id": str(job.id), "state": job.state, "parent_job_id": str(old.id)}
