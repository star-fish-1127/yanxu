"""P1-A02…A07/A09: isolated phase-one regression, never the formal database."""
import copy
import csv
import io
import json
import threading
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

import app.worker as worker_module
from app.config import get_settings
from app.db import SessionLocal
from app.models import (Artifact, Forecast, Holding, Job, Quote, ResearchVersion, Review, Security, Signal,
                        Valuation, ValuationSnapshot)
from app.schemas import JobCreate, ReviewCreate
from app.services.agent_service import AgentError, DoubaoAgent
from app.services.job_service import create_job
from app.services.jsonutil import json_ready, sha256_file
from app.services.research_service import research_summary
from app.services.skill_service import SkillService
from app.services.snapshot_service import current_research_state, read_validity, review_snapshot
from app.api import versions as versions_api
from app.worker import _save_snapshot, claim_next, process_job
from tests.conftest import post
from tests.test_round2_controls import BASE_CFG

AS_OF = date(2026, 12, 13)
QUOTE_URL = "https://aka.doubaocdn.com/l/3yTZmAKQaU"


def make_published(code="06049", cfg=None, summary=None, number=90):
    cfg = copy.deepcopy(cfg or BASE_CFG)
    with SessionLocal() as db:
        security = db.scalar(select(Security).where(Security.code == code))
        security.snapshot_read_enabled = True
        security.snapshot_write_enabled = True
        version = ResearchVersion(security_id=security.id, number=number, kind="initial", as_of=AS_OF,
            status="published", inputs=cfg, model_version="phase1-test", skill_hash="a" * 64,
            content_hash=uuid.uuid4().hex + uuid.uuid4().hex, comparison_basis="phase1",
            summary=json_ready(summary or {"model": "income", "as_of": AS_OF.isoformat(), "price": 26.4,
                "anchor": 27.745116, "safety_margin": 0.0485, "margin": 0.0485,
                "target_return": 0.10, "margin_required": 0.20, "margin_pass": False,
                "holding": {"target_irr": 0.10}, "qualified": False, "risk_blocked": True,
                "entry_gate": {"items": [], "red": [], "green": 0, "blockers_open": []},
                "lights": [], "blocking_reasons": ["隔离测试基线"]}), published_at=datetime.now(timezone.utc))
        db.add(version)
        db.commit()
        return version.id, security.id


def valid_summary():
    return {"calculation_valid": True, "qualified": True, "risk_blocked": False, "price": 24, "anchor": 30,
        "price_to_line": True, "return_pass": True, "margin_pass": True, "fundamental_pass": True,
        "evidence_pass": True, "entry_gate_pass": True, "model_applicable": True, "security": {"is_demo": False},
        "target_return": 0.10, "margin_required": 0.20, "margin": 0.20, "safety_margin": 0.20,
        "discount_cap": 24, "caliber": {"fx": 0.878},
        "holding": {"target_irr": 0.10, "irr": 0.12, "exit_date": "2028-12-31"},
        "cashflow_checks": [{"scenario": name, "cashflow_count": 2, "target_xirr": 0.10, "passed": True}
                            for name in ("bear", "base", "bull")],
        "entry_gate": {"items": [{"permanent": True, "next_review": None}], "red": [], "green": 3,
            "blockers_open": [], "failed_items": [], "expired": [], "missing_dates": [],
            "evaluation_date": AS_OF.isoformat(), "workbook_conclusion": "可新开仓"}, "blocking_reasons": []}


def snapshot_payload(version_id, security_id, price="24.00"):
    return {"security_id": str(security_id), "kind": "market_snapshot", "as_of": AS_OF.isoformat(),
        "engine": None, "model": "auto", "focus": "P1 隔离验收", "target_return": "0.10",
        "margin_required": "0.20", "base_version_id": str(version_id),
        "quote": {"price": price, "quoted_at": "2026-12-13T09:30:00+08:00",
                  "source_url": QUOTE_URL, "source_title": "P1 隔离副本验收报价"}}


def submit(client, version_id, security_id, price="24.00", key=None):
    return post(client, "/api/v1/jobs", snapshot_payload(version_id, security_id, price),
                headers={"Idempotency-Key": key or f"p1-{uuid.uuid4()}"})


