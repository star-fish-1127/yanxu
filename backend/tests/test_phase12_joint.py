"""Joint phase-one/phase-two flow with a newly generated real workbook/version."""
import copy
import json
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Artifact, Forecast, Holding, HoldingCashflow, Job, ResearchVersion, ValuationSnapshot
from app.services.agent_service import DoubaoAgent
from app.worker import claim_next, process_job
from tests.conftest import post
from tests.test_phase1_snapshots import AS_OF, snapshot_payload
from tests.test_phase2_finance import create_fact, create_source


def test_joint_verified_fact_publish_snapshot_cashflow_and_actual_review(client, monkeypatch):
    frozen_path = get_settings().investment_root / "investment-app/var/versions/157b23f4-4a55-46bf-ab24-dfc426372003/保利物业输入.json"
    frozen = json.loads(frozen_path.read_text(encoding="utf-8"))

    def frozen_agent(self, job_dir, request, run_id, cancelled_file):
        return {"draft": {"ticker": "06049.HK", "as_of": AS_OF.isoformat(), "model": "income",
            "analysis": "隔离冻结输入联合验收；不冒充外部 CLI", "sources": [], "facts": [], "assumptions": [], "gaps": [],
            "input_config": copy.deepcopy(frozen)}}

    monkeypatch.setattr(DoubaoAgent, "run_research", frozen_agent)
    security = client.get("/api/v1/securities", params={"q": "06049"}).json()["candidates"][0]
    hist = frozen["deep"]["hist"]
    hist_period = str(hist.get("year") or "2025A")
    hist_revenue = Decimal(str(hist["revenue"]))
    source_id = create_source(client, security["id"])
    hist_fact = create_fact(client, security["id"], source_id, value=str(hist_revenue), unit="亿元", period_label=hist_period)
    created = post(client, "/api/v1/jobs", {"security_id": security["id"], "kind": "initial", "as_of": AS_OF.isoformat(),
        "engine": "doubao", "model": "income", "focus": "两期联合隔离验收", "target_return": "0.10", "margin_required": "0.20",
        "fact_bindings": [{"fact_id": hist_fact["id"], "field_path": "deep.hist.revenue"}]},
        headers={"Idempotency-Key": "phase12-joint-initial-0001"})
    assert created.status_code == 202, created.text
    process_job(*claim_next())
    with SessionLocal() as db:
        job = db.get(Job, created.json()["job_id"])
        assert job.state == "pending_review", job.error_message
        version = db.get(ResearchVersion, job.version_id)
        version_id = version.id
        assert job.request["fact_bindings"] == [{"fact_id": hist_fact["id"], "field_path": "deep.hist.revenue"}]
        assert version.inputs["deep"]["hist"]["revenue"] == pytest.approx(float(hist_revenue))
        hist = version.inputs["deep"]["hist"]
        hist_period = str(hist.get("year") or "2025A")
        hist_revenue = Decimal(str(hist["revenue"]))
        flows = db.scalars(select(HoldingCashflow).join(Holding, Holding.id == HoldingCashflow.holding_id)
            .where(Holding.version_id == version.id).order_by(HoldingCashflow.scenario, HoldingCashflow.sequence)).all()
        assert flows and {row.scenario for row in flows} == {"bear", "base", "bull"}
        assert all(row.input_hash and row.rule_version and row.flow_date for row in flows)
        base_flows = [row for row in flows if row.scenario == "base"]
        assert base_flows[0].kind == "buy" and base_flows[0].fee_rate == Decimal("0.001")
        assert base_flows[-1].kind == "exit" and base_flows[-1].fee_rate == Decimal("0.001")
        artifact_hashes = {row.relative_path: row.sha256 for row in db.scalars(select(Artifact).where(Artifact.version_id == version.id)).all()}
        assert artifact_hashes

    published = post(client, f"/api/v1/versions/{version_id}/review", {"action": "approve", "expected_revision": 1, "reason": "联合流程人工发布"})
    assert published.status_code == 200, published.text
    with SessionLocal() as db:
        published_summary = copy.deepcopy(db.get(ResearchVersion, version_id).summary)

    mode = post(client, f"/api/v1/securities/{security['id']}/snapshot-mode", {"read_enabled": True, "write_enabled": True})
    assert mode.status_code == 200
    payload = snapshot_payload(str(version_id), security["id"], "24.00")
    payload["target_return"] = "0.02"
    payload["margin_required"] = "0.01"
    rejected = post(client, "/api/v1/jobs", payload, headers={"Idempotency-Key": "phase12-joint-snapshot-0001"})
    assert rejected.status_code == 422 and rejected.json()["detail"]["code"] == "snapshot_threshold_immutable"
    payload["target_return"] = "0.10"
    payload["margin_required"] = "0.20"
    snapshot_job = post(client, "/api/v1/jobs", payload, headers={"Idempotency-Key": "phase12-joint-snapshot-0002"})
    assert snapshot_job.status_code == 202, snapshot_job.text
    process_job(*claim_next())
    with SessionLocal() as db:
        row = db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.job_id == snapshot_job.json()["job_id"]))
        snapshot_id = row.id
        assert row.summary["target_return"] == pytest.approx(0.10)
        assert row.summary["margin_required"] == pytest.approx(0.20)
        assert row.summary["cashflows"]["base"][0]["date"] == AS_OF.isoformat()
        assert row.summary["safety_margin"] == pytest.approx(0.135, abs=0.001)
        diagnostic = {"cashflow_checks": row.summary.get("cashflow_checks"), "entry_gate": row.summary.get("entry_gate"), "holding": row.summary.get("holding")}
    approved = post(client, f"/api/v1/snapshots/{snapshot_id}/review", {"action": "approve", "expected_revision": 1, "reason": "联合流程确认当前评估"})
    assert approved.status_code == 200, approved.text + json.dumps(diagnostic, ensure_ascii=False)
    current = client.get(f"/api/v1/securities/{security['id']}/current").json()
    assert current["current_is_valid"] is True and current["current"]["safety_margin"] == pytest.approx(0.135, abs=0.001)

    with SessionLocal() as db:
        forecast = db.scalar(select(Forecast).where(Forecast.version_id == version_id, Forecast.metric == "rev", Forecast.scenario == "base").order_by(Forecast.period))
        assert forecast is not None
        forecast_id = forecast.id
        forecast_period = forecast.period
        actual_value = forecast.value * Decimal("1.05") * Decimal("100000000")
    actual_source = post(client, "/api/v1/finance/sources", {"security_id": security["id"],
        "url": "https://example.com/isolated-synthetic-actual", "title": "隔离合成实际值（仅链路验收，非真实披露）",
        "locator": "自动化合成事实，用于复盘接口验证", "raw_excerpt": "非真实披露；数值由所选预测增加 5% 构造",
        "published_at": AS_OF.isoformat()})
    actual_year = forecast_period[:4]
    # A fact cannot be disclosed before its own fiscal period ends; the synthetic
    # actual is therefore placed on the first day after that period.
    disclosed_on = date(int(actual_year) + 1, 1, 1)
    actual_fact = create_fact(client, security["id"], actual_source.json()["id"], value=str(actual_value), unit="元",
        period_label=forecast_period.replace("E", "A"), period_start=f"{actual_year}-01-01", period_end=f"{actual_year}-12-31",
        disclosed_at=f"{disclosed_on.isoformat()}T10:00:00+08:00", known_at=f"{disclosed_on.isoformat()}T10:05:00+08:00")
    compared = post(client, "/api/v1/finance/actuals/compare", {"version_id": str(version_id),
        "forecast_id": str(forecast_id), "fact_id": actual_fact["id"]})
    assert compared.status_code == 200, compared.text
    assert float(compared.json()["rate"]) == pytest.approx(0.05)
    assert compared.json()["forecast_id"] == str(forecast_id) and compared.json()["fact_id"] == actual_fact["id"]

    with SessionLocal() as db:
        version = db.get(ResearchVersion, version_id)
        assert version.summary == published_summary
        after_hashes = {row.relative_path: row.sha256 for row in db.scalars(select(Artifact).where(Artifact.version_id == version.id)).all()}
        assert after_hashes == artifact_hashes
    bundle = client.get(f"/api/v1/finance/versions/{version_id}").json()
    assert len(bundle["research_facts"]) == 1 and bundle["research_facts"][0]["fact"]["id"] == hist_fact["id"]
    assert len(bundle["actual_records"]) == 1 and len(bundle["cashflows"]) == len(flows)
