"""B01/B02 finance lineage and comparison acceptance on isolated databases."""
import copy
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import ActualRecord, Fact, Forecast, ResearchFact, ResearchVersion
from app.services.finance_service import compile_selected_facts
from app.services.jsonutil import hash_json
from tests.conftest import post
from tests.test_phase1_snapshots import make_published, valid_summary
from tests.test_recheck_1214 import hist_fact


def create_source(client, security_id):
    response = post(client, "/api/v1/finance/sources", {"security_id": str(security_id),
        "url": "https://example.com/annual-report-2025.pdf", "title": "2025 年报",
        "locator": "第 18 页合并利润表营业收入行", "raw_excerpt": "营业收入：按披露单位列示",
        "published_at": "2026-03-31"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def fact_payload(security_id, source_id, **overrides):
    payload = {"security_id": str(security_id), "metric_code": "revenue", "definition_version": 1,
        "period_start": "2025-01-01", "period_end": "2025-12-31", "period_label": "2025A",
        "basis": "disclosed", "value": "1", "unit": "元", "currency": "CNY", "original_currency": "CNY",
        "source_id": source_id, "disclosed_at": "2026-03-31T10:00:00+08:00", "known_at": "2026-03-31T10:05:00+08:00"}
    payload.update(overrides)
    return payload


def create_fact(client, security_id, source_id, **overrides):
    response = post(client, "/api/v1/finance/facts", fact_payload(security_id, source_id, **overrides))
    assert response.status_code == 201, response.text
    return response.json()


def test_b01_equivalent_units_revision_trace_and_frozen_version(client):
    version_id, security_id = make_published(summary=valid_summary())
    source_id = create_source(client, security_id)
    yuan = create_fact(client, security_id, source_id, value="1", unit="元")
    wan = create_fact(client, security_id, source_id, value="0.0001", unit="万元")
    yi = create_fact(client, security_id, source_id, value="0.00000001", unit="亿元")
    assert float(yuan["normalized_value"]) == pytest.approx(1)
    assert float(wan["normalized_value"]) == pytest.approx(1)
    assert float(yi["normalized_value"]) == pytest.approx(1)
    assert {row["normalized_unit"] for row in (yuan, wan, yi)} == {"元"}

    wrong_currency = post(client, "/api/v1/finance/facts", fact_payload(security_id, source_id, original_currency="USD"))
    assert wrong_currency.status_code == 422 and wrong_currency.json()["detail"]["code"] == "currency_mismatch"

    correction = create_fact(client, security_id, source_id, value="2", unit="元", supersedes_fact_id=yuan["id"],
        disclosed_at="2026-04-15T10:00:00+08:00", known_at="2026-04-15T10:05:00+08:00")
    assert correction["revision"] == 2 and correction["supersedes_fact_id"] == yuan["id"]
    with SessionLocal() as db:
        cfg = {"deep": {"hist": {"year": "2025A", "revenue": 0}}}
        selected = compile_selected_facts(db, security_id, [{"fact_id": yuan["id"], "field_path": "deep.hist.revenue"}], cfg, date(2026, 4, 1))
        assert cfg["deep"]["hist"]["revenue"] == pytest.approx(0.00000001)
        assert selected[0]["fact_id"] == yuan["id"] and selected[0]["converted_unit"] == "亿元人民币"
        with pytest.raises(ValueError, match="fact_revision_not_current"):
            compile_selected_facts(db, security_id, [{"fact_id": yuan["id"], "field_path": "deep.hist.revenue"}], cfg, date(2026, 12, 13))
        latest_cfg = {"deep": {"hist": {"year": "2025A", "revenue": 0}}}
        compile_selected_facts(db, security_id, [{"fact_id": correction["id"], "field_path": "deep.hist.revenue"}], latest_cfg, date(2026, 12, 13))
        assert latest_cfg["deep"]["hist"]["revenue"] == pytest.approx(0.00000002)
        with pytest.raises(ValueError, match="fact_outside_research_cutoff"):
            compile_selected_facts(db, security_id, [{"fact_id": correction["id"], "field_path": "deep.hist.revenue"}], cfg, date(2026, 4, 1))
        with pytest.raises(ValueError, match="fact_period_or_metric_mismatch"):
            compile_selected_facts(db, security_id, [{"fact_id": yuan["id"], "field_path": "deep.hist.np"}], cfg, date(2026, 12, 13))
    # A published version is frozen: the ordinary link call must refuse, and nothing
    # in its link set or inputs may move.
    with SessionLocal() as db:
        version = db.get(ResearchVersion, version_id)
        inputs_before = copy.deepcopy(version.inputs)
        links_before = db.scalar(select(func.count()).select_from(ResearchFact))
        content_before = version.content_hash
    refused = post(client, f"/api/v1/finance/versions/{version_id}/facts", {"fact_id": yuan["id"],
        "field_path": "deep.hist.rev", "role": "input", "converted_value": "999", "converted_unit": "亿元人民币"})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "research_version_immutable"
    with SessionLocal() as db:
        version = db.get(ResearchVersion, version_id)
        assert db.scalar(select(func.count()).select_from(ResearchFact)) == links_before
        assert version.inputs == inputs_before and version.content_hash == content_before
        input_hash = hash_json(version.inputs)
    rejected = post(client, f"/api/v1/finance/versions/{version_id}/facts/backfill", {"fact_id": yuan["id"],
        "field_path": "deep.hist.revenue", "role": "input", "review_reason": "数值不解释冻结输入必须拒绝", "expected_input_hash": input_hash})
    assert rejected.status_code == 422 and rejected.json()["detail"]["code"] in {"fact_revision_not_current", "fact_frozen_value_mismatch", "fact_period_or_metric_mismatch"}
    matching = hist_fact(client, version_id, security_id, source_id, supersedes_fact_id=correction["id"],
        disclosed_at="2026-05-01T10:00:00+08:00", known_at="2026-05-01T10:05:00+08:00")
    backfilled = post(client, f"/api/v1/finance/versions/{version_id}/facts/backfill", {"fact_id": matching["id"],
        "field_path": "deep.hist.revenue", "role": "input", "review_reason": "补录与冻结值一致的年报营业收入", "expected_input_hash": input_hash})
    assert backfilled.status_code == 201, backfilled.text
    with SessionLocal() as db:
        hist_revenue = db.get(ResearchVersion, version_id).inputs["deep"]["hist"]["revenue"]
    assert float(backfilled.json()["converted_value"]) == pytest.approx(hist_revenue)
    stale = post(client, f"/api/v1/finance/versions/{version_id}/facts/backfill", {"fact_id": matching["id"],
        "field_path": "deep.hist.revenue", "role": "input", "review_reason": "哈希不一致应拒绝", "expected_input_hash": "0" * 64})
    assert stale.status_code == 422 and stale.json()["detail"]["code"] == "backfill_input_hash_mismatch"
    bundle = client.get(f"/api/v1/finance/versions/{version_id}").json()
    assert bundle["research_facts"][0]["fact"]["id"] == matching["id"]
    assert bundle["research_facts"][0]["fact"]["revision"] == 3

    before = client.get("/api/v1/finance/facts/available", params={"security_id": str(security_id),
        "metric_code": "revenue", "period_end": "2025-12-31", "as_of": "2026-04-01T00:00:00+08:00"}).json()["fact"]
    after = client.get("/api/v1/finance/facts/available", params={"security_id": str(security_id),
        "metric_code": "revenue", "period_end": "2025-12-31", "as_of": "2026-04-16T00:00:00+08:00"}).json()["fact"]
    assert float(before["normalized_value"]) == pytest.approx(1) and before["revision"] == 1
    assert after["id"] == correction["id"] and float(after["normalized_value"]) == pytest.approx(2)
    trace = client.get(f"/api/v1/finance/facts/{wan['id']}/trace").json()
    assert trace["original_value"] == "0.0001" and trace["original_unit"] == "万元"
    assert trace["trace"]["locator"] == "第 18 页合并利润表营业收入行" and trace["trace"]["raw_excerpt"]
    dictionary = client.get("/api/v1/finance/metrics", params={"q": "收入"}).json()
    assert any(row["metric_code"] == "revenue" and row["calculation_rule_version"] for row in dictionary["metrics"])


def test_b02_explicit_forecast_actual_zero_base_guards_and_idempotent_repair(client):
    version_id, security_id = make_published(summary=valid_summary())
    source_id = create_source(client, security_id)
    actual = create_fact(client, security_id, source_id, value="110", unit="元")
    forecasts = {}
    with SessionLocal() as db:
        version = db.get(ResearchVersion, version_id)
        original_summary = copy.deepcopy(version.summary)
        for scenario, value in (("base", 100), ("bull", 120), ("zero", 0)):
            row = Forecast(version_id=version.id, scenario=scenario, period="2025E", metric="revenue",
                value=Decimal(value), unit="元", currency="CNY", basis="disclosed")
            db.add(row)
            db.flush()
            forecasts[scenario] = row.id
        pending = Fact(security_id=version.security_id, metric="legacy_unknown", period_label="2025A",
            basis="disclosed", value=Decimal("5"), original_value="5", unit="见输入", currency="CNY",
            verification_status="pending", evidence_type="legacy")
        db.add(pending)
        db.commit()
        pending_id = pending.id

    first = post(client, "/api/v1/finance/actuals/compare", {"version_id": str(version_id),
        "forecast_id": str(forecasts["base"]), "fact_id": actual["id"]})
    assert first.status_code == 200 and first.json()["created"] is True
    assert float(first.json()["difference"]) == pytest.approx(10) and float(first.json()["rate"]) == pytest.approx(0.10)
    duplicate = post(client, "/api/v1/finance/actuals/compare", {"version_id": str(version_id),
        "forecast_id": str(forecasts["base"]), "fact_id": actual["id"]})
    assert duplicate.json()["created"] is False and duplicate.json()["id"] == first.json()["id"]
    bull = post(client, "/api/v1/finance/actuals/compare", {"version_id": str(version_id),
        "forecast_id": str(forecasts["bull"]), "fact_id": actual["id"]})
    zero = post(client, "/api/v1/finance/actuals/compare", {"version_id": str(version_id),
        "forecast_id": str(forecasts["zero"]), "fact_id": actual["id"]})
    assert float(bull.json()["difference"]) == pytest.approx(-10) and bull.json()["scenario"] == "bull"
    assert float(zero.json()["difference"]) == pytest.approx(110) and zero.json()["rate"] is None

    invalid = {}
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(ActualRecord)) == 3
        assert db.get(ResearchVersion, version_id).summary == original_summary
        for name, changes in (("basis", {"basis": "consolidated"}), ("currency", {"currency": "HKD"}),
                              ("period", {"period": "2024E"}), ("unit", {"unit": "万股"})):
            row = Forecast(version_id=version.id, scenario=name, period="2025E", metric="revenue",
                value=Decimal("100"), unit="元", currency="CNY", basis="disclosed")
            for key, value in changes.items():
                setattr(row, key, value)
            db.add(row)
            db.flush()
            invalid[name] = row.id
        db.commit()
    for name, forecast_id in invalid.items():
        response = post(client, "/api/v1/finance/actuals/compare", {"version_id": str(version_id),
            "forecast_id": str(forecast_id), "fact_id": actual["id"]})
        assert response.status_code == 422, (name, response.text)
        assert response.json()["detail"]["code"] == f"comparison_{name}_mismatch"
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(ActualRecord)) == 3

    candidates = post(client, "/api/v1/finance/legacy/candidates", {"security_id": str(security_id), "period_label": "2025A"}).json()
    assert candidates["counts"] == {"verified": 1, "pending": 1, "conflict": 0}
    # P0-03: only the field the metric actually compiles to may be submitted; the old
    # guessed alias stays a read-only candidate instead of producing a trace link.
    rejected_path = post(client, "/api/v1/finance/legacy/repair", {"version_id": str(version_id),
        "period_label": "2025A", "links": [{"fact_id": actual["id"], "field_path": "deep.hist.rev", "role": "actual"}]})
    assert rejected_path.status_code == 422 and rejected_path.json()["detail"]["code"] == "legacy_field_not_compilable"
    candidate_row = next(item for item in candidates["candidates"] if item["fact_id"] == actual["id"])
    assert candidate_row["target_field_path"] == "deep.hist.revenue"
    link = {"fact_id": actual["id"], "field_path": candidate_row["target_field_path"], "role": "actual"}
    repair = post(client, "/api/v1/finance/legacy/repair", {"version_id": str(version_id), "period_label": "2025A", "links": [link]})
    repeat = post(client, "/api/v1/finance/legacy/repair", {"version_id": str(version_id), "period_label": "2025A", "links": [link]})
    assert repair.json()["created_count"] == 1 and repeat.json()["created_count"] == 0 and repeat.json()["deduplicated"] is True
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(ResearchFact)) == 1
        conflict_source = db.get(Fact, actual["id"]).source_id
        for value in (200, 300):
            db.add(Fact(security_id=security_id, metric="net_profit", period_start=date(2025, 1, 1), period_end=date(2025, 12, 31),
                period_label="2025A", basis="disclosed", value=Decimal(value), original_value=str(value), unit="元", currency="CNY",
                normalized_value=Decimal(value), normalized_unit="元", verification_status="verified", source_id=conflict_source,
                disclosed_at=datetime(2026, 3, 31, tzinfo=timezone.utc), known_at=datetime(2026, 3, 31, tzinfo=timezone.utc), revision=1))
        db.commit()
    conflicts = post(client, "/api/v1/finance/legacy/candidates", {"security_id": str(security_id), "period_label": "2025A"}).json()
    assert conflicts["counts"]["conflict"] == 2 and conflicts["counts"]["pending"] == 1
    rejected = post(client, "/api/v1/finance/legacy/repair", {"version_id": str(version_id), "period_label": "2025A",
        "links": [{"fact_id": str(pending_id), "field_path": "deep.hist.rev", "role": "input"}]})
    assert rejected.status_code == 422 and rejected.json()["detail"]["code"] == "legacy_fact_not_verified"