def test_p1_a02_real_snapshot_confirm_and_formal_isolation(client, tmp_path, monkeypatch):
    """A02: 24.00 confirmed about 13.50%; zero formal model/report/AI increments."""
    original = get_settings().investment_root / "保利物业/保利物业输入.json"
    frozen_v2 = get_settings().investment_root / "investment-app/var/versions/157b23f4-4a55-46bf-ab24-dfc426372003/保利物业输入.json"
    protected_hashes = {str(path): sha256_file(path) for path in (original, frozen_v2)}
    cfg = json.loads(frozen_v2.read_text(encoding="utf-8"))
    skills = SkillService()
    company = skills.prepare_input(copy.deepcopy(cfg), tmp_path / "baseline")
    baseline_built = skills.calculate(company, tmp_path / "baseline")
    baseline = research_summary(baseline_built["config"], baseline_built["values"], 0.10, 0.20, AS_OF)
    assert baseline["price"] == pytest.approx(26.40)
    assert baseline["anchor"] == pytest.approx(27.745116, abs=0.00001)
    assert baseline["safety_margin"] == pytest.approx(0.0485, abs=0.0001)
    version_id, security_id = make_published(cfg=cfg, summary=baseline)
    counts_before = {}
    with SessionLocal() as db:
        for model in (ResearchVersion, Forecast, Valuation, Holding, Artifact):
            counts_before[model.__tablename__] = db.scalar(select(func.count()).select_from(model))
    def no_ai(*args, **kwargs):
        raise AssertionError("market_snapshot must not invoke AI")
    monkeypatch.setattr(DoubaoAgent, "run_research", no_ai)
    response = submit(client, version_id, security_id)
    assert response.status_code == 202, response.text
    job_id = uuid.UUID(response.json()["job_id"])
    claimed = claim_next()
    assert claimed and claimed[0] == job_id
    process_job(*claimed)
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        assert job.state == "pending_review" and job.version_id is None
        row = db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.job_id == job_id))
        assert row.state == "pending_review"
        assert row.summary["price"] == pytest.approx(24.00)
        assert row.summary["anchor"] == pytest.approx(baseline["anchor"], abs=0.00001)
        assert row.summary["safety_margin"] == pytest.approx(0.1350, abs=0.0002)
        assert row.summary["calculation_valid"] is True, row.summary.get("cashflow_checks")
        assert all(value == pytest.approx(0.10, abs=0.0001) for value in row.summary["target_xirr_at_max_price"].values())
        snapshot_id = row.id
        for model in (ResearchVersion, Forecast, Valuation, Holding, Artifact):
            assert db.scalar(select(func.count()).select_from(model)) == counts_before[model.__tablename__]
    confirmed = post(client, f"/api/v1/snapshots/{snapshot_id}/review",
                     {"action": "approve", "reason": "P1-A02 真实重算与现金流核验通过", "expected_revision": 1})
    assert confirmed.status_code == 200, confirmed.text
    repeated = post(client, f"/api/v1/snapshots/{snapshot_id}/review",
                    {"action": "approve", "reason": "重复确认", "expected_revision": 1})
    assert repeated.status_code == 200 and repeated.json()["idempotent"] is True
    assert post(client, f"/api/v1/snapshots/{snapshot_id}/review",
                {"action": "reject", "reason": "反向冲突", "expected_revision": 2}).status_code == 409
    current = client.get(f"/api/v1/securities/{security_id}/current").json()
    assert current["published"]["price"] == pytest.approx(26.40)
    assert current["current"]["price"] == pytest.approx(24.00)
    assert datetime.fromisoformat(current["snapshot"]["quote"]["quoted_at"]) == datetime(2026, 12, 13, 1, 30, tzinfo=timezone.utc)
    detail = client.get(f"/api/v1/versions/{version_id}").json()
    assert detail["summary"]["price"] == pytest.approx(26.40)
    assert detail["signals"] == [] and len(detail["snapshot_reviews"]) == 1
    pool_row = next(row for row in client.get("/api/v1/pool?include_demo=true").json()["stocks"] if row["id"] == str(version_id))
    assert pool_row["price"] == pytest.approx(24.00) and pool_row["current_source"] == "valuation_snapshot"
    exported = list(csv.DictReader(io.StringIO(client.get("/api/v1/pool/export.csv?include_demo=true").content.decode("utf-8-sig"))))
    csv_row = next(row for row in exported if row["ticker"] == "06049.HK")
    assert float(csv_row["price"]) == pytest.approx(24.00)
    assert csv_row["evaluation_as_of"] == AS_OF.isoformat() and csv_row["quote_at"]
    signals = client.get("/api/v1/signals?include_demo=true").json()["signals"]
    assert all(row["snapshot_id"] == str(snapshot_id) for row in signals if row["version_id"] == str(version_id))
    with SessionLocal() as db:
        for model in (ResearchVersion, Forecast, Valuation, Holding, Artifact):
            assert db.scalar(select(func.count()).select_from(model)) == counts_before[model.__tablename__]
        assert db.scalar(select(func.count()).select_from(Signal).where(Signal.version_id == version_id, Signal.snapshot_id.is_(None))) == 0
    assert {str(path): sha256_file(path) for path in (original, frozen_v2)} == protected_hashes


