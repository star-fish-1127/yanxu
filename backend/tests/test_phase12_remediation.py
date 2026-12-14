"""Independent-review remediation: A03/A06/A07/A08/B01/B02 as executable assertions.

Every test here is a counterexample from evidence/phase12-independent/check.py or
duplicate.py turned into a regression guard.
"""
import copy
import csv
import io
import json
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Fact, Forecast, Job, Quote, ResearchFact, ResearchVersion, ValuationSnapshot
from app.services.agent_service import DoubaoAgent
from app.services.finance_service import compile_selected_facts
from app.services.jsonutil import hash_json
from app.services import snapshot_service as svc
from app.services.thresholds import resolve_thresholds
from app.worker import claim_next, process_job
from tests.conftest import post
from tests.test_phase1_recheck_fixes import approve, send
from tests.test_phase1_snapshots import AS_OF, make_published, valid_summary
from tests.test_round2_controls import BASE_CFG


def create_source(client, security_id, published_at="2026-03-31", title="年度报告"):
    response = post(client, "/api/v1/finance/sources", {"security_id": str(security_id),
        "url": f"https://example.com/{uuid.uuid4()}.pdf", "title": title, "locator": "第 18 页合并利润表",
        "raw_excerpt": "营业收入与净利润按披露单位列示", "published_at": published_at})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def fact_body(security_id, source_id, **overrides):
    body = {"security_id": str(security_id), "metric_code": "revenue", "definition_version": 1,
        "period_start": "2024-01-01", "period_end": "2024-12-31", "period_label": "2024A",
        "basis": "disclosed", "value": "1", "unit": "元", "currency": "CNY", "original_currency": "CNY",
        "source_id": source_id, "disclosed_at": "2026-03-31T10:00:00+08:00", "known_at": "2026-03-31T10:05:00+08:00"}
    body.update(overrides)
    return body


def test_b01_fact_dates_period_metric_and_source_must_agree(client):
    _, security_id = make_published(summary=valid_summary())
    source_id = create_source(client, security_id)
    # check.py: source published 2026-03-31, period 2024, label 2025A -> was accepted as verified.
    label_conflict = post(client, "/api/v1/finance/facts", fact_body(security_id, source_id, period_label="2025A"))
    assert label_conflict.status_code == 422 and label_conflict.json()["detail"]["code"] == "fact_period_label_mismatch"
    source_conflict = post(client, "/api/v1/finance/facts", fact_body(security_id, source_id,
        disclosed_at="2025-01-01T10:00:00+08:00", known_at="2025-01-01T10:05:00+08:00"))
    assert source_conflict.status_code == 422 and source_conflict.json()["detail"]["code"] == "fact_source_date_mismatch"
    early = post(client, "/api/v1/finance/facts", fact_body(security_id, source_id,
        disclosed_at="2024-06-01T10:00:00+08:00", known_at="2024-06-01T10:05:00+08:00"))
    assert early.status_code == 422 and early.json()["detail"]["code"] == "fact_disclosed_before_period_end"
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Fact)) == 0

    good = post(client, "/api/v1/finance/facts", fact_body(security_id, source_id, value="5", unit="亿元"))
    assert good.status_code == 201 and good.json()["verification_status"] == "verified"
    with SessionLocal() as db:
        cfg = {"deep": {"hist": {"year": "2025A", "revenue": 0}}}
        with pytest.raises(ValueError, match="fact_period_or_metric_mismatch"):
            compile_selected_facts(db, security_id, [{"fact_id": good.json()["id"], "field_path": "deep.hist.revenue"}], cfg, date(2025, 12, 31))
        # The same fact is valid research input once the label matches its own report.
        compile_selected_facts(db, security_id, [{"fact_id": good.json()["id"], "field_path": "deep.hist.revenue"}],
                               {"deep": {"hist": {"year": "2024A", "revenue": 0}}}, date(2026, 12, 13))
        assert db.scalar(select(func.count()).select_from(Fact)) == 1


