"""Counterexamples from evidence/phase12-recheck-1214, kept as executable assertions."""
from datetime import date
from decimal import Decimal
import uuid

import pytest
from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import Job, ResearchFact, ResearchVersion, ValuationSnapshot
from app.schemas import JobCreate
from app.services.finance_service import compile_selected_facts
from app.services.job_service import create_job
from app.worker import claim_next, process_job
from tests.conftest import post
from tests.test_phase1_recheck_fixes import approve, send
from tests.test_phase1_snapshots import AS_OF, QUOTE_URL, make_published, valid_summary
from tests.test_phase12_remediation import create_source, fact_body


def hist_fact(client, version_id, security_id, source_id, **overrides):
    with SessionLocal() as db:
        version = db.get(ResearchVersion, version_id)
        hist = version.inputs['deep']['hist']
    start, end = {'2024A': ('2024-01-01', '2024-12-31'), '2025A': ('2025-01-01', '2025-12-31')}[hist['year']]
    label = hist['year']
    body = fact_body(security_id, source_id, metric_code='revenue', period_start=start, period_end=end,
        period_label=label, value=str(hist['revenue']), unit='亿元')
    body.update(overrides)
    response = post(client, '/api/v1/finance/facts', body)
    assert response.status_code == 201, response.text
    return response.json()


def test_b01_backfill_and_legacy_share_frozen_binding_gate(client):
    from app.services.jsonutil import hash_json
    version_id, security_id = make_published(summary=valid_summary())
    source_id = create_source(client, security_id)
    wrong = post(client, '/api/v1/finance/facts', fact_body(security_id, source_id, value='5', unit='亿元'))
    assert wrong.status_code == 201
    with SessionLocal() as db:
        version = db.get(ResearchVersion, version_id)
        input_hash = hash_json(version.inputs)
    response = post(client, f'/api/v1/finance/versions/{version_id}/facts/backfill',
        {'fact_id': wrong.json()['id'], 'field_path': 'deep.hist.np', 'role': 'input',
         'review_reason': '2024收入不能解释冻结2025净利', 'expected_input_hash': input_hash})
    assert response.status_code == 422, response.text
    response = post(client, '/api/v1/finance/legacy/repair', {'version_id': str(version_id), 'period_label': '2024A',
        'links': [{'fact_id': wrong.json()['id'], 'field_path': 'legacy.revenue', 'role': 'input',
                   'converted_value': '999', 'conversion': {'server_must_not_trust': 999}}], 'review_reason': '不可编译字段只能留候选'})
    assert response.status_code == 422, response.text
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(ResearchFact)) == 0

    good = hist_fact(client, version_id, security_id, source_id)
    payload = {'fact_id': good['id'], 'field_path': 'deep.hist.revenue', 'role': 'input',
               'review_reason': '同一来源、期间和冻结值的正确补录', 'expected_input_hash': input_hash}
    first = post(client, f'/api/v1/finance/versions/{version_id}/facts/backfill', payload)
    assert first.status_code == 201, first.text
    second = post(client, f'/api/v1/finance/versions/{version_id}/facts/backfill', payload)
    assert second.status_code == 201 and second.json()['created'] is False
    repaired = post(client, '/api/v1/finance/legacy/repair', {'version_id': str(version_id), 'period_label': good['period_label'],
        'links': [{'fact_id': good['id'], 'field_path': 'deep.hist.revenue', 'role': 'input', 'converted_value': '999'}]})
    assert repaired.status_code == 200 and repaired.json()['created_count'] == 0 and repaired.json()['deduplicated'] is False
    repeated = post(client, '/api/v1/finance/legacy/repair', {'version_id': str(version_id), 'period_label': good['period_label'],
        'links': [{'fact_id': good['id'], 'field_path': 'deep.hist.revenue', 'role': 'input', 'converted_value': '999'}]})
    assert repeated.json()['created_count'] == 0 and repeated.json()['deduplicated'] is True
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(ResearchFact)) == 1
        link = db.scalar(select(ResearchFact))
        assert Decimal(str(link.converted_value)) != Decimal('999')