def test_p1_a03_idempotency_conflict_and_concurrent_content_dedup(client):
    version_id, security_id = make_published()
    key = f"p1-a03-{uuid.uuid4()}"
    first = submit(client, version_id, security_id, key=key)
    assert first.status_code == 202
    changed = submit(client, version_id, security_id, price="25.00", key=key)
    assert changed.status_code == 409 and changed.json()["detail"]["code"] == "idempotency_conflict"
    duplicate = submit(client, version_id, security_id)
    assert duplicate.status_code == 202 and duplicate.json()["deduplicated"] is True
    assert duplicate.json()["job_id"] == first.json()["job_id"]


def test_p1_a03_concurrent_different_keys_create_one_job():
    version_id, security_id = make_published()
    payload = JobCreate(**snapshot_payload(version_id, security_id))
    barrier = threading.Barrier(3)
    results, errors = [], []
    def run():
        try:
            with SessionLocal() as db:
                barrier.wait()
                job, duplicate = create_job(db, payload, f"p1-concurrent-{uuid.uuid4()}", deduplicate_completed=False)
                results.append((job.id, duplicate))
        except Exception as exc:
            errors.append(exc)
    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads: thread.start()
    barrier.wait()
    for thread in threads: thread.join()
    assert not errors
    assert len(results) == 2 and len({row[0] for row in results}) == 1
    assert sorted(row[1] for row in results) == [False, True]


def test_p1_a04_new_publish_blocks_old_confirmation_and_cross_security_quote(client):
    version_id, security_id = make_published()
    response = submit(client, version_id, security_id)
    job_id = uuid.UUID(response.json()["job_id"])
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        job.state = "pending_review"
        job.run_token = None
        quote = db.get(Quote, job.request["quote_id"])
        snapshot = ValuationSnapshot(version_id=version_id, security_id=security_id, quote_id=quote.id,
            job_id=job.id, as_of=AS_OF, input_hash=uuid.uuid4().hex, formula_version="p1", skill_hash="a" * 64,
            summary=valid_summary(), state="pending_review")
        db.add(snapshot)
        db.commit()
        snapshot_id = snapshot.id
        newer = ResearchVersion(security_id=security_id, number=91, kind="financial_update", as_of=AS_OF,
            status="published", inputs=copy.deepcopy(BASE_CFG), model_version="new", skill_hash="b" * 64,
            content_hash=uuid.uuid4().hex + uuid.uuid4().hex, summary={}, comparison_basis="new")
        db.add(newer)
        db.commit()
    late = post(client, f"/api/v1/snapshots/{snapshot_id}/review",
                {"action": "approve", "reason": "迟到确认", "expected_revision": 1})
    assert late.status_code == 409 and late.json()["detail"]["code"] == "snapshot_base_changed"
    with SessionLocal() as db:
        other_security = db.scalar(select(Security).where(Security.code == "00116"))
        other_source = db.get(Quote, db.get(Job, job_id).request["quote_id"])
        other = Quote(security_id=other_security.id, quoted_at=other_source.quoted_at, price=Decimal("1"),
                      currency="HKD", request_hash=uuid.uuid4().hex, source_status="linked")
        db.add(other)
        db.flush()
        db.add(ValuationSnapshot(version_id=version_id, security_id=security_id, quote_id=other.id,
            job_id=job_id, as_of=AS_OF, input_hash=uuid.uuid4().hex, formula_version="p1", skill_hash="a" * 64,
            summary={}, state="pending_review"))
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()