def test_b01_published_version_rejects_append_and_audits_backfill(client):
    version_id, security_id = make_published(summary=valid_summary())
    source_id = create_source(client, security_id)
    with SessionLocal() as db:
        version = db.get(ResearchVersion, version_id)
        inputs_hash = hash_json(version.inputs)
        content_hash = version.content_hash
        links = db.scalar(select(func.count()).select_from(ResearchFact))
    late = post(client, "/api/v1/finance/facts", fact_body(security_id, source_id,
        period_start="2027-01-01", period_end="2027-12-31", period_label="2027A", value="999", unit="亿元",
        disclosed_at="2028-03-01T09:00:00+08:00", known_at="2028-03-01T10:00:00+08:00"))
    assert late.status_code == 201, late.text
    ordinary = post(client, f"/api/v1/finance/versions/{version_id}/facts", {"fact_id": late.json()["id"],
        "field_path": "deep.hist.np", "role": "input", "converted_value": "999"})
    assert ordinary.status_code == 409 and ordinary.json()["detail"]["code"] == "research_version_immutable"
    guarded = post(client, f"/api/v1/finance/versions/{version_id}/facts/backfill", {"fact_id": late.json()["id"],
        "field_path": "deep.hist.np", "role": "input", "review_reason": "越界补录必须拒绝", "expected_input_hash": inputs_hash})
    assert guarded.status_code == 422 and guarded.json()["detail"]["code"] == "fact_outside_research_cutoff"
    with SessionLocal() as db:
        version = db.get(ResearchVersion, version_id)
        assert db.scalar(select(func.count()).select_from(ResearchFact)) == links
        assert hash_json(version.inputs) == inputs_hash and version.content_hash == content_hash

    timely = post(client, "/api/v1/finance/facts", fact_body(security_id, source_id, value="5", unit="亿元"))
    assert timely.status_code == 201
    mismatched = post(client, f"/api/v1/finance/versions/{version_id}/facts/backfill", {"fact_id": timely.json()["id"],
        "field_path": "deep.hist.revenue", "role": "input", "review_reason": "错期错值补录必须拒绝", "expected_input_hash": inputs_hash})
    assert mismatched.status_code == 422
    with SessionLocal() as db:
        hist = db.get(ResearchVersion, version_id).inputs["deep"]["hist"]
    start, end = {"2024A": ("2024-01-01", "2024-12-31"), "2025A": ("2025-01-01", "2025-12-31")}[hist["year"]]
    matching = post(client, "/api/v1/finance/facts", fact_body(security_id, source_id, period_start=start,
        period_end=end, period_label=hist["year"], value=str(hist["revenue"]), unit="亿元"))
    assert matching.status_code == 201
    audited = post(client, f"/api/v1/finance/versions/{version_id}/facts/backfill", {"fact_id": matching.json()["id"],
        "field_path": "deep.hist.revenue", "role": "input", "review_reason": "补录同期间同冻结值的来源", "expected_input_hash": inputs_hash})
    assert audited.status_code == 201, audited.text
    assert float(audited.json()["converted_value"]) == pytest.approx(hist["revenue"]) and audited.json()["audit_id"]
    assert float(post(client, f"/api/v1/finance/versions/{version_id}/facts/backfill", {"fact_id": matching.json()["id"],
        "field_path": "deep.hist.revenue", "role": "input", "review_reason": "重复补录应幂等", "expected_input_hash": inputs_hash}).json()["converted_value"]) == pytest.approx(hist["revenue"])
    with SessionLocal() as db:
        assert hash_json(db.get(ResearchVersion, version_id).inputs) == inputs_hash


