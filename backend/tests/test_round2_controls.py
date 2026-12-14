import copy
import json
import threading
import uuid
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Job, ResearchVersion, Security
from app.schemas import JobCreate
from app.services.agent_service import AgentError
from app.services.draft_service import apply_draft
from app.services.job_service import create_job, mark_finished
from app.services.research_service import research_summary
from app.worker import _assert_active, _save_calculated, claim_next
from tests.test_core import post


ROOT = get_settings().investment_root
BASE_CFG = json.loads((ROOT / "保利物业/保利物业输入.json").read_text(encoding="utf-8"))
def v2_values():
    # During tests var_dir is var/test-runs/<id>; parents[1] is production var.
    path = get_settings().var_dir.parents[1] / "versions/157b23f4-4a55-46bf-ab24-dfc426372003/result.json"
    return json.loads(path.read_text(encoding="utf-8"))["summary"]["values"]


def passing_entry(next_review):
    cfg = copy.deepcopy(BASE_CFG)
    cfg["sources"]["todos"] = [{"text": "唯一关键披露", "critical": True, "resolved": True, "next_review": next_review}]
    cfg["deep"]["verify_conditions"] = ["经营条件"]
    cfg["deep"]["verify_next_review"] = next_review
    for item in cfg["lights"]["items"]:
        item["value"] = 1
        item["test"] = '=IF($G{row}>=1,"绿","红")'
    values = dict(v2_values())
    values["concl"] = "可新开仓"
    return cfg, values


@pytest.mark.parametrize("review_date,expected", [
    ("2000-01-01", False),
    (None, False),
    ("永久有效", True),
    ("2026-12-12", True),
    ("2026-12-13", True),
    ("2026-12-11", False),
])
def test_p02_entry_gate_seven_date_states(review_date, expected):
    cfg, values = passing_entry(review_date)
    summary = research_summary(cfg, values, evaluation_date=date(2026, 12, 12))
    assert summary["evidence_pass"] is expected
    assert summary["entry_gate_pass"] is expected
    assert len(summary["entry_gate"]["items"]) == 2


def test_p02_deep_conditions_are_not_ignored():
    cfg, values = passing_entry("永久有效")
    cfg["deep"]["verify_conditions"] = [{"text": "未达标经营条件", "status": "未清", "next_review": "永久有效"}]
    summary = research_summary(cfg, values, evaluation_date=date(2026, 12, 12))
    assert summary["evidence_pass"] is False
    assert "未达标经营条件" in summary["entry_gate"]["failed_items"]


def test_p03_margin_gate_and_comparison_basis_are_explicit():
    cfg, values = passing_entry("永久有效")
    low = research_summary(cfg, values, target_return=0.10, margin_required=0.03, evaluation_date=date(2026, 12, 12))
    high = research_summary(cfg, values, target_return=0.10, margin_required=0.30, evaluation_date=date(2026, 12, 12))
    assert low["max_price"] == high["max_price"]
    assert low["holding"]["target_irr"] == high["holding"]["target_irr"] == 0.10
    assert low["discount_cap"] > high["discount_cap"]
    assert low["margin_pass"] != high["margin_pass"]
    assert low["comparison_basis"] != high["comparison_basis"]
    assert low["comparison_basis"].endswith("target=0.1")


def test_p01_update_maps_only_sourced_driver_and_target():
    cfg = copy.deepcopy(BASE_CFG)
    request = {"kind": "financial_update", "ticker": "06049.HK", "security_name": "保利物业", "as_of": "2026-12-12", "target_return": 0.15, "baseline": cfg}
    draft = {"model": "income", "gaps": [], "facts": [], "sources": [{"id": "S1", "title": "固定公告证据", "reference": "https://example.com/evidence", "locator": "派息政策段", "published_at": "2026-12-01"}], "assumptions": [{"metric": "payout", "period": "2027E", "scenario": "base", "value": "0.45", "unit": "ratio", "reason": "固定草稿：单驱动映射", "source_id": "S1"}]}
    mapped, records = apply_draft(draft, request)
    payout = next(row for row in mapped["deep"]["drivers"] if row["key"] == "payout")
    assert payout["base"][1] == 0.45
    assert mapped["deep"]["holding"]["target_irr"] == 0.15
    assert records[0]["path"] == "deep.drivers.payout.base.2027E"
    assert "agent_evidence" not in mapped
    before = copy.deepcopy(cfg)
    assert all(row == before_row for row, before_row in zip(mapped["deep"]["drivers"], cfg["deep"]["drivers"]) if row["key"] != "payout")