def test_p1_a03_pool_numeric_contract_supports_legacy_strings_and_new_numbers(client):
    _, security_id = make_published(summary=valid_summary())
    legacy = valid_summary()
    legacy.update({"price": "165.4", "safety_margin": "0.10"})
    make_published(code="09999", summary=legacy)
    with SessionLocal() as db:
        job = Job(security_id=security_id, kind="market_snapshot", as_of=AS_OF, request={}, request_hash=uuid.uuid4().hex,
            idempotency_key=f"p1-numeric-{uuid.uuid4()}", state="published")
        db.add(job)
        db.flush()
        quote = Quote(security_id=security_id, quoted_at=datetime(2026, 12, 13, tzinfo=timezone.utc), price=Decimal("24"),
            currency="HKD", request_hash=uuid.uuid4().hex, source_status="linked")
        db.add(quote)
        db.flush()
        version_id = db.scalar(select(ResearchVersion.id).where(ResearchVersion.security_id == security_id))
        db.add(ValuationSnapshot(version_id=version_id, security_id=security_id, quote_id=quote.id, job_id=job.id,
            as_of=AS_OF, input_hash=uuid.uuid4().hex, formula_version="p1", skill_hash="a" * 64,
            state="effective", summary=valid_summary()))
        db.commit()
    response = client.get("/api/v1/pool?include_demo=true&sort=safety_margin&order=desc")
    assert response.status_code == 200, response.text
    rows = response.json()["stocks"]
    assert len(rows) == 2 and all(isinstance(row["price"], float) for row in rows)
    assert client.get("/api/v1/pool/export.csv?include_demo=true&sort=safety_margin&order=desc").status_code == 200


def test_p1_a04_real_publish_and_snapshot_confirm_are_serialized(monkeypatch):
    """A04: real services and separate PG sessions; artifact checks are outside this lock test."""
    monkeypatch.setattr(versions_api, "_publication_errors", lambda db, version: [])
    version_id, security_id = make_published()
    with SessionLocal() as db:
        base = db.get(ResearchVersion, version_id)
        snapshot_job = Job(security_id=security_id, kind="market_snapshot", as_of=AS_OF, request={}, request_hash=uuid.uuid4().hex,
            idempotency_key=f"p1-lock-s-{uuid.uuid4()}", state="pending_review")
        financial_job = Job(security_id=security_id, kind="financial_update", as_of=AS_OF, request={}, request_hash=uuid.uuid4().hex,
            idempotency_key=f"p1-lock-f-{uuid.uuid4()}", state="pending_review", base_version_id=version_id)
        db.add_all([snapshot_job, financial_job])
        db.flush()
        quote = Quote(security_id=security_id, quoted_at=datetime(2026, 12, 13, 9, 30, tzinfo=timezone.utc), price=Decimal("24"),
            currency="HKD", request_hash=uuid.uuid4().hex, source_status="linked")
        db.add(quote)
        db.flush()
        snapshot = ValuationSnapshot(version_id=version_id, security_id=security_id, quote_id=quote.id, job_id=snapshot_job.id,
            as_of=AS_OF, input_hash=uuid.uuid4().hex, formula_version="p1", skill_hash="a" * 64,
            summary=valid_summary(), state="pending_review")
        newer = ResearchVersion(security_id=security_id, number=91, kind="financial_update", as_of=AS_OF,
            status="pending_review", inputs=copy.deepcopy(BASE_CFG), model_version="new", skill_hash="b" * 64,
            content_hash=uuid.uuid4().hex + uuid.uuid4().hex, summary=valid_summary(), comparison_basis="new",
            base_version_id=version_id, job_id=financial_job.id)
        db.add_all([snapshot, newer])
        db.flush()
        financial_job.version_id = newer.id
        db.commit()
        snapshot_id, newer_id = snapshot.id, newer.id
    barrier = threading.Barrier(3)
    outcomes, errors = [], []
    def publish():
        try:
            with SessionLocal() as db:
                barrier.wait()
                versions_api.review(newer_id, ReviewCreate(action="approve", reason="并发财报发布", expected_revision=1), db)
                outcomes.append("published")
        except Exception as exc:
            errors.append(exc)
    def confirm():
        try:
            with SessionLocal() as db:
                barrier.wait()
                review_snapshot(db, snapshot_id, "approve", "并发快照确认", 1)
                outcomes.append("confirmed_then_serialized")
        except ValueError as exc:
            if str(exc) != "snapshot_base_changed": errors.append(exc)
        except Exception as exc:
            errors.append(exc)
    threads = [threading.Thread(target=publish), threading.Thread(target=confirm)]
    for thread in threads: thread.start()
    barrier.wait()
    for thread in threads: thread.join()
    assert not errors, errors
    assert "published" in outcomes
    with SessionLocal() as db:
        assert db.get(ResearchVersion, newer_id).status == "published"
        assert db.get(ValuationSnapshot, snapshot_id).state != "effective"
        current = current_research_state(db, db.get(ResearchVersion, newer_id))
        assert current["published"]["price"] == 24 and current["snapshot"] is None
        assert db.scalar(select(func.count()).select_from(Review).where(Review.version_id == newer_id, Review.snapshot_id.is_(None))) == 1


