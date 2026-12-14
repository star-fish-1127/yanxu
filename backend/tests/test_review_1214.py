"""Counterexamples from evidence/review-1214-acceptance, kept as executable assertions.

P0-03 (B01): only the model field that the metric actually compiles to may be submitted,
the role/field combination is gated for every role, and the model-side number is always
recomputed on the server instead of trusted from the client.

P0-04 (B02): the standardized comparison and the compatibility archive are distinguishable
by unit, currency and canonical reading; a legacy row whose unit cannot be recovered is
explicitly marked pending review instead of silently sharing one unitless column.
"""
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import ActualRecord, Forecast, ResearchFact, ResearchVersion
from app.services.jsonutil import hash_json
from tests.conftest import post
from tests.test_phase12_remediation import create_source
from tests.test_phase1_snapshots import make_published, valid_summary
from tests.test_recheck_1214 import hist_fact


def test_b01_candidates_expose_compilable_field_and_repair_gate_every_role(client):
    version_id, security_id = make_published(summary=valid_summary())
    source_id = create_source(client, security_id)
    good = hist_fact(client, version_id, security_id, source_id)
    with SessionLocal() as db:
        inputs = db.get(ResearchVersion, version_id).inputs

    candidates = post(client, "/api/v1/finance/legacy/candidates",
        {"security_id": str(security_id), "period_label": good["period_label"]}).json()
    row = next(item for item in candidates["candidates"] if item["fact_id"] == good["id"])
    assert row["status"] == "verified" and row["target_field_path"] == "deep.hist.revenue"

    repair_url = "/api/v1/finance/legacy/repair"
    body = lambda path, role: {"version_id": str(version_id), "period_label": good["period_label"],
        "links": [{"fact_id": good["id"], "field_path": path, "role": role, "converted_value": "999"}]}
    # The page used to submit legacy.<metric>; that path can never become lineage evidence.
    guessed = post(client, repair_url, body("legacy.revenue", "input"))
    assert guessed.status_code == 422 and guessed.json()["detail"]["code"] == "legacy_field_not_compilable"
    # A mislabelled role must not bypass the metric/field gate either.
    wrong_role = post(client, repair_url, body("deep.hist.np", "actual"))
    assert wrong_role.status_code == 422 and wrong_role.json()["detail"]["code"] == "legacy_field_not_compilable"
    assumption = post(client, repair_url, body("deep.hist.revenue", "assumption"))
    assert assumption.status_code == 422 and assumption.json()["detail"]["code"] == "fact_role_field_not_allowed"
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(ResearchFact)) == 0

    # A hand-typed converted_value is ignored: the server recomputes the frozen reading.
    first = post(client, repair_url, body("deep.hist.revenue", "input"))
    assert first.status_code == 200 and first.json()["created_count"] == 1, first.text
    repeat = post(client, repair_url, body("deep.hist.revenue", "input"))
    assert repeat.json()["created_count"] == 0 and repeat.json()["deduplicated"] is True
    with SessionLocal() as db:
        links = db.scalars(select(ResearchFact)).all()
        assert len(links) == 1
        assert Decimal(str(links[0].converted_value)) == Decimal(str(inputs["deep"]["hist"]["revenue"]))
        assert links[0].converted_unit == "亿元人民币" and links[0].conversion["server_recomputed"] is True
        input_hash = hash_json(inputs)
    stale = post(client, f"/api/v1/finance/versions/{version_id}/facts/backfill", {"fact_id": good["id"],
        "field_path": "deep.hist.revenue", "role": "assumption", "review_reason": "假设角色不可用于追溯",
        "expected_input_hash": input_hash, "converted_value": "999"})
    assert stale.status_code == 422 and stale.json()["detail"]["code"] == "fact_role_field_not_allowed"


def test_b02_two_review_entries_share_units_and_flag_legacy_archive(client):
    version_id, security_id = make_published(summary=valid_summary())
    source_id = create_source(client, security_id)
    good = hist_fact(client, version_id, security_id, source_id)
    with SessionLocal() as db:
        bull = Forecast(version_id=version_id, metric="rev", period="2025E", scenario="bull",
            value=Decimal("180"), unit="CNY 100m", currency="CNY", basis="disclosed")
        db.add(bull)
        db.commit()
        bull_id = bull.id

    standard = post(client, "/api/v1/finance/actuals/compare",
        {"version_id": str(version_id), "forecast_id": str(bull_id), "fact_id": good["id"]})
    assert standard.status_code == 200, standard.text
    body = standard.json()
    assert body["entry_type"] == "standard_fact" and body["unit_status"] == "verified"
    assert body["actual_unit"] == "元" and body["normalized_unit"] == "元" and body["actual_currency"] == "CNY"
    assert Decimal(str(body["actual_normalized_value"])) == Decimal(good["normalized_value"])

    compat = post(client, f"/api/v1/versions/{version_id}/actuals", {"forecast_id": str(bull_id),
        "metric": "rev", "period": "2025E", "basis": "disclosed", "value": "171.26"})
    assert compat.status_code == 201, compat.text
    legacy = compat.json()
    assert legacy["entry_type"] == "legacy_archive"
    assert legacy["actual_value"] == "171.26" and legacy["actual_unit"] == "亿元" and legacy["actual_currency"] == "CNY"
    assert legacy["unit_status"] == "verified"
    assert Decimal(str(legacy["actual_normalized_value"])) == Decimal("17126000000")
    assert legacy["normalized_unit"] == "元"
    # Both entries must agree on the deviation once expressed in the same canonical unit.
    assert Decimal(str(legacy["normalized_difference"])) == Decimal(str(body["difference"]))
    assert float(legacy["rate"]) == pytest.approx(float(body["rate"]))
    assert legacy["scenario"] == body["scenario"] == "bull"

    bundle = client.get(f"/api/v1/finance/versions/{version_id}").json()["actual_records"]
    assert len(bundle) == 2
    by_type = {row["entry_type"]: row for row in bundle}
    assert set(by_type) == {"standard_fact", "legacy_archive"}
    assert by_type["standard_fact"]["unit_note"] is None
    assert by_type["legacy_archive"]["unit_note"] is None

    # An archive whose forecast unit is unknown to the metric dictionary stays unverified.
    with SessionLocal() as db:
        odd = Forecast(version_id=version_id, metric="rev", period="2026E", scenario="base",
            value=Decimal("180"), unit="万股", currency="CNY", basis="disclosed")
        db.add(odd)
        db.commit()
        odd_id = odd.id
    unknown = post(client, f"/api/v1/versions/{version_id}/actuals", {"forecast_id": str(odd_id),
        "metric": "rev", "period": "2026E", "basis": "disclosed", "value": "171.26"}).json()
    assert unknown["unit_status"] == "pending_review" and unknown["actual_normalized_value"] is None
    assert unknown["actual_unit"] == "万股" and unknown["unit_note"]
    with SessionLocal() as db:
        rows = db.scalars(select(ActualRecord).where(ActualRecord.unit_status == "pending_review")).all()
        assert len(rows) == 1 and rows[0].normalized_value is None