def test_b01_adjusted_and_hong_kong_cutoff_semantics(client):
    version_id, security_id = make_published(summary=valid_summary())
    source_id = create_source(client, security_id)
    adjusted = hist_fact(client, version_id, security_id, source_id, basis='adjusted')
    with SessionLocal() as db:
        cfg = {'deep': {'hist': {'year': '2025A', 'revenue': 0}}}
        with pytest.raises(ValueError, match='fact_basis_mismatch'):
            compile_selected_facts(db, security_id, [{'fact_id': adjusted['id'], 'field_path': 'deep.hist.revenue'}], cfg, date(2026, 12, 13))
    instants = ('2026-03-30T23:30:00+00:00', '2026-03-31T07:30:00+08:00')
    for instant in instants:
        fact = hist_fact(client, version_id, security_id, source_id, disclosed_at=instant,
                         known_at='2026-03-31T10:30:00+08:00')
        assert fact['verification_status'] == 'verified'
    historical = post(client, '/api/v1/finance/facts', fact_body(security_id, source_id,
        disclosed_at='2025-03-31T10:00:00+08:00', known_at='2025-03-31T10:05:00+08:00'))
    # Source publication is deliberately later than the 2024 report, but this source
    # itself was published in 2026; use a matching historical source for the old report.
    assert historical.status_code == 422
    old_source = create_source(client, security_id, published_at='2025-03-31', title='2024年度报告')
    historical = post(client, '/api/v1/finance/facts', fact_body(security_id, old_source,
        disclosed_at='2025-03-31T10:00:00+08:00', known_at='2025-03-31T10:05:00+08:00'))
    assert historical.status_code == 201


def test_a03_a06_threshold_canonicalization_and_reused_snapshot_reference(client):
    version_id, security_id = make_published(summary=valid_summary())
    first = send(client, version_id, security_id, goal='0.10', margin='0.20')
    process_job(*claim_next())
    with SessionLocal() as db:
        snapshot = db.scalar(select(ValuationSnapshot).where(ValuationSnapshot.job_id == uuid.UUID(first.json()['job_id'])))
        snapshot_id = snapshot.id
    assert approve(client, snapshot_id).status_code == 200
    same = send(client, version_id, security_id, goal='0.1', margin='0.2')
    assert same.json()['deduplicated'] is True and same.json()['job_id'] == first.json()['job_id']
    changed = send(client, version_id, security_id, goal='0.11', margin='0.20')
    assert changed.status_code == 422 and changed.json()['detail']['code'] == 'snapshot_threshold_immutable'

    # Force the uniqueness-conflict branch (completed-job dedupe disabled) to prove
    # that a replay adopts the winner's terminal state and snapshot reference.
    with SessionLocal() as db:
        original = db.get(Job, uuid.UUID(first.json()['job_id']))
        original.state = 'published'
        db.commit()
        payload = JobCreate(security_id=security_id, kind='market_snapshot', as_of=AS_OF,
            target_return=Decimal('0.1'), margin_required=Decimal('0.2'), base_version_id=version_id,
            quote={'price': '24.0', 'quoted_at': '2026-12-13T09:30:00+08:00',
                   'source_url': QUOTE_URL, 'source_title': 'P1 隔离副本验收报价'})
        replay, duplicate = create_job(db, payload, 'recheck-replay-0001', deduplicate_completed=False)
        db.commit()
        assert not duplicate
        replay_id = replay.id
    claimed = claim_next()
    assert claimed and claimed[0] == replay_id
    process_job(*claimed)
    detail = client.get(f'/api/v1/jobs/{replay_id}').json()
    assert detail['state'] == 'published' and detail['snapshot_id'] == str(snapshot_id)
    with SessionLocal() as db:
        assert db.get(Job, replay_id).request['reused_snapshot_id'] == str(snapshot_id)