@pytest.mark.parametrize("mode,expected_code", [("old", "snapshot_quote_stale"), ("same", "snapshot_quote_conflict")])
def test_p1_a04_late_and_same_time_conflicting_quotes_cannot_override(client, mode, expected_code):
    version_id, security_id = make_published()
    with SessionLocal() as db:
        effective_job = Job(security_id=security_id, kind="market_snapshot", as_of=AS_OF, request={}, request_hash=uuid.uuid4().hex,
            idempotency_key=f"p1-time-e-{uuid.uuid4()}", state="published")
        db.add(effective_job)
        db.flush()
        effective_quote = Quote(security_id=security_id, quoted_at=datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc), price=Decimal("25"),
            currency="HKD", request_hash=uuid.uuid4().hex, source_status="linked")
        db.add(effective_quote)
        db.flush()
        effective = ValuationSnapshot(version_id=version_id, security_id=security_id, quote_id=effective_quote.id, job_id=effective_job.id,
            as_of=AS_OF, input_hash=uuid.uuid4().hex, formula_version="p1", skill_hash="a" * 64,
            summary=valid_summary(), state="effective")
        db.add(effective)
        quoted_at = datetime(2026, 12, 13, 9 if mode == "old" else 10, 0, tzinfo=timezone.utc)
        job = Job(security_id=security_id, kind="market_snapshot", as_of=AS_OF, request={}, request_hash=uuid.uuid4().hex,
            idempotency_key=f"p1-time-{mode}-{uuid.uuid4()}", state="pending_review")
        db.add(job)
        db.flush()
        quote = Quote(security_id=security_id, quoted_at=quoted_at, price=Decimal("24" if mode == "old" else "26"), currency="HKD",
            request_hash=uuid.uuid4().hex, source_status="linked")
        db.add(quote)
        db.flush()
        row = ValuationSnapshot(version_id=version_id, security_id=security_id, quote_id=quote.id, job_id=job.id,
            as_of=AS_OF, input_hash=uuid.uuid4().hex, formula_version="p1", skill_hash="a" * 64,
            summary=valid_summary(), state="pending_review")
        db.add(row)
        db.commit()
        effective_id, pending_id = effective.id, row.id
    response = post(client, f"/api/v1/snapshots/{pending_id}/review", {"action": "approve", "reason": "核对迟到或冲突报价", "expected_revision": 1})
    assert response.status_code == 409 and response.json()["detail"]["code"] == expected_code
    with SessionLocal() as db:
        assert db.get(ValuationSnapshot, effective_id).state == "effective"
        assert db.get(ValuationSnapshot, pending_id).state == "pending_review"


