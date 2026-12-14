import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import ResearchVersion, Security, SecurityAlias, Source
from ..schemas import SecurityDraft, SecurityVerify
from ..services.identity import normalize_alias, normalize_code
from .helpers import error

router = APIRouter(prefix="/securities", tags=["securities"])


def security_dict(item: Security, has_version: bool | None = None) -> dict:
    return {"id": str(item.id), "code": item.code, "ticker": f"{item.code}.HK", "counter": item.counter, "name": item.name, "market": item.market, "currency": item.currency, "verified": item.verified_at is not None, "is_demo": item.is_demo, "has_research": has_version}


@router.get("")
def search(q: str = Query(default="", max_length=120), db: Session = Depends(get_db)):
    query = q.strip()
    code = normalize_code(query)
    if code:
        rows = db.scalars(select(Security).where(Security.code == code, Security.is_active.is_(True))).all()
    elif query:
        normalized = normalize_alias(query)
        ids = select(SecurityAlias.security_id).where(SecurityAlias.normalized.contains(normalized))
        rows = db.scalars(select(Security).where(or_(Security.id.in_(ids), Security.name.contains(query)), Security.is_active.is_(True))).all()
    else:
        rows = db.scalars(select(Security).where(Security.is_active.is_(True)).order_by(Security.name)).all()
    return {"query": q, "candidates": [security_dict(row) for row in rows], "source": "本地已登记证券主数据", "ambiguous": len(rows) > 1}


@router.post("", status_code=201)
def create_draft(payload: SecurityDraft, db: Session = Depends(get_db)):
    conflict = db.scalar(select(Security).where(Security.code == payload.code, Security.counter == payload.counter))
    name_conflict = db.scalar(select(Security).where(Security.name == payload.name, Security.code != payload.code))
    if conflict or name_conflict:
        error(409, "security_conflict", "代码或名称与已有证券冲突")
    security = Security(**payload.model_dump(), market="HKEX", verified_at=None)
    db.add(security)
    db.flush()
    db.add(SecurityAlias(security_id=security.id, alias=security.name, normalized=normalize_alias(security.name)))
    db.commit()
    return {**security_dict(security), "status": "draft", "message": "未核验草稿不能进入正式研究或发布"}


@router.post("/{security_id}/verify")
def verify_security(security_id: str, payload: SecurityVerify, db: Session = Depends(get_db)):
    security = db.get(Security, uuid.UUID(security_id))
    if not security or not security.is_active:
        error(404, "security_not_found", "证券不存在")
    if security.is_demo:
        error(422, "demo_cannot_verify", "演示证券不能核验为正式证券")
    if payload.code != security.code or payload.counter != security.counter or normalize_alias(payload.name) != normalize_alias(security.name):
        error(422, "identity_mismatch", "名称、代码或交易货币与待核验草稿不一致")
    parsed = urlparse(payload.source_url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        error(422, "unsafe_source", "身份核验来源必须为不含凭据的 HTTPS URL")
    if security.verified_at is None:
        source = Source(security_id=security.id, url=payload.source_url, title=payload.source_title,
                        locator=payload.locator, status="identity_verified",
                        raw={"role": "security_identity", "confirmed_name": payload.name,
                             "confirmed_code": payload.code, "counter": payload.counter})
        db.add(source)
        security.verified_at = datetime.now(timezone.utc)
        for alias in {security.code, f"{security.code}.HK", security.code.lstrip("0")}:
            db.add(SecurityAlias(security_id=security.id, alias=alias, normalized=normalize_alias(alias)))
        db.commit()
    return {**security_dict(security), "status": "verified", "message": "名称、代码、币种及身份来源已登记"}
