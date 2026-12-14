import uuid

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import ResearchVersion, Security, ValuationSnapshot
from ..schemas import ReviewCreate, SnapshotMode
from ..services.snapshot_service import current_research_state, review_snapshot, snapshot_dict
from .helpers import error

router = APIRouter(tags=["valuation-snapshots"])


@router.get("/snapshots/{snapshot_id}")
def detail(snapshot_id: uuid.UUID, db: Session = Depends(get_db)):
    row = db.get(ValuationSnapshot, snapshot_id)
    if not row:
        error(404, "snapshot_not_found", "估值快照不存在")
    return snapshot_dict(db, row)


@router.post("/snapshots/{snapshot_id}/review")
def review(snapshot_id: uuid.UUID, payload: ReviewCreate, db: Session = Depends(get_db)):
    existing = db.get(ValuationSnapshot, snapshot_id)
    if existing and existing.state in {"effective", "rejected"}:
        expected_state = "effective" if payload.action == "approve" else "rejected"
        if existing.state == expected_state:
            return {"snapshot_id": str(existing.id), "state": existing.state, "revision": existing.revision, "idempotent": True}
        error(409, "snapshot_state_conflict", "快照已完成相反方向的确认，不能重复改写")
    try:
        row = review_snapshot(db, snapshot_id, payload.action, payload.reason, payload.expected_revision)
    except ValueError as exc:
        db.rollback()
        code = str(exc)
        error(409, code, {
            "snapshot_revision_conflict": "快照已处理或版本号不一致",
            "snapshot_job_not_reviewable": "快照任务不在可确认状态",
            "snapshot_base_changed": "基线已变化，旧快照禁止确认",
            "snapshot_quote_invalid": "报价标的或时间无效",
            "snapshot_quote_stale": "较旧报价不能替代已生效的新报价",
            "snapshot_quote_conflict": "同一时点存在不同报价内容，须先核对来源",
            "snapshot_calculation_invalid": "现金流、证据时效或目标 XIRR 未核验，禁止确认",
            "snapshot_expired": "评估日已跨日，昨日待审快照不能确认为当前资格",
            "snapshot_mode_disabled": "快照写入开关已关闭，禁止确认",
        }.get(code, "快照确认失败"))
    if not row:
        error(404, "snapshot_not_found", "估值快照不存在")
    return {"snapshot_id": str(row.id), "state": row.state, "revision": row.revision}


@router.get("/securities/{security_id}/snapshot-mode")
def get_mode(security_id: uuid.UUID, db: Session = Depends(get_db)):
    row = db.get(Security, security_id)
    if not row:
        error(404, "security_not_found", "证券不存在")
    return {"security_id": str(row.id), "read_enabled": row.snapshot_read_enabled, "write_enabled": row.snapshot_write_enabled}


@router.post("/securities/{security_id}/snapshot-mode")
def set_mode(security_id: uuid.UUID, payload: SnapshotMode, db: Session = Depends(get_db)):
    row = db.get(Security, security_id)
    if not row:
        error(404, "security_not_found", "证券不存在")
    row.snapshot_read_enabled = payload.read_enabled
    row.snapshot_write_enabled = payload.write_enabled
    db.commit()
    return {"security_id": str(row.id), "read_enabled": row.snapshot_read_enabled, "write_enabled": row.snapshot_write_enabled}


@router.get("/securities/{security_id}/current")
def current(security_id: uuid.UUID, db: Session = Depends(get_db)):
    row = db.scalar(select(ResearchVersion).where(ResearchVersion.security_id == security_id,
        ResearchVersion.status == "published").order_by(ResearchVersion.number.desc()).limit(1))
    if not row:
        error(404, "published_version_not_found", "该证券尚无已发布研究")
    return current_research_state(db, row)
