"""Independent recheck regressions; always uses the pytest-isolated database."""
import copy
import csv
import io
import json
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Job, Quote, Security, ValuationSnapshot
from app.services import snapshot_service as svc
from app.services.calculations import xirr
from app.services.jsonutil import json_ready
from app.worker import claim_next, process_job
from tests.conftest import post
from tests.test_phase1_snapshots import AS_OF, make_published, snapshot_payload, valid_summary


class Clock(date):
    day = AS_OF

    @classmethod
    def today(cls):
        return cls.day


def freeze_clock(monkeypatch, value):
    Clock.day = value
    monkeypatch.setattr(svc, "date", Clock)
    monkeypatch.setattr(svc, "hong_kong_today", lambda: Clock.day, raising=False)


def send(client, version_id, security_id, *, price="24.00", quoted_at="2026-12-13T09:30:00+08:00", goal="0.10", margin="0.20", as_of=AS_OF):
    payload = snapshot_payload(version_id, security_id, price)
    payload.update(as_of=as_of.isoformat(), target_return=goal, margin_required=margin)
    payload["quote"]["quoted_at"] = quoted_at
    return post(client, "/api/v1/jobs", payload, headers={"Idempotency-Key": f"recheck-{uuid.uuid4()}"})


def pending_snapshot(client, version_id, security_id):
    response = send(client, version_id, security_id)
    assert response.status_code == 202, response.text
    with SessionLocal() as db:
        job = db.get(Job, response.json()["job_id"])
        job.state = "pending_review"
        row = ValuationSnapshot(version_id=version_id, security_id=security_id,
            quote_id=job.request["quote_id"], job_id=job.id, as_of=AS_OF,
            input_hash=uuid.uuid4().hex, formula_version="recheck", skill_hash="a" * 64,
            state="pending_review", summary=json_ready(valid_summary()))
        db.add(row)
        db.commit()
        return row.id


def approve(client, snapshot_id):
    return post(client, f"/api/v1/snapshots/{snapshot_id}/review", {"action": "approve", "expected_revision": 1, "reason": "独立复核"})


def test_a03_equivalent_decimal_and_timezone_reuse_quote(client):
    version_id, security_id = make_published()
    first = send(client, version_id, security_id)
    assert first.status_code == 202
    post(client, f"/api/v1/jobs/{first.json()['job_id']}/cancel", {})
    second = send(client, version_id, security_id, price="24.0", quoted_at="2026-12-13T01:30:00+00:00")
    assert second.status_code == 202
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Quote)) == 1


def test_a05_reject_future_and_stale_quote(client):
    version_id, security_id = make_published()
    future = send(client, version_id, security_id, as_of=date(2026, 12, 15), quoted_at="2026-12-15T09:30:00+08:00")
    stale = send(client, version_id, security_id, quoted_at="2026-12-12T09:30:00+08:00")
    assert future.status_code == 422 and future.json()["detail"]["code"] == "snapshot_date_invalid"
    assert stale.status_code == 422 and stale.json()["detail"]["code"] == "snapshot_quote_stale"


def test_a05_cross_day_confirmation_and_missing_current_are_blocked(client, monkeypatch):
    freeze_clock(monkeypatch, AS_OF)
    version_id, security_id = make_published(summary=valid_summary())
    missing = client.get("/api/v1/pool").json()["stocks"][0]
    assert missing["qualified"] is False and missing["current_is_valid"] is False
    snapshot_id = pending_snapshot(client, version_id, security_id)
    freeze_clock(monkeypatch, AS_OF + timedelta(days=1))
    expired = approve(client, snapshot_id)
    assert expired.status_code == 409 and expired.json()["detail"]["code"] == "snapshot_expired"


def test_a08_pool_signal_and_csv_share_read_validity(client, monkeypatch):
    freeze_clock(monkeypatch, AS_OF)
    version_id, security_id = make_published(summary=valid_summary())
    snapshot_id = pending_snapshot(client, version_id, security_id)
    assert approve(client, snapshot_id).status_code == 200
    freeze_clock(monkeypatch, AS_OF + timedelta(days=1))
    pool_row = client.get("/api/v1/pool").json()["stocks"][0]
    signal = next(row for row in client.get("/api/v1/signals").json()["signals"] if row["rule"] == "qualified")
    csv_row = next(csv.DictReader(io.StringIO(client.get("/api/v1/pool/export.csv").content.decode("utf-8-sig"))))
    assert pool_row["qualified"] is False and signal["result"] == "blocked" and csv_row["qualified"] == "False"
    assert csv_row["version_id"] == str(version_id) and csv_row["snapshot_id"] == str(snapshot_id)


