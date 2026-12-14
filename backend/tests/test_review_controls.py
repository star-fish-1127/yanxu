import json
import uuid
from datetime import date

from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Artifact, Job, ResearchVersion, Review, Security, Validation
from app.schemas import JobCreate
from app.services.job_service import create_job
from app.services.jsonutil import hash_json, sha256_file
from tests.test_core import post


REQUIRED_CHECKS = {"build_tracker", "report_builder", "verify_tracker", "verify_deep_acceptance", "verify_report", "verify_holding"}


def make_reviewable(label: str, complete: bool = True):
    with SessionLocal() as db:
        security = db.scalar(select(Security).where(Security.code == "06049"))
        inputs = {"meta": {"name": "保利物业", "ticker": "06049.HK", "asof": "2026-12-12"}, "deep": {"model_type": "dividend"}}
        summary = {"model": "income", "input_hash": hash_json(inputs)}
        version = ResearchVersion(security_id=security.id, number=1, kind="initial", as_of=date(2026, 12, 12), status="pending_review", inputs=inputs, model_version="security-control-fixture", skill_hash="a" * 64, content_hash=uuid.uuid4().hex, summary=summary)
        db.add(version)
        db.flush()
        payload = JobCreate(security_id=security.id, kind="initial", as_of=date(2026, 12, 12), model="income")
        job, _ = create_job(db, payload, f"review-control-{label}-{uuid.uuid4()}")
        version.job_id = job.id
        job.version_id = version.id
        job.state = "pending_review"
        job.run_token = None
        root = get_settings().var_dir / "versions" / str(version.id)
        root.mkdir(parents=True, exist_ok=True)
        spec_path = root / "security-control.spec.json"
        if not complete:
            spec_path.write_text('{"purpose":"publish gate control fixture"}', encoding="utf-8")
            db.add(Artifact(version_id=version.id, job_id=job.id, kind="spec_json", relative_path=spec_path.name, sha256=sha256_file(spec_path), size=spec_path.stat().st_size, mime="application/json"))
            db.add(Validation(version_id=version.id, job_id=job.id, check_name="control_fixture", status="passed", details={}))
            db.commit()
            return version.id, spec_path

        def add_artifact(name: str, kind: str, content: bytes):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            db.add(Artifact(version_id=version.id, job_id=job.id, kind=kind, relative_path=name, sha256=sha256_file(path), size=path.stat().st_size, mime="application/octet-stream"))

        add_artifact("input.json", "input_json", json.dumps(inputs, ensure_ascii=False).encode())
        add_artifact("book.xlsx", "xlsx", b"controlled xlsx fixture")
        add_artifact("report.md", "md", "# controlled report\n".encode())
        add_artifact("report.docx", "docx", b"controlled docx fixture")
        spec_path.write_text(json.dumps({"workbook": "book.xlsx", "md": "report.md", "docx": "report.docx"}), encoding="utf-8")
        db.add(Artifact(version_id=version.id, job_id=job.id, kind="spec_json", relative_path=spec_path.name, sha256=sha256_file(spec_path), size=spec_path.stat().st_size, mime="application/json"))
        mappings = [{"path": "inputs.net_profit.value", "value": 1}]
        add_artifact("model-mappings.json", "mapping_json", json.dumps(mappings).encode())
        result_summary = {**summary, "workbook_hash": sha256_file(root / "book.xlsx")}
        add_artifact("result.json", "machine_result", json.dumps({"version_id": str(version.id), "job_id": str(job.id), "summary": result_summary, "mappings": mappings}).encode())
        for name in sorted(REQUIRED_CHECKS):
            relative = f"logs/{name}.log"
            add_artifact(relative, "validation_log", f"{name} passed\n".encode())
            db.add(Validation(version_id=version.id, job_id=job.id, check_name=name, status="passed", details={"log_sha256": sha256_file(root / relative)}, log_path=relative))
        db.add(Validation(version_id=version.id, job_id=job.id, check_name="entry_gate_semantics", status="passed", details={"decision": "controlled"}))
        db.commit()
        return version.id, spec_path


def test_spec_only_and_arbitrary_pass_record_cannot_publish(client):
    version_id, _ = make_reviewable("spec-only", complete=False)
    response = post(client, f"/api/v1/versions/{version_id}/review", {"action": "approve", "reason": "必须拒绝不完整成果", "expected_revision": 1})
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "publication_incomplete"
    with SessionLocal() as db:
        assert db.get(ResearchVersion, version_id).status == "pending_review"


def test_double_review_is_single_committed_transition(client):
    version_id, _ = make_reviewable("double")
    body = {"action": "approve", "reason": "双客户端发布门禁控制测试", "expected_revision": 1}
    first = post(client, f"/api/v1/versions/{version_id}/review", body)
    second = post(client, f"/api/v1/versions/{version_id}/review", body)
    assert first.status_code == 200, first.text
    assert second.status_code == 409
    with SessionLocal() as db:
        version = db.get(ResearchVersion, version_id)
        assert version.status == "published" and version.revision == 2
        assert len(db.scalars(select(Review).where(Review.version_id == version_id)).all()) == 1


def test_tampered_artifact_blocks_publish(client):
    version_id, path = make_reviewable("tamper")
    path.write_text('{"purpose":"tampered after hash"}', encoding="utf-8")
    response = post(client, f"/api/v1/versions/{version_id}/review", {"action": "approve", "reason": "篡改门禁控制测试", "expected_revision": 1})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "artifact_tampered"
    with SessionLocal() as db:
        assert db.get(ResearchVersion, version_id).status == "pending_review"
        assert db.scalar(select(Validation).where(Validation.version_id == version_id, Validation.check_name == "artifact_integrity")).status == "failed"
