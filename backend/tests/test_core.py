import json
import threading
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.db import SessionLocal, engine
from app.models import (Artifact, Forecast, Job, ResearchVersion, Security, Simulation, Validation)
from app.services.agent_service import AgentError, DoubaoAgent
from app.services.calculations import (convert_amount, discount_cap, eligible_dividend, max_purchase_price,
                                       prediction_variance, safety_margin, ttm, upside, xirr)
from app.services.identity import normalize_code
from app.services.research_service import evaluate_light, research_summary
from app.worker import claim_next, process_job
from .conftest import post


def security(code="00116"):
    with SessionLocal() as db:
        item = db.scalar(select(Security).where(Security.code == code))
        return {"id": str(item.id), "name": item.name}


def initial_payload(code="00116"):
    return {"security_id": security(code)["id"], "kind": "initial", "as_of": "2026-12-12", "engine": "doubao", "model": "auto", "focus": "真实测试", "target_return": "0.10", "margin_required": "0.20"}


def test_t01_t02_schema_and_alias_search(client):
    tables = {"security","security_alias","source","quote","fact","agent_profile","job","job_event","research_version","forecast","valuation","holding","signal","validation","artifact","review","simulation"}
    with engine.connect() as conn:
        actual = {row[0] for row in conn.exec_driver_sql("select tablename from pg_tables where schemaname='public'")}
    assert tables <= actual
    assert normalize_code("HK06049") == "06049"
    assert normalize_code("７００.HK") == "00700"
    assert normalize_code("00000") == ""
    assert normalize_code("ABC") == ""
    for query in ("06049", "HK06049", "保利物業", "poly property"):
        response = client.get(f"/api/v1/securities?q={query}")
        assert response.status_code == 200
        assert response.json()["candidates"][0]["code"] == "06049"
    response = post(client, "/api/v1/securities", {"name": "重复公司", "code": "06049", "counter": "HKD", "currency": "HKD"})
    assert response.status_code == 409


def test_t03_job_idempotency_and_baseline(client):
    payload = initial_payload()
    key = f"test-{uuid.uuid4()}"
    first = post(client, "/api/v1/jobs", payload, headers={"Idempotency-Key": key})
    second = post(client, "/api/v1/jobs", payload, headers={"Idempotency-Key": key})
    assert first.status_code == second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]
    assert second.json()["deduplicated"] is True
    changed = {**payload, "focus": "不同请求"}
    assert post(client, "/api/v1/jobs", changed, headers={"Idempotency-Key": key}).status_code == 409
    update = {**payload, "kind": "financial_update", "base_version_id": None}
    assert post(client, "/api/v1/jobs", update, headers={"Idempotency-Key": f"test-{uuid.uuid4()}"}).status_code == 422


def test_t08_cancel_and_retry_preserves_parent(client):
    result = post(client, "/api/v1/jobs", initial_payload(), headers={"Idempotency-Key": f"test-{uuid.uuid4()}"}).json()
    job_id = result["job_id"]
    assert post(client, f"/api/v1/jobs/{job_id}/cancel", {}).json()["state"] == "cancelled"
    assert post(client, f"/api/v1/jobs/{job_id}/cancel", {}).json()["idempotent"] is True
    retry = post(client, f"/api/v1/jobs/{job_id}/retry", {})
    assert retry.status_code == 202
    assert retry.json()["parent_job_id"] == job_id
    events = client.get(f"/api/v1/jobs/{job_id}/events?after=0").json()["events"]
    assert [row["seq"] for row in events] == sorted(row["seq"] for row in events)


def test_t09_skip_locked_single_claim_and_stale_token(client):
    job_id = post(client, "/api/v1/jobs", initial_payload(), headers={"Idempotency-Key": f"test-{uuid.uuid4()}"}).json()["job_id"]
    results = []
    barrier = threading.Barrier(3)
    def claim():
        barrier.wait()
        results.append(claim_next())
    threads = [threading.Thread(target=claim) for _ in range(2)]
    for thread in threads: thread.start()
    barrier.wait()
    for thread in threads: thread.join()
    assert sum(result is not None for result in results) == 1
    claimed = next(result for result in results if result)
    assert str(claimed[0]) == job_id
    process_job(uuid.UUID(job_id), "stale-token")
    with SessionLocal() as db:
        assert db.get(Job, uuid.UUID(job_id)).version_id is None


def test_t05_agent_installed_diagnostic():
    result = DoubaoAgent().diagnostic()
    assert result["exists"] is True
    assert "2.40.2" in result["version"]
    assert result["help_available"] is True


def test_t07_agent_schema_and_failure_classification():
    agent = DoubaoAgent()
    draft = {"ticker":"06049.HK","as_of":"2026-12-10","model":"income","analysis":"测试草稿","sources":[{"id":"S1","title":"公告","locator":"P1","published_at":"2026-12-10","reference":"https://example.com/a.pdf"}],"facts":[{"metric":"revenue","period":"2026H1","value":"1","unit":"亿元人民币","basis":"披露","source_id":"S1"}],"assumptions":[],"gaps":[]}
    agent.validate_draft(draft,"06049.HK",date(2026,12,10))
    with pytest.raises(AgentError, match="截止日"):
        bad = dict(draft); bad["sources"] = [dict(draft["sources"][0], published_at="2026-12-11")]; agent.validate_draft(bad,"06049.HK",date(2026,12,10))
    bad = dict(draft); bad["facts"] = [dict(draft["facts"][0], source_id="UNKNOWN")]
    with pytest.raises(AgentError, match="来源"):
        agent.validate_draft(bad,"06049.HK",date(2026,12,10))


