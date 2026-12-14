"""R3 workflow acceptance on disposable PostgreSQL, with explicitly controlled Agent fixtures."""
import copy
import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.db import SessionLocal
from app.models import Forecast, Job, ResearchVersion, Review, Security
from app.services.draft_service import apply_draft
from app.services.jsonutil import hash_json
from app.worker import _agent_request, claim_next, process_job
from tests.test_core import post
from tests.test_round2_controls import BASE_CFG

FIXTURE_SOURCE = {"id": "S1", "title": "CONTROLLED FIXTURE - not a real CLI response", "reference": "https://example.com/round3/financial-report", "locator": "固定测试财报表", "published_at": "2026-12-13"}


def make_security():
    with SessionLocal() as db:
        security = Security(code="98765", counter="HKD", name="第三轮固定测试证券", currency="HKD", verified_at=None, is_demo=False)
        db.add(security)
        db.commit()
        return security.id


def verify(client, security_id):
    response = post(client, f"/api/v1/securities/{security_id}/verify", {"name": "第三轮固定测试证券", "code": "98765", "counter": "HKD", "source_title": "固定身份来源", "source_url": "https://example.com/round3/security", "locator": "98765.HK 身份行"})
    assert response.status_code == 200, response.text


def submit(client, security_id, kind="initial", base_version_id=None):
    response = post(client, "/api/v1/jobs", {"security_id": str(security_id), "kind": kind, "as_of": "2026-12-13", "engine": "doubao", "model": "auto", "focus": "R3 controlled workflow", "target_return": 0.15, "margin_required": 0.30, "base_version_id": str(base_version_id) if base_version_id else None}, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert response.status_code == 202, response.text
    job_id = uuid.UUID(response.json()["job_id"])
    claimed = claim_next()
    assert claimed[0] == job_id
    process_job(*claimed)
    return job_id


def test_r3_b02_needs_data_retry_cross_period_publish_and_consecutive_reviews(client, monkeypatch):
    security_id = make_security()
    unverified = post(client, "/api/v1/jobs", {"security_id": str(security_id), "kind": "initial", "as_of": "2026-12-13", "engine": "doubao", "model": "auto", "focus": "unverified", "target_return": 0.15, "margin_required": 0.30}, headers={"Idempotency-Key": uuid.uuid4().hex})
    assert unverified.status_code == 422 and unverified.json()["detail"]["code"] == "security_unverified"
    verify(client, security_id)
    mode = {"value": "needs_data"}

    def controlled_agent(self, workspace, request, run_id, cancel_file):
        if mode["value"] == "needs_data":
            draft = {"model": "unsupported", "analysis": "固定待补资料夹具", "sources": [FIXTURE_SOURCE], "facts": [], "assumptions": [], "gaps": ["缺少完整模型输入"]}
        elif mode["value"] == "initial":
            cfg = copy.deepcopy(BASE_CFG)
            cfg["meta"].update({"name": "第三轮固定测试证券", "ticker": "98765.HK"})
            draft = {"model": "income", "analysis": "固定首次研究夹具，仅测试程序链路", "sources": [FIXTURE_SOURCE], "facts": [], "assumptions": [], "gaps": [], "input_config": cfg}
        elif mode["value"] == "update":
            facts = []
            for key, value in BASE_CFG["deep"]["hist"].items():
                if key in {"year", "note"} or not isinstance(value, (int, float)):
                    continue
                facts.append({"metric": f"deep.hist.{key}", "period": "2026A", "value": str(Decimal(str(value * 1.01)) * 10000), "unit": "万元", "currency": "CNY", "basis": "固定跨期披露", "source_id": "S1"})
            facts += [
                {"metric": "net_profit", "period": "TTM 2026A", "value": "160000", "unit": "万元", "currency": "CNY", "basis": "固定跨期披露", "source_id": "S1"},
                {"metric": "revenue", "period": "2026A", "value": "1730000", "unit": "万元", "currency": "CNY", "basis": "固定跨期披露", "source_id": "S1"},
            ]
            draft = {"model": "income", "analysis": "固定跨期更新夹具", "sources": [FIXTURE_SOURCE], "facts": facts,
                     "assumptions": [{"metric": "payout", "period": "2027E", "scenario": "base", "value": "48", "unit": "%", "reason": "固定跨期假设", "source_id": "S1"}], "gaps": []}
        else:
            draft = {"model": "income", "analysis": f"独立复核-{mode['value']}", "sources": [FIXTURE_SOURCE], "facts": [], "assumptions": [], "gaps": []}
        return {"draft": draft}

    monkeypatch.setattr("app.services.agent_service.DoubaoAgent.run_research", controlled_agent)
    needs_job = submit(client, security_id)
    with SessionLocal() as db:
        assert db.get(Job, needs_job).state == "needs_data"
        needs_version = db.scalar(select(ResearchVersion).where(ResearchVersion.job_id == needs_job))
        assert needs_version.status == "needs_data"
    retry = post(client, f"/api/v1/jobs/{needs_job}/retry", {})
    assert retry.status_code == 202
    mode["value"] = "initial"
    first_job = uuid.UUID(retry.json()["job_id"])
    process_job(*claim_next())
    with SessionLocal() as db:
        first = db.get(Job, first_job)
        assert first.state == "pending_review", first.error_message
        first_version_id = first.version_id
        first_version = db.get(ResearchVersion, first_version_id)
        assert first_version.number == 2 and first_version.inputs["meta"]["asof"] == "2026-12-13"
        periods = set(db.scalars(select(Forecast.period).where(Forecast.version_id == first_version_id)).all())
        assert {"2026E", "2027E", "2028E"}.issubset(periods)
        assert len(db.scalars(select(Forecast).where(Forecast.version_id == first_version_id)).all()) > 0
    published = post(client, f"/api/v1/versions/{first_version_id}/review", {"action": "approve", "reason": "R3 首次成果完整验收", "expected_revision": 1})
    assert published.status_code == 200, published.text

    mode["value"] = "update"
    update_job = submit(client, security_id, "financial_update", first_version_id)
    with SessionLocal() as db:
        job = db.get(Job, update_job)
        assert job.state == "pending_review", job.error_message
        second_version_id = job.version_id
        second = db.get(ResearchVersion, second_version_id)
        assert second.number == 3 and second.base_version_id == first_version_id
        assert second.inputs["deep"]["hist"]["year"] == "2026A"
        assert second.inputs["deep"]["hist"]["revenue"] == BASE_CFG["deep"]["hist"]["revenue"] * 1.01
        assert second.inputs["inputs"]["net_profit"]["value"] == 16
        assert any(row["period"] == "2026A" and row["values"][0] == 173 for row in second.inputs["financials"]["rows"])
        assert next(row for row in second.inputs["deep"]["drivers"] if row["key"] == "payout")["base"][1] == 0.48
        original = db.get(ResearchVersion, first_version_id)
        assert original.status == "published"
    published = post(client, f"/api/v1/versions/{second_version_id}/review", {"action": "approve", "reason": "R3 跨期成果完整验收", "expected_revision": 1})
    assert published.status_code == 200, published.text
    with SessionLocal() as db:
        published_base = db.get(ResearchVersion, second_version_id)
        original_summary_hash = hash_json(published_base.summary)
        original_content_hash = published_base.content_hash

    detail = client.get(f"/api/v1/versions/{second_version_id}").json()
    assert detail["summary"]["margin_required"] == 0.30 and detail["summary"]["target_return"] == 0.15
    assert all(light["state"] and light["as_of"] and light["note"] and light["observed"] is not None for light in detail["summary"]["lights"])
    finance = client.get(f"/api/v1/finance/versions/{second_version_id}").json()
    forecast = next(row for row in finance["forecasts"] if row["metric"] == "rev" and row["period"] == "2027E" and row["scenario"] == "base")
    actual = post(client, f"/api/v1/versions/{second_version_id}/actuals", {"metric": forecast["metric"], "period": forecast["period"], "basis": forecast["basis"], "value": 123.45, "forecast_id": forecast["id"]})
    assert actual.status_code == 201 and actual.json()["scenario"] == "base" and actual.json()["difference"] is not None
    pool = client.get("/api/v1/pool?return_pass=false&margin_pass=false&evidence_pass=true")
    assert pool.status_code == 200

    for mode_value, action, expected_state in [("first", "approve", "published"), ("second", "reject", "rejected")]:
        mode["value"] = mode_value
        review_job = submit(client, security_id, "review", second_version_id)
        with SessionLocal() as db:
            pending = db.scalar(select(Review).where(Review.job_id == review_job, Review.action == "independent_pending"))
            assert pending is not None
        response = post(client, f"/api/v1/jobs/{review_job}/review", {"action": action, "reason": f"R3 {mode_value} 独立复核结论", "expected_revision": 1})
        assert response.status_code == 200 and response.json()["status"] == expected_state, response.text
        with SessionLocal() as db:
            base = db.get(ResearchVersion, second_version_id)
            assert hash_json(base.summary) == original_summary_hash and base.content_hash == original_content_hash
            assert len(db.scalars(select(ResearchVersion).where(ResearchVersion.security_id == security_id)).all()) == 3
    with SessionLocal() as db:
        actions = db.scalars(select(Review.action).where(Review.version_id == second_version_id)).all()
        assert "independent_approved" in actions and "independent_rejected" in actions
        assert not db.scalars(select(Review).where(Review.version_id == second_version_id, Review.action == "independent_pending")).all()


def test_r3_b03_legacy_baseline_infers_model_instead_of_unsupported():
    cfg = copy.deepcopy(BASE_CFG)
    cfg["deep"].pop("model_type", None)
    with SessionLocal() as db:
        security = db.scalar(select(Security).where(Security.code == "06049"))
        base = ResearchVersion(security_id=security.id, number=91, kind="initial", as_of=date(2026, 12, 13), status="published", inputs=cfg, model_version="legacy", skill_hash="a" * 64, content_hash=uuid.uuid4().hex, summary={})
        db.add(base)
        db.flush()
        job = Job(security_id=security.id, kind="financial_update", as_of=date(2026, 12, 13), model="auto", focus="", target_return=Decimal("0.1"), margin_required=Decimal("0.2"), base_version_id=base.id, request={}, request_hash="x", idempotency_key=uuid.uuid4().hex)
        request = _agent_request(job, security, base)
        assert request["model"] == "income"


def test_r3_a03_cross_period_requires_complete_hist_group():
    request = {"kind": "financial_update", "ticker": "06049.HK", "security_name": "保利物业", "as_of": "2026-12-13", "target_return": 0.1, "baseline": copy.deepcopy(BASE_CFG)}
    draft = {"model": "income", "gaps": [], "sources": [FIXTURE_SOURCE], "assumptions": [], "facts": [{"metric": "deep.hist.revenue", "period": "2026A", "value": "1730000", "unit": "万元", "basis": "不完整跨期", "source_id": "S1"}]}
    try:
        apply_draft(draft, request)
        raise AssertionError("incomplete cross-period update must fail")
    except Exception as exc:
        assert getattr(exc, "code", None) == "period_mismatch"
