"""Third-round regression tests. R3-* IDs are separate from original T01-T35."""
import copy
import json
import uuid
from datetime import date
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Job, ResearchVersion, Review, Security
from app.services.agent_service import AgentError
from app.services.draft_service import apply_draft
from app.services.jsonutil import hash_json
from app.worker import _assert_active, _save_calculated, _save_review, claim_next
from tests.test_core import post
from tests.test_round2_controls import BASE_CFG, create_job_direct, v2_values

SOURCE = {"id": "S1", "title": "第三轮固定测试证据", "reference": "https://example.com/report", "locator": "FY2025 损益表", "published_at": "2026-12-01"}


def update_request():
    return {"kind": "financial_update", "ticker": "06049.HK", "security_name": "保利物业", "as_of": "2026-12-13", "target_return": 0.10, "margin_required": 0.20, "baseline": copy.deepcopy(BASE_CFG)}


def draft(facts, assumptions=None):
    return {"model": "income", "gaps": [], "sources": [SOURCE], "facts": facts, "assumptions": assumptions or []}


def test_r3_a01_all_financial_paths_convert_amount_units():
    period = BASE_CFG["inputs"]["net_profit"]["provenance"]["period"]
    facts = [
        {"metric": "deep.hist.revenue", "period": "2025A", "value": "1712600", "unit": "万元", "currency": "CNY", "basis": "固定披露", "source_id": "S1"},
        {"metric": "net_profit", "period": period, "value": "154900", "unit": "万元", "currency": "CNY", "basis": "固定披露", "source_id": "S1"},
        {"metric": "收入(亿元)", "period": "FY2025（实际）", "value": "1712600", "unit": "万元", "currency": "CNY", "basis": "固定披露", "source_id": "S1"},
    ]
    mapped, records = apply_draft(draft(facts), update_request())
    assert mapped["deep"]["hist"]["revenue"] == 171.26
    assert mapped["inputs"]["net_profit"]["value"] == 15.49
    row = next(row for row in mapped["financials"]["rows"] if row["period"] == "FY2025（实际）")
    assert row["values"][0] == 171.26
    assert all(row["original_currency"] == "CNY" and row["original_unit"] == "万元" for row in records)


def test_r3_a02_ratio_amount_and_cross_currency_guards():
    period = BASE_CFG["inputs"]["net_profit"]["provenance"]["period"]
    bad_ratio = draft([], [{"metric": "payout", "period": "2027E", "scenario": "base", "value": "5", "unit": "亿元", "reason": "错误量纲", "source_id": "S1"}])
    with pytest.raises(AgentError) as exc:
        apply_draft(bad_ratio, update_request())
    assert exc.value.code == "unit_mismatch"
    cross = draft([{"metric": "net_profit", "period": period, "value": "20", "unit": "亿元", "currency": "HKD", "basis": "跨币种转换", "source_id": "S1"}])
    mapped, records = apply_draft(cross, update_request())
    assert mapped["inputs"]["net_profit"]["value"] == pytest.approx(20 * BASE_CFG["inputs"]["fx"]["value"])
    assert records[0]["fx_rate"] == BASE_CFG["inputs"]["fx"]["value"]
    request = update_request()
    request["baseline"]["inputs"]["fx"]["value"] = None
    with pytest.raises(AgentError) as exc:
        apply_draft(cross, request)
    assert exc.value.code == "fx_required"