def test_p1_a05_positive_read_and_stale_evidence_or_cross_day_revokes():
    version_id, security_id = make_published()
    with SessionLocal() as db:
        source_job = Job(security_id=security_id, kind="market_snapshot", as_of=AS_OF, request={}, request_hash=uuid.uuid4().hex,
                         idempotency_key=f"p1-a05-{uuid.uuid4()}", state="published", target_return=Decimal("0.1"), margin_required=Decimal("0.2"))
        db.add(source_job)
        db.flush()
        quote = Quote(security_id=security_id, quoted_at=datetime(2026, 12, 13, tzinfo=timezone.utc), price=Decimal("24"),
                      currency="HKD", request_hash=uuid.uuid4().hex, source_status="linked")
        db.add(quote)
        db.flush()
        row = ValuationSnapshot(version_id=version_id, security_id=security_id, quote_id=quote.id, job_id=source_job.id,
            as_of=AS_OF, input_hash=uuid.uuid4().hex, formula_version="p1", skill_hash="a" * 64,
            state="effective", summary=valid_summary())
        db.add(row)
        db.commit()
        snapshot_id = row.id
        assert read_validity(db, row, AS_OF)["is_current"] is True
        assert read_validity(db, row, AS_OF + timedelta(days=1))["is_current"] is False
        row.as_of = date(2026, 12, 20)
        row.summary["entry_gate"]["items"] = [{"permanent": False, "next_review": "2026-12-12"}]
        assert read_validity(db, row, date(2026, 12, 13))["is_current"] is False
        row.summary["entry_gate"]["items"] = [{"permanent": True}]
        quote.source_status = "stale"
        assert read_validity(db, row, date(2026, 12, 13))["is_current"] is False
        db.rollback()


@pytest.mark.parametrize("field,value,reason", [
    ("cashflow_checks", [], "现金流"), ("fx", None, "汇率"), ("rules", [], "准入规则"),
    ("anchor", 0, "主锚"), ("exit_date", AS_OF.isoformat(), "退出日")])
def test_p1_a05_complete_validity_matrix(field, value, reason):
    version_id, security_id = make_published()
    with SessionLocal() as db:
        job = Job(security_id=security_id, kind="market_snapshot", as_of=AS_OF, request={}, request_hash=uuid.uuid4().hex,
            idempotency_key=f"p1-validity-{uuid.uuid4()}", state="published")
        db.add(job)
        db.flush()
        quote = Quote(security_id=security_id, quoted_at=datetime(2026, 12, 13, tzinfo=timezone.utc), price=Decimal("24"),
            currency="HKD", request_hash=uuid.uuid4().hex, source_status="linked")
        db.add(quote)
        db.flush()
        summary = valid_summary()
        if field == "fx": summary["caliber"]["fx"] = value
        elif field == "rules": summary["entry_gate"]["items"] = value
        elif field == "exit_date": summary["holding"]["exit_date"] = value
        else: summary[field] = value
        row = ValuationSnapshot(version_id=version_id, security_id=security_id, quote_id=quote.id, job_id=job.id,
            as_of=AS_OF, input_hash=uuid.uuid4().hex, formula_version="p1", skill_hash="a" * 64,
            state="effective", summary=summary)
        db.add(row)
        db.flush()
        validity = read_validity(db, row, AS_OF)
        assert validity["is_current"] is False
        assert any(reason in item for item in validity["invalid_reasons"]), validity
        db.rollback()


@pytest.mark.parametrize("folder,model,target", [("保利物业/保利物业输入.json", "income", 0.15), ("网易/网易输入.json", "growth", 0.12)])
def test_p1_a06_target_return_reaches_original_xirr_model(client, tmp_path, folder, model, target):
    """A06: API response equals an independent original-Skill run and XIRR target."""
    source = get_settings().investment_root / folder
    cfg = json.loads(source.read_text(encoding="utf-8"))
    code = cfg["meta"]["ticker"].split(".")[0].zfill(5)
    version_id, _ = make_published(code=code, cfg=cfg, summary={"model": model, "target_return": 0.10, "margin_required": 0.20})
    response = post(client, "/api/v1/simulations", {"version_id": str(version_id), "scenario": "base",
        "drivers": {}, "primary": {}, "mid_cycle": {}, "target_return": target, "margin_required": 0.25,
        "evaluation_date": AS_OF.isoformat(), "include_heatmap": False})
    assert response.status_code == 201, response.text
    api_base = response.json()["scenarios"]["base"]
    independent_cfg = copy.deepcopy(cfg)
    independent_cfg["deep"]["holding"]["target_irr"] = target
    company = SkillService().prepare_input(independent_cfg, tmp_path / "independent")
    built = SkillService().calculate(company, tmp_path / "independent")
    assert api_base["target_return"] == pytest.approx(target)
    assert api_base["max_price"] == pytest.approx(built["values"]["h_pmax_base"], abs=0.000001)
    assert built["target_checks"]["base"] == pytest.approx(target, abs=0.0001)
    assert all(value == pytest.approx(target, abs=0.0001) for value in built["target_checks"].values())