def test_a03_a07_equivalent_resubmission_reuses_job_snapshot_and_quote(client):
    version_id, security_id = make_published(summary=valid_summary())
    first = send(client, version_id, security_id, price="24.00", quoted_at="2026-12-13T09:30:00+08:00")
    assert first.status_code == 202, first.text
    process_job(*claim_next())
    with SessionLocal() as db:
        snapshot = db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.job_id == uuid.UUID(first.json()["job_id"])))
        assert snapshot is not None and snapshot.state == "pending_review"
        snapshot_id = snapshot.id
    assert approve(client, snapshot_id).status_code == 200
    with SessionLocal() as db:
        hash_before = db.get(ValuationSnapshot, snapshot_id).input_hash
    # duplicate.py: same economic request expressed as 24.0 and 01:30Z used to create a
    # second job, collide on the snapshot key and mark the shared quote failed.
    second = send(client, version_id, security_id, price="24.0", quoted_at="2026-12-13T01:30:00+00:00")
    assert second.status_code == 202, second.text
    assert second.json()["deduplicated"] is True and second.json()["job_id"] == first.json()["job_id"]
    process_job(*claim_next()) if claim_next() else None
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Job).where(Job.kind == "market_snapshot")) == 1
        assert db.scalar(select(func.count()).select_from(Quote)) == 1
        assert db.scalar(select(func.count()).select_from(ValuationSnapshot)) == 1
        quote = db.scalar(select(Quote))
        assert quote.source_status == "linked"
        assert db.get(ValuationSnapshot, snapshot_id).state == "effective"
        assert db.get(ValuationSnapshot, snapshot_id).input_hash == hash_before
    current = client.get(f"/api/v1/securities/{security_id}/current").json()
    assert current["current_is_valid"] is True


def test_a06_a07_unknown_threshold_blocks_snapshot_without_tainting_quote(client):
    unknown_cfg = copy.deepcopy(BASE_CFG)
    unknown_cfg["deep"].get("holding", {}).pop("target_irr", None)
    unknown_cfg["deep"].pop("margin_required", None)
    legacy_summary = {"model": "income", "price": 26.4, "anchor": 27.745116, "qualified": False, "risk_blocked": True,
                      "entry_gate": {"items": []}, "lights": []}
    version_id, security_id = make_published(cfg=unknown_cfg, summary=legacy_summary)
    with SessionLocal() as db:
        assert resolve_thresholds(db.get(ResearchVersion, version_id))["unknown"] == ["target_return", "margin_required"]
    response = send(client, version_id, security_id, goal="0.02", margin="0.01")
    assert response.status_code == 202, response.text
    process_job(*claim_next())
    with SessionLocal() as db:
        job = db.get(Job, uuid.UUID(response.json()["job_id"]))
        assert job.state == "failed" and job.error_code == "threshold_unknown", job.error_message
        assert db.scalar(select(func.count()).select_from(ValuationSnapshot)) == 0
        quote = db.get(Quote, job.request["quote_id"])
        # A failed attempt must not turn the shared quote into a failed source.
        assert quote.source_status == "linked"


def test_a06_only_frozen_inputs_still_supply_verified_thresholds(client):
    frozen_cfg = copy.deepcopy(BASE_CFG)
    frozen_cfg["deep"]["holding"]["target_irr"] = 0.10
    frozen_cfg["deep"]["margin_required"] = 0.20
    legacy_summary = {"model": "income", "price": 26.4, "anchor": 27.745116, "qualified": False, "risk_blocked": True,
                      "entry_gate": {"items": []}, "lights": []}
    version_id, security_id = make_published(cfg=frozen_cfg, summary=legacy_summary)
    rejected = send(client, version_id, security_id, goal="0.02", margin="0.01")
    assert rejected.status_code == 422 and rejected.json()["detail"]["code"] == "snapshot_threshold_immutable"
    response = send(client, version_id, security_id, goal="0.10", margin="0.20")
    assert response.status_code == 202, response.text
    process_job(*claim_next())
    with SessionLocal() as db:
        row = db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.job_id == uuid.UUID(response.json()["job_id"])))
        assert row is not None, db.get(Job, uuid.UUID(response.json()["job_id"])).error_message
        # Form parameters (2%/1%) never replace the published version's frozen 10%/20%.
        assert row.summary["target_return"] == pytest.approx(0.10)
        assert row.summary["margin_required"] == pytest.approx(0.20)
        assert row.summary["threshold_sources"] == {"target_return": "frozen_inputs", "margin_required": "frozen_inputs"}
    detail = client.get(f"/api/v1/versions/{version_id}").json()["summary"]
    assert detail["target_return"] == pytest.approx(0.10)
    assert detail["threshold_sources"] == {"target_return": "frozen_inputs", "margin_required": "frozen_inputs"}