def test_p01_rejects_period_unit_and_whole_baseline_overwrite():
    request = {"kind": "financial_update", "ticker": "06049.HK", "security_name": "保利物业", "as_of": "2026-12-12", "target_return": 0.10, "baseline": copy.deepcopy(BASE_CFG)}
    source = {"id": "S1", "title": "证据", "reference": "https://example.com/e", "locator": "P1", "published_at": "2026-12-01"}
    base = {"model": "income", "gaps": [], "facts": [], "sources": [source], "assumptions": [{"metric": "payout", "period": "2027E", "scenario": "base", "value": "0.45", "unit": "ratio", "reason": "测试", "source_id": "S1"}]}
    with pytest.raises(AgentError) as error:
        apply_draft({**base, "input_config": {}}, request)
    assert error.value.code == "invalid_output"
    bad = copy.deepcopy(base)
    bad["assumptions"][0]["period"] = "2030E"
    with pytest.raises(AgentError) as error:
        apply_draft(bad, request)
    assert error.value.code == "period_mismatch"
    bad = copy.deepcopy(base)
    bad["assumptions"][0]["unit"] = "倍"
    with pytest.raises(AgentError) as error:
        apply_draft(bad, request)
    assert error.value.code == "unit_mismatch"


def create_job_direct(kind="initial"):
    with SessionLocal() as db:
        security = db.scalar(select(Security).where(Security.code == "00116"))
        payload = JobCreate(security_id=security.id, kind=kind, as_of=date(2026, 12, 12), model="income")
        job, _ = create_job(db, payload, f"round2-{uuid.uuid4()}")
        return job.id


def test_p06_cancel_before_final_commit_cannot_create_version(client):
    job_id = create_job_direct()
    claimed = claim_next()
    assert claimed[0] == job_id
    token = claimed[1]
    assert post(client, f"/api/v1/jobs/{job_id}/cancel", {}).json()["state"] == "cancelled"
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        with pytest.raises(AgentError, match="拒绝最终写入"):
            _save_calculated(db, job, token, None, 0.1, 0.2, {}, [], [])
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        assert job.state == "cancelled" and job.version_id is None
        assert db.scalar(select(ResearchVersion).where(ResearchVersion.job_id == job_id)) is None


def test_p06_takeover_blocks_final_commit_and_late_failure():
    job_id = create_job_direct()
    old_token = claim_next()[1]
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        job.run_token = "new-attempt-token"
        job.state = "modeling"
        db.commit()
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        with pytest.raises(AgentError):
            _save_calculated(db, job, old_token, None, 0.1, 0.2, {}, [], [])
        assert mark_finished(db, job, "failed", "timeout", "旧进程迟到失败", True, run_token=old_token) is False
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        assert job.state == "modeling" and job.run_token == "new-attempt-token" and job.version_id is None


def test_p06_concurrent_same_idempotency_key_creates_one_job():
    with SessionLocal() as db:
        security_id = db.scalar(select(Security.id).where(Security.code == "00116"))
    payload = JobCreate(security_id=security_id, kind="initial", as_of=date(2026, 12, 12), model="income")
    key = f"concurrent-{uuid.uuid4()}"
    barrier = threading.Barrier(3)
    results = []
    errors = []
    def submit():
        try:
            with SessionLocal() as db:
                barrier.wait()
                job, duplicate = create_job(db, payload, key)
                results.append((job.id, duplicate))
        except Exception as exc:
            errors.append(exc)
    threads = [threading.Thread(target=submit) for _ in range(2)]
    for thread in threads: thread.start()
    barrier.wait()
    for thread in threads: thread.join()
    assert not errors
    assert len(results) == 2 and len({row[0] for row in results}) == 1
    assert sorted(row[1] for row in results) == [False, True]