@pytest.mark.parametrize("mode", ["cancel", "takeover"])
def test_p1_a07_midflight_stale_worker_cannot_commit_snapshot(client, mode):
    version_id, security_id = make_published()
    response = submit(client, version_id, security_id)
    job_id = uuid.UUID(response.json()["job_id"])
    claimed = claim_next()
    assert claimed[0] == job_id
    token = claimed[1]
    with SessionLocal() as worker, SessionLocal() as other:
        stale = worker.get(Job, job_id)
        base = worker.get(ResearchVersion, version_id)
        current = other.scalar(select(Job).where(Job.id == job_id).with_for_update())
        if mode == "cancel":
            current.state = "cancelled"
            current.run_token = None
        else:
            current.state = "modeling"
            current.run_token = "p1-new-owner"
        other.commit()
        with pytest.raises(AgentError) as exc:
            _save_snapshot(worker, stale, token, base, {})
        assert exc.value.code == "cancelled"
        worker.rollback()
    with SessionLocal() as db:
        assert db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.job_id == job_id)) is None
    if mode == "cancel":
        retry = post(client, f"/api/v1/jobs/{job_id}/retry", {})
        assert retry.status_code == 202 and retry.json()["parent_job_id"] == str(job_id)


def test_p1_a07_rejected_snapshot_is_terminal_and_idempotent(client):
    version_id, security_id = make_published()
    response = submit(client, version_id, security_id)
    job_id = uuid.UUID(response.json()["job_id"])
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        job.state = "pending_review"
        quote = db.get(Quote, job.request["quote_id"])
        row = ValuationSnapshot(version_id=version_id, security_id=security_id, quote_id=quote.id, job_id=job.id,
            as_of=AS_OF, input_hash=uuid.uuid4().hex, formula_version="p1", skill_hash="a" * 64,
            summary=valid_summary(), state="pending_review")
        db.add(row)
        db.commit()
        snapshot_id = row.id
    rejected = post(client, f"/api/v1/snapshots/{snapshot_id}/review", {"action": "reject", "reason": "证据不足", "expected_revision": 1})
    assert rejected.status_code == 200 and rejected.json()["state"] == "rejected"
    repeated = post(client, f"/api/v1/snapshots/{snapshot_id}/review", {"action": "reject", "reason": "重复驳回", "expected_revision": 1})
    assert repeated.status_code == 200 and repeated.json()["idempotent"] is True
    assert post(client, f"/api/v1/snapshots/{snapshot_id}/review", {"action": "approve", "reason": "驳回后反向确认", "expected_revision": 2}).status_code == 409
    assert client.get(f"/api/v1/securities/{security_id}/current").json()["snapshot"] is None
    with SessionLocal() as db:
        assert db.get(Job, job_id).state == "rejected"
        assert db.scalar(select(func.count()).select_from(Signal).where(Signal.snapshot_id == snapshot_id)) == 0


def test_p1_a07_commit_failure_rolls_back_and_can_retry(client, monkeypatch):
    version_id, security_id = make_published()
    response = submit(client, version_id, security_id)
    job_id = uuid.UUID(response.json()["job_id"])
    claimed = claim_next()
    with SessionLocal() as worker:
        stale = worker.get(Job, job_id)
        base = worker.get(ResearchVersion, version_id)
        def fail_commit():
            raise RuntimeError("injected snapshot commit failure")
        monkeypatch.setattr(worker, "commit", fail_commit)
        monkeypatch.setattr(worker_module, "make_summary", lambda *args: valid_summary())
        with pytest.raises(RuntimeError, match="injected"):
            _save_snapshot(worker, stale, claimed[1], base, {"config": copy.deepcopy(BASE_CFG)})
        worker.rollback()
    with SessionLocal() as db:
        assert db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.job_id == job_id)) is None
        job = db.get(Job, job_id)
        assert job.state in {"resolving", "modeling"} and job.version_id is None
        job.state = "failed"
        job.run_token = None
        job.lease_until = None
        db.commit()
    retry = post(client, f"/api/v1/jobs/{job_id}/retry", {})
    assert retry.status_code == 202 and retry.json()["parent_job_id"] == str(job_id)


