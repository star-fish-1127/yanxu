import json
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import AgentProfile
from ..services.agent_service import AgentError, DoubaoAgent, redact
from .helpers import error

router = APIRouter(prefix="/agents", tags=["agents"])


@router.get("")
def agents(db: Session = Depends(get_db)):
    rows = db.query(AgentProfile).order_by(AgentProfile.provider).all()
    if not rows:
        profile = AgentProfile(provider="doubao", executable=str(get_settings().doubao_executable))
        db.add(profile)
        db.commit()
        rows = [profile]
    return {"agents": [{"provider": row.provider, "status": row.status, "auth_status": row.auth_status, "version": row.detected_version, "last_check": row.last_check, "enabled": row.enabled, "capabilities": row.capabilities} for row in rows], "default": "doubao", "fallback": None}


@router.post("/{provider}/probe")
def probe(provider: str, execute: bool = Query(default=False), db: Session = Depends(get_db)):
    if provider != "doubao":
        error(404, "agent_not_found", "首版仅启用豆包 CLI")
    agent = DoubaoAgent()
    profile = db.get(AgentProfile, provider) or AgentProfile(provider=provider)
    profile.executable = str(agent.executable)
    started = time.monotonic()
    evidence = {"execute": execute, "real_cli": True}
    try:
        result = agent.probe(execute, get_settings().var_dir / "logs" / f"probe-{int(time.time())}")
        evidence["result"] = result
        profile.status = result["status"]
        profile.auth_status = result.get("auth_status", "unknown")
        profile.detected_version = result.get("version")
        profile.capabilities = {"noninteractive": result["status"] == "ready", "structured_output": result["status"] == "ready", "help": result.get("help_available", False)}
    except AgentError as exc:
        profile.status = exc.code
        profile.auth_status = "required" if exc.code == "auth_required" else "unknown"
        evidence["error"] = {"code": exc.code, "message": str(exc), "log": redact(exc.log, 4000)}
        result = {"status": exc.code, "next_action": "检查官方登录、额度或输出格式", "real_cli": True}
    profile.last_check = datetime.now(timezone.utc)
    db.add(profile)
    db.commit()
    evidence["elapsed_seconds"] = round(time.monotonic() - started, 3)
    path = get_settings().var_dir / "logs" / f"doubao-probe-{int(time.time())}.json"
    path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return {**result, "evidence_path": f"var/logs/{path.name}", "elapsed_seconds": evidence["elapsed_seconds"]}
