import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Job, JobEvent, Security
from app.services.agent_service import AgentError, DoubaoAgent
from app.worker import _assert_active, claim_next, run_once
from tests.test_core import post


def create_initial_job(client) -> str:
    with SessionLocal() as db:
        security_id = db.scalar(select(Security.id).where(Security.code == "00116"))
    response = post(client, "/api/v1/jobs", {"security_id": str(security_id), "kind": "initial", "as_of": "2026-12-12", "engine": "doubao", "model": "income", "focus": "队列控制测试，不执行外部研究"}, headers={"Idempotency-Key": f"job-control-{uuid.uuid4()}"})
    assert response.status_code == 202
    return response.json()["job_id"]


def test_cancel_queued_job_is_not_claimed(client):
    job_id = create_initial_job(client)
    response = post(client, f"/api/v1/jobs/{job_id}/cancel", {})
    assert response.status_code == 200
    assert response.json()["state"] == "cancelled"
    assert run_once() is False
    with SessionLocal() as db:
        events = db.scalars(select(JobEvent).where(JobEvent.job_id == uuid.UUID(job_id)).order_by(JobEvent.seq)).all()
        assert [row.seq for row in events] == [1, 2]
        assert events[-1].state == "cancelled"


def test_expired_lease_requires_manual_recovery_and_invalidates_old_token(client):
    job_id = uuid.UUID(create_initial_job(client))
    claimed = claim_next()
    assert claimed and claimed[0] == job_id
    old_token = claimed[1]
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        job.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    recovered = claim_next()
    assert recovered is None
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        assert job.state == "failed" and job.error_code == "lease_expired_external_unknown"
        assert job.run_token is None and job.retryable is True
        with pytest.raises(AgentError) as error:
            _assert_active(db, job, old_token)
        assert error.value.code == "cancelled"
        states = db.scalars(select(JobEvent.state).where(JobEvent.job_id == job_id).order_by(JobEvent.seq)).all()
        assert states == ["queued", "resolving", "failed"]


def test_timeout_terminates_real_sleep_and_records_failure(client):
    agent = DoubaoAgent()
    workspace = get_settings().var_dir / "process-timeout"
    workspace.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with pytest.raises(AgentError) as error:
        agent._execute(["/bin/sleep", "30"], workspace, workspace / "logs", f"test-{uuid.uuid4()}", timeout=1)
    assert error.value.code == "timeout"
    assert error.value.retryable is True
    assert time.monotonic() - started < 10
    assert (workspace / "logs" / "agent.execution.json").is_file()


def test_process_group_cancellation_terminates_real_sleep(client):
    agent = DoubaoAgent()
    workspace = get_settings().var_dir / "process-cancel"
    workspace.mkdir(parents=True, exist_ok=True)
    cancel_file = workspace / "CANCELLED"
    cancel_file.unlink(missing_ok=True)
    errors = []
    def execute():
        try:
            agent._execute(["/bin/sleep", "30"], workspace, workspace / "logs", f"test-{uuid.uuid4()}", cancel_file, timeout=30)
        except AgentError as exc:
            errors.append(exc)
    thread = threading.Thread(target=execute)
    thread.start()
    time.sleep(0.2)
    cancel_file.write_text("cancel control test", encoding="utf-8")
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert len(errors) == 1 and errors[0].code == "cancelled"