def test_a06_a07_baseline_threshold_buy_date_fee_and_retry_terminal(client, tmp_path):
    frozen = get_settings().investment_root / "investment-app/var/versions/157b23f4-4a55-46bf-ab24-dfc426372003/保利物业输入.json"
    cfg = json.loads(frozen.read_text(encoding="utf-8"))
    cfg["meta"]["asof"] = "2026-12-11"
    cfg["deep"]["holding"]["buy_date"] = "2026-12-11"
    cfg["deep"]["holding"]["buy_fee"] = 0.02
    cfg["deep"]["holding"]["sell_fee"] = 0.03
    version_id, security_id = make_published(cfg=cfg, summary=valid_summary())
    with SessionLocal() as db:
        from app.models import ResearchVersion
        db.get(ResearchVersion, version_id).as_of = date(2026, 12, 11)
        db.commit()
    rejected = send(client, version_id, security_id, goal="0.02", margin="0.01")
    assert rejected.status_code == 422 and rejected.json()["detail"]["code"] == "snapshot_threshold_immutable"
    response = send(client, version_id, security_id, goal="0.10", margin="0.20")
    assert response.status_code == 202, response.text
    old_job_id = response.json()["job_id"]
    process_job(*claim_next())
    with SessionLocal() as db:
        row = db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.job_id == old_job_id))
        assert row.summary["target_return"] == pytest.approx(0.10)
        assert row.summary["margin_required"] == pytest.approx(0.20)
        assert row.summary["research_as_of"] == "2026-12-11"
        assert row.summary["cashflows"]["base"][0]["date"] == AS_OF.isoformat()
        assert row.summary["cashflows"]["base"][0]["amount"] == pytest.approx(-24 * 1.02)
        assert row.summary["target_xirr_at_max_price"]["base"] == pytest.approx(0.10, abs=0.0001)
        expected_pay_dates = sorted(cfg["deep"]["holding"]["div_pay_dates"].values())
        for scenario in ("bear", "base", "bull"):
            flows = row.summary["cashflows"][scenario]
            assert flows[0]["fee_rate"] == pytest.approx(0.02)
            exits = [flow for flow in flows if flow["kind"] == "exit"]
            assert len(exits) == 1 and exits[0]["date"] == cfg["deep"]["holding"]["exit_date"]
            assert exits[0]["fee_rate"] == pytest.approx(0.03)
            dividends = [flow for flow in flows if flow["kind"] == "dividend"]
            assert {flow["payment_date"] for flow in dividends} == set(expected_pay_dates), json.dumps(flows, ensure_ascii=False)
            assert any(flow["amount"] != 0 for flow in dividends)
            for flow in dividends:
                assert flow["ex_date"] == (date.fromisoformat(flow["payment_date"]) - timedelta(days=30)).isoformat()
            recomputed = xirr([(date.fromisoformat(flow["date"]), Decimal(str(flow["amount"]))) for flow in flows])
            assert recomputed is not None
            assert float(recomputed) == pytest.approx(row.summary["holding_scenarios"][scenario]["irr"], abs=0.000001)
        snapshot_id = row.id
    rejected = post(client, f"/api/v1/snapshots/{snapshot_id}/review", {"action": "reject", "expected_revision": 1, "reason": "复核驳回后重试"})
    assert rejected.status_code == 200
    retry = post(client, f"/api/v1/jobs/{old_job_id}/retry", {})
    assert retry.status_code == 202
    process_job(*claim_next())
    with SessionLocal() as db:
        old_row = db.get(ValuationSnapshot, snapshot_id)
        new_job = db.get(Job, retry.json()["job_id"])
        new_row = db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.job_id == new_job.id))
        assert old_row.state == "rejected" and new_job.state == "pending_review" and new_row.state == "pending_review"
        assert new_row.quote_id == old_row.quote_id and new_row.id != old_row.id


def test_a09_disabled_mode_cannot_confirm(client):
    version_id, security_id = make_published()
    snapshot_id = pending_snapshot(client, version_id, security_id)
    response = post(client, f"/api/v1/securities/{security_id}/snapshot-mode", {"read_enabled": False, "write_enabled": False})
    assert response.status_code == 200
    blocked = approve(client, snapshot_id)
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "snapshot_mode_disabled"
    mode = client.get(f"/api/v1/securities/{security_id}/snapshot-mode")
    assert mode.status_code == 200 and mode.json()["read_enabled"] is False and mode.json()["write_enabled"] is False