def test_t12_t13_financial_units_and_light_rules():
    assert convert_amount(Decimal("8829177"),"千元","亿元") == Decimal("88.29177")
    assert ttm(Decimal("100"),Decimal("40"),Decimal("45")) == Decimal("105")
    poly = {"value":0.1291,"test":"=IF($G{row}=\"\",\"待填\",IF($G{row}>0.05,\"红\",IF($G{row}>0,\"黄\",\"绿\")))"}
    netease = {"value":3.04,"test":"=IF($G{row}=\"\",\"待填\",IF($G{row}>=1,\"绿\",\"红\"))"}
    assert evaluate_light(poly) == "红"
    assert evaluate_light(netease) == "绿"
    assert evaluate_light({"value":None,"test":poly["test"]}) == "未知"


def test_financial_math_and_eligibility():
    assert safety_margin(Decimal("80"),Decimal("100")) == Decimal("0.2")
    assert upside(Decimal("80"),Decimal("100")) == Decimal("0.25")
    assert discount_cap(Decimal("100"),Decimal("0.2")) == Decimal("80")
    assert safety_margin(Decimal("80"),Decimal("0")) is None
    assert eligible_dividend(date(2026,8,25),date(2026,8,25),date(2026,9,20),Decimal("2"))[0] == 0
    flows = [(date(2026,1,1),Decimal("121"))]
    irr = xirr([(date(2022,1,1),Decimal("-100")),(date(2024,1,1),Decimal("121"))])
    assert irr is not None and abs(irr-Decimal("0.1")) < Decimal("0.000001")
    cap = max_purchase_price(date(2024,1,1),flows,Decimal("0.10"))
    assert cap is not None and abs(cap-Decimal("100")) < Decimal("0.1")
    assert prediction_variance(Decimal("1.1"),Decimal("0")) == {"difference":Decimal("1.1"),"rate":None}
    assert prediction_variance(Decimal("110"),Decimal("100")) == {"difference":Decimal("10"),"rate":Decimal("0.1")}


def test_t14_demo_never_qualified():
    cfg = {"meta":{"name":"合成样本","ticker":"00001.HK","asof":"2026-12-12","report_period":"演示"},"inputs":{"price":{"value":1}},"lights":{"items":[]},"sources":{"todos":[]},"deep":{"model_type":"income","hist":{"caliber":"演示"},"holding":{}},"overview":{}}
    summary = research_summary(cfg,{"price":1,"anchor":2,"h_irr_base":0.2})
    assert summary["qualified"] is False
    assert summary["risk_blocked"] is True


def test_t21_csrf_origin_and_glossary(client):
    assert client.get("/api/v1/glossary").json()["count"] == 30
    response = post(client,"/api/v1/agents/doubao/probe?execute=false",{},headers={"Origin":"https://evil.example","Sec-Fetch-Site":"cross-site"})
    assert response.status_code == 403
    response = client.post("/api/v1/agents/doubao/probe?execute=false",json={})
    assert response.status_code == 403


def test_t20_zero_predicted_actual(client):
    with SessionLocal() as db:
        sec = db.scalar(select(Security).where(Security.code=="06049"))
        version = ResearchVersion(security_id=sec.id,number=1,kind="initial",as_of=date(2026,12,12),status="published",inputs={},model_version="test",skill_hash="a"*64,content_hash="b"*64,summary={})
        db.add(version);db.flush()
        forecast=Forecast(version_id=version.id,scenario="base",period="2027E",metric="np",value=0,unit="亿",currency="CNY",basis="assumption")
        db.add(forecast);db.commit();vid=version.id;forecast_id=forecast.id
    response = post(client,f"/api/v1/versions/{vid}/actuals",{"metric":"np","period":"2027E","basis":"assumption","value":"1.1","forecast_id":str(forecast_id)})
    assert response.status_code == 201
    assert response.json()["rate"] is None
    assert response.json()["difference"] == "1.1"
    with SessionLocal() as db:
        forecast=Forecast(version_id=vid, scenario="base", period="2027E", metric="revenue", value=100, unit="亿", currency="CNY", basis="assumption")
        db.add(forecast);db.commit();revenue_id=forecast.id
    positive = post(client, f"/api/v1/versions/{vid}/actuals", {"metric":"revenue","period":"2027E","basis":"assumption","value":"110","forecast_id":str(revenue_id)})
    assert positive.status_code == 201 and positive.json()["difference"] == "10" and positive.json()["rate"] == "0.1"
    mismatch = post(client, f"/api/v1/versions/{vid}/actuals", {"metric":"revenue","period":"2027E","basis":"disclosed","value":"110","forecast_id":str(revenue_id)})
    assert mismatch.status_code == 422


def test_t26_draft_cannot_publish(client):
    with SessionLocal() as db:
        sec = db.scalar(select(Security).where(Security.code=="00116"))
        version = ResearchVersion(security_id=sec.id,number=1,kind="initial",as_of=date(2026,12,12),status="needs_data",inputs={"agent_draft":{}},model_version="evidence-draft-v1",skill_hash="a"*64,content_hash="c"*64,summary={"qualified":False})
        db.add(version);db.commit();vid=version.id
    response = post(client,f"/api/v1/versions/{vid}/review",{"action":"approve","reason":"测试","expected_revision":1})
    assert response.status_code == 409