def test_p1_a09_read_write_kill_switch_preserves_records(client):
    version_id, security_id = make_published()
    with SessionLocal() as db:
        job = Job(security_id=security_id, kind="market_snapshot", as_of=AS_OF, request={}, request_hash=uuid.uuid4().hex,
                  idempotency_key=f"p1-a09-{uuid.uuid4()}", state="published", target_return=Decimal("0.1"), margin_required=Decimal("0.2"))
        db.add(job)
        db.flush()
        quote = Quote(security_id=security_id, quoted_at=datetime(2026, 12, 13, tzinfo=timezone.utc), price=Decimal("24"),
                      currency="HKD", request_hash=uuid.uuid4().hex, source_status="linked")
        db.add(quote)
        db.flush()
        snapshot = ValuationSnapshot(version_id=version_id, security_id=security_id, quote_id=quote.id, job_id=job.id,
            as_of=AS_OF, input_hash=uuid.uuid4().hex, formula_version="p1", skill_hash="a" * 64,
            state="effective", summary=valid_summary())
        db.add(snapshot)
        db.commit()
        snapshot_id = snapshot.id
    off = post(client, f"/api/v1/securities/{security_id}/snapshot-mode", {"read_enabled": False, "write_enabled": False})
    assert off.status_code == 200
    state = client.get(f"/api/v1/securities/{security_id}/current").json()
    assert state["current"] is None and state["snapshot"] is None and state["published"]["price"] == 26.4
    assert submit(client, version_id, security_id).status_code == 422
    on = post(client, f"/api/v1/securities/{security_id}/snapshot-mode", {"read_enabled": True, "write_enabled": True})
    assert on.status_code == 200
    restored = client.get(f"/api/v1/securities/{security_id}/current").json()
    assert restored["snapshot"]["id"] == str(snapshot_id) and restored["current"]["price"] == 24


def test_p1_legacy_thresholds_are_unknown_or_traceable_everywhere(client):
    unknown_cfg = copy.deepcopy(BASE_CFG)
    unknown_cfg["deep"].get("holding", {}).pop("target_irr", None)
    unknown_cfg["deep"].pop("margin_required", None)
    version_id, security_id = make_published(cfg=unknown_cfg, summary={"model": "income", "price": 26.4, "anchor": 27.745116,
        "safety_margin": 0.0485, "qualified": False, "risk_blocked": True, "lights": [], "entry_gate": {"items": []}})
    detail = client.get(f"/api/v1/versions/{version_id}").json()
    assert detail["summary"]["target_return"] is None and detail["summary"]["margin_required"] is None
    assert detail["summary"]["margin_pass"] is None
    pool = next(row for row in client.get("/api/v1/pool?include_demo=true").json()["stocks"] if row["id"] == str(version_id))
    assert pool["target_return"] is None and pool["margin_required"] is None and pool["margin_pass"] is None
    exported = list(csv.DictReader(io.StringIO(client.get("/api/v1/pool/export.csv?include_demo=true").content.decode("utf-8-sig"))))
    row = next(row for row in exported if row["ticker"] == "06049.HK")
    assert row["target_return"] == row["margin_required"] == row["margin_pass"] == ""
    with SessionLocal() as db:
        job = Job(security_id=security_id, kind="financial_update", as_of=AS_OF, request={}, request_hash=uuid.uuid4().hex,
                  idempotency_key=f"p1-threshold-{uuid.uuid4()}", state="published", target_return=Decimal("0.13"), margin_required=Decimal("0.27"))
        db.add(job)
        db.flush()
        version = db.get(ResearchVersion, version_id)
        version.job_id = job.id
        db.commit()
    # A later task's parameters are not the published version's thresholds: with no
    # recorded summary or frozen input the value stays unknown instead of silently
    # borrowing 0.13/0.27 from the job that happened to create the version.
    detail = client.get(f"/api/v1/versions/{version_id}").json()["summary"]
    assert detail["target_return"] is None and detail["margin_required"] is None
    assert detail["threshold_sources"] == {"target_return": None, "margin_required": None}
    pool = next(row for row in client.get("/api/v1/pool?include_demo=true").json()["stocks"] if row["id"] == str(version_id))
    assert pool["target_return"] is None and pool["margin_required"] is None
    assert pool["margin_pass"] is None