def test_r3_b01_external_security_verification_and_initial_retry(client):
    created = post(client, "/api/v1/securities", {"name": "第三轮核验标的", "code": "98765", "counter": "HKD", "currency": "HKD"})
    assert created.status_code == 201
    security_id = created.json()["id"]
    verified = post(client, f"/api/v1/securities/{security_id}/verify", {"name": "第三轮核验标的", "code": "98765", "counter": "HKD", "source_title": "固定身份核验来源", "source_url": "https://example.com/security/98765", "locator": "股份代号 98765"})
    assert verified.status_code == 200 and verified.json()["verified"] is True
    with SessionLocal() as db:
        security = db.get(Security, uuid.UUID(security_id))
        assert security.verified_at is not None
        db.add(ResearchVersion(security_id=security.id, number=1, kind="initial", as_of=date(2026, 12, 13), status="needs_data", inputs={}, model_version="test", skill_hash="a" * 64, content_hash=uuid.uuid4().hex, summary={}))
        db.commit()
    submitted = post(client, "/api/v1/jobs", {"security_id": security_id, "kind": "initial", "as_of": "2026-12-13", "engine": "doubao", "model": "auto", "focus": "重新首次研究", "target_return": 0.1, "margin_required": 0.2}, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert submitted.status_code == 202


def test_r3_c01_simulation_uses_normalized_legacy_input_and_current_target():
    from app.api.simulations import _run_config
    from app.config import get_settings
    cfg = copy.deepcopy(BASE_CFG)
    cfg["deep"].pop("model_type", None)
    payload = SimpleNamespace(scenario="base", drivers={}, primary={}, mid_cycle={}, price=None, fx_rate=None, target_return=0.15, margin_required=0.30, evaluation_date=date(2026, 12, 13))
    from app.services.skill_service import SkillService
    cfg_root = get_settings().var_dir / "r3-c01-repro"
    cfg_root.mkdir(parents=True, exist_ok=True)
    built = _run_config(SkillService(), cfg, cfg_root, "run", target_return=payload.target_return, margin_required=payload.margin_required, evaluation_date=payload.evaluation_date)
    assert built["target_return"] == 0.15
    assert built["margin_required"] == 0.30


def test_r3_d01_stale_worker_cannot_commit_after_midflight_cancel():
    job_id = create_job_direct()
    token = claim_next()[1]
    built = {"config": {}}
    with SessionLocal() as worker_db, SessionLocal() as client_db, SessionLocal() as observer_db:
        stale_job = worker_db.scalar(select(Job).where(Job.id == job_id).with_for_update())
        assert stale_job is not None
        worker_db.commit()  # Release the row lock but retain this Session and its stale Job object.
        cancelled = client_db.scalar(select(Job).where(Job.id == job_id).with_for_update())
        cancelled.state = "cancelled"
        cancelled.run_token = None
        client_db.commit()
        observer_db.commit()
        with pytest.raises(AgentError) as exc:
            _save_calculated(worker_db, stale_job, token, built, 0.1, 0.2, {"sources": []}, [], [])
        assert exc.value.code == "cancelled"
        worker_db.rollback()
    with SessionLocal() as db:
        assert db.scalar(select(ResearchVersion).where(ResearchVersion.job_id == job_id)) is None


def test_r3_e01_version_summary_contract_normalizes_legacy_lights(client):
    with SessionLocal() as db:
        security = db.scalar(select(Security).where(Security.code == "06049"))
        version = ResearchVersion(security_id=security.id, number=90, kind="initial", as_of=date(2026, 12, 13), status="published", inputs={}, model_version="legacy", skill_hash="a" * 64, content_hash=uuid.uuid4().hex, summary={"lights": [{"name": "应收", "result": "红", "asof": "2026-12-01", "reason": "超过阈值", "observed": 0.2, "blocker": True}]})
        db.add(version)
        db.commit()
        version_id = version.id
    data = client.get(f"/api/v1/versions/{version_id}").json()
    light = data["summary"]["lights"][0]
    assert light["state"] == "红" and light["as_of"] == "2026-12-01" and light["note"] == "超过阈值"


def test_r3_f01_independent_review_does_not_mutate_published_summary():
    job_id = create_job_direct()
    token = claim_next()[1]
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        security = db.get(Security, job.security_id)
        base = ResearchVersion(security_id=security.id, number=80, kind="initial", as_of=date(2026, 12, 13), status="published", inputs={}, model_version="base", skill_hash="a" * 64, content_hash=uuid.uuid4().hex, summary={"conclusion": "原发布结论"})
        db.add(base)
        db.flush()
        job.base_version_id = base.id
        job.kind = "review"
        original_hash = hash_json(base.summary)
        draft = {"analysis": "独立复核结论", "facts": [], "assumptions": [], "sources": [SOURCE], "gaps": []}
        pending = _save_review(db, job, token, draft)
        db.commit()
        assert base.summary == {"conclusion": "原发布结论"} and hash_json(base.summary) == original_hash
        assert base.status == "published" and base.reviewed_at is None
        assert pending.action == "independent_pending"
        assert job.state == "pending_review" and job.version_id == base.id
