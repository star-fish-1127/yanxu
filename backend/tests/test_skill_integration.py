import json
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Artifact, Job, JobEvent, ResearchVersion, Security, Validation
from app.schemas import JobCreate
from app.services.job_service import create_job
from app.services.jsonutil import sha256_file
from app.services.skill_service import SkillService
from app.worker import run_once

pytestmark = pytest.mark.integration


def test_real_price_refresh_skills_worker_and_archive(client):
    source_json = get_settings().investment_root / "保利物业" / "保利物业输入.json"
    cfg = json.loads(source_json.read_text(encoding="utf-8"))
    originals = {path: sha256_file(path) for path in SkillService().source_artifacts(source_json)}
    with SessionLocal() as db:
        security = db.scalar(select(Security).where(Security.code == "06049"))
        base = ResearchVersion(
            security_id=security.id, number=1, kind="initial", as_of=date(2026, 12, 10),
            status="published", inputs=cfg, model_version="income:skill-v1.1",
            skill_hash="a" * 64, content_hash=sha256_file(source_json),
            summary={"model": "income", "target_return": 0.10, "margin_required": 0.20},
        )
        db.add(base)
        db.flush()
        payload = JobCreate(
            security_id=security.id, kind="price_refresh", as_of=date(2026, 12, 12),
            engine=None, model="income", base_version_id=base.id,
            quote={
                "price": "26.40", "quoted_at": "2026-12-11T16:08:42+08:00",
                "source_url": "https://aka.doubaocdn.com/l/3yTZmAKQaU",
                "source_title": "Wind万得 2026-12-11 收盘行情",
            },
        )
        job, duplicate = create_job(db, payload, "integration-real-price-refresh-0001")
        assert not duplicate
        job_id, base_id = job.id, base.id
    assert run_once() is True
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        assert job.state == "pending_review", (job.error_code, job.error_message)
        assert job.engine is None
        version = db.get(ResearchVersion, job.version_id)
        assert version.status == "pending_review"
        assert version.number == 2
        assert version.as_of == date(2026, 12, 10)
        assert version.inputs["inputs"]["price"]["value"] == 26.4
        assert db.get(ResearchVersion, base_id).status == "published"
        checks = db.scalars(select(Validation).where(Validation.version_id == version.id)).all()
        names = {row.check_name for row in checks}
        assert {"verify_tracker", "verify_deep_acceptance", "verify_report", "verify_holding"} <= names
        assert {"build_tracker", "report_builder", "entry_gate_semantics"} <= names
        assert all(row.status == "passed" for row in checks)
        artifacts = db.scalars(select(Artifact).where(Artifact.version_id == version.id)).all()
        assert any(row.kind == "xlsx" for row in artifacts)
        assert any(row.kind == "docx" for row in artifacts)
        assert any(row.kind == "spec_json" for row in artifacts)
        for row in artifacts:
            path = get_settings().var_dir / "versions" / str(version.id) / row.relative_path
            assert path.is_file() and not path.is_symlink()
            assert sha256_file(path) == row.sha256
        events = db.scalars(select(JobEvent).where(JobEvent.job_id == job.id).order_by(JobEvent.seq)).all()
        assert [row.seq for row in events] == list(range(1, len(events) + 1))
        assert events[-1].state == "pending_review"
    assert all(sha256_file(path) == digest for path, digest in originals.items())