def test_b02_worker_forecasts_compare_against_real_period(client, monkeypatch):
    frozen = json.loads((get_settings().investment_root / "investment-app/var/versions/157b23f4-4a55-46bf-ab24-dfc426372003/保利物业输入.json").read_text(encoding="utf-8"))

    def frozen_agent(self, job_dir, request, run_id, cancelled_file):
        return {"draft": {"ticker": "06049.HK", "as_of": AS_OF.isoformat(), "model": "income",
            "analysis": "预测实际复盘隔离验收；冻结输入，不冒充外部 CLI", "sources": [], "facts": [],
            "assumptions": [], "gaps": [], "input_config": copy.deepcopy(frozen)}}

    monkeypatch.setattr(DoubaoAgent, "run_research", frozen_agent)
    security = client.get("/api/v1/securities", params={"q": "06049"}).json()["candidates"][0]
    created = post(client, "/api/v1/jobs", {"security_id": security["id"], "kind": "initial", "as_of": AS_OF.isoformat(),
        "engine": "doubao", "model": "income", "focus": "B02 预测实际复盘", "target_return": "0.10", "margin_required": "0.20"},
        headers={"Idempotency-Key": "remediation-b02-initial-0001"})
    assert created.status_code == 202, created.text
    process_job(*claim_next())
    with SessionLocal() as db:
        job = db.get(Job, uuid.UUID(created.json()["job_id"]))
        assert job.state == "pending_review", job.error_message
        version_id = job.version_id
        scenarios_by_year = {}
        for year in (2027, 2028):
            scenarios = db.scalars(select(Forecast).where(Forecast.version_id == version_id, Forecast.metric == "rev",
                Forecast.period == f"{year}E").order_by(Forecast.scenario)).all()
            assert {row.scenario for row in scenarios} == {"base", "bear", "bull"}
            expected_keys = {f"{year}E", "bear27", "bull27"} if year == 2027 else {f"{year}E", "bear", "bull"}
            assert {row.source_key for row in scenarios} == expected_keys
            assert all(row.period_status == "resolved" for row in scenarios)
            scenarios_by_year[year] = scenarios
    compared = set()
    actual_by_year = {}
    for year, scenarios in scenarios_by_year.items():
        source_id = create_source(client, security["id"], published_at=f"{year + 1}-03-01", title=f"{year} 年报")
        actual = post(client, "/api/v1/finance/facts", fact_body(security["id"], source_id, value="110", unit="亿元",
            period_start=f"{year}-01-01", period_end=f"{year}-12-31", period_label=f"{year}A",
            disclosed_at=f"{year + 1}-03-01T09:00:00+08:00", known_at=f"{year + 1}-03-01T10:00:00+08:00"))
        assert actual.status_code == 201, actual.text
        actual_by_year[year] = actual.json()
        for row in scenarios:
            response = post(client, "/api/v1/finance/actuals/compare", {"version_id": str(version_id),
                "forecast_id": str(row.id), "fact_id": actual.json()["id"]})
            assert response.status_code == 200, (row.scenario, response.text)
            body = response.json()
            assert body["comparison_status"] == "compared" and body["scenario"] == row.scenario
            assert float(body["rate"]) == pytest.approx((110 - float(row.value)) / abs(float(row.value)), rel=1e-6)
            compared.add((year, row.scenario))
        # Compatibility endpoint: explicit id computes that scenario; without id it
        # archives only and must never borrow another scenario.
        selected = next(row for row in scenarios if row.scenario == "bull")
        explicit = post(client, f"/api/v1/versions/{version_id}/actuals", {"metric": "rev", "period": f"{year}E",
            "basis": selected.basis, "value": 110, "forecast_id": str(selected.id)})
        assert explicit.status_code == 201 and explicit.json()["scenario"] == "bull"
        archive_only = post(client, f"/api/v1/versions/{version_id}/actuals", {"metric": "rev", "period": f"{year}E",
            "basis": selected.basis, "value": 110})
        assert archive_only.status_code == 201 and archive_only.json()["comparison_status"] == "archived_unmatched"
        assert archive_only.json()["difference"] is None and archive_only.json()["scenario"] is None
    assert compared == {(year, scenario) for year in (2027, 2028) for scenario in ("base", "bear", "bull")}

    with SessionLocal() as db:
        ambiguous = Forecast(version_id=version_id, scenario="bear", period="bear", metric="rev", value=Decimal("90"),
            unit="CNY 100m", currency="CNY", basis="disclosed", period_status="legacy")
        derived = Forecast(version_id=version_id, scenario="bear", period="bear27", metric="rev", value=Decimal("90"),
            unit="CNY 100m", currency="CNY", basis="disclosed")
        db.add_all([ambiguous, derived])
        db.commit()
        ambiguous_id, derived_id = ambiguous.id, derived.id
    pending = post(client, "/api/v1/finance/actuals/compare", {"version_id": str(version_id),
        "forecast_id": str(ambiguous_id), "fact_id": actual_by_year[2027]["id"]})
    assert pending.status_code == 422 and pending.json()["detail"]["code"] == "comparison_period_pending_review"
    legacy_ok = post(client, "/api/v1/finance/actuals/compare", {"version_id": str(version_id),
        "forecast_id": str(derived_id), "fact_id": actual_by_year[2027]["id"]})
    assert legacy_ok.status_code == 200, legacy_ok.text


def test_a08_expired_snapshot_cannot_pass_current_filters(client, monkeypatch):
    version_id, security_id = make_published(summary=valid_summary())
    snapshot_id = post(client, "/api/v1/jobs", {"security_id": str(security_id), "kind": "market_snapshot",
        "as_of": AS_OF.isoformat(), "engine": None, "model": "auto", "focus": "A08 跨日",
        "target_return": "0.10", "margin_required": "0.20", "base_version_id": str(version_id),
        "quote": {"price": "24.00", "quoted_at": "2026-12-13T09:30:00+08:00",
                  "source_url": "https://aka.doubaocdn.com/l/3yTZmAKQaU", "source_title": "A08 隔离报价"}},
        headers={"Idempotency-Key": "remediation-a08-0001"})
    assert snapshot_id.status_code == 202, snapshot_id.text
    process_job(*claim_next())
    with SessionLocal() as db:
        row = db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.job_id == uuid.UUID(snapshot_id.json()["job_id"])))
        snapshot_pk = row.id
    assert approve(client, snapshot_pk).status_code == 200
    # price_to_line is the rule this snapshot actually satisfies; it must hit the
    # filter today and drop out once the evaluation day has passed.
    active = client.get("/api/v1/pool?price_to_line=true").json()
    assert active["count"] == 1
    current = client.get(f"/api/v1/securities/{security_id}/current").json()
    assert current["current_is_valid"] is True and current["current"]["price_to_line"] is True
    monkeypatch.setattr(svc, "hong_kong_today", lambda: AS_OF.replace(day=14))
    expired_pool = client.get("/api/v1/pool?price_to_line=true").json()
    assert expired_pool["count"] == 0
    for flag in ("return_pass", "margin_pass", "fundamental_pass", "evidence_pass"):
        assert client.get(f"/api/v1/pool?{flag}=true").json()["count"] == 0
    stock = next(row for row in client.get("/api/v1/pool").json()["stocks"] if row["id"] == str(version_id))
    expired_current = client.get(f"/api/v1/securities/{security_id}/current").json()
    assert expired_current["current_is_valid"] is False and expired_current["current_unavailable_reason"]
    assert all(expired_current["current"][flag] is None for flag in
               ("price_to_line", "return_pass", "margin_pass", "fundamental_pass", "evidence_pass"))
    # Historical pass survives in published_summary; current flags turn unknown, not pass.
    assert stock["price_to_line"] is None and stock["margin_pass"] is None
    assert stock["published_summary"]["price_to_line"] is True
    assert stock["current_is_valid"] is False and stock["current_unavailable_reason"]
    signals = client.get("/api/v1/signals").json()["signals"]
    assert {row["result"] for row in signals} == {"blocked"}
    csv_row = next(csv.DictReader(io.StringIO(client.get("/api/v1/pool/export.csv").content.decode("utf-8-sig"))))
    assert csv_row["margin_pass"] == "" and csv_row["current_is_valid"] == "False"
    assert csv_row["current_unavailable_reason"] and csv_row["blocking_reasons"]
