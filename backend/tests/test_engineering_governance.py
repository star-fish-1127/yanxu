"""Focused guards for E01-E10 governance utilities; no business model calculation."""
import importlib.util
import json
import multiprocessing
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'scripts' / f'{name}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dev = load('dev')
tasks = load('task_state')
index = load('module_index')
runner = load('test_runner')
redaction = load('redaction')


def test_module_index_covers_required_modules_and_is_generated():
    rows = index.build()
    assert len(rows) == 14
    assert {'股票池', '标的研究详情', '研究任务', '模型工作台', '财务数据', '估值快照', '投资信号',
            '研究版本', '预测与实际复盘', 'Agent 调用', 'Skill 计算', '系统配置', '数据库迁移', '测试执行器'} == {row['name'] for row in rows}
    finance = next(row for row in rows if row['name'] == '财务数据')
    assert 'backend/app/api/finance.py' in finance['api']
    assert 'backend/app/services/finance_service.py' in finance['services']
    assert 'test_phase2_finance.py' in finance['tests'] and 'finance' in finance['browsers']
    assert index.render(rows) == (ROOT / 'docs/module-index.md').read_text(encoding='utf-8')


def test_task_pause_resume_keeps_valid_steps_and_invalidates_changed_source(tmp_path, monkeypatch):
    monkeypatch.setattr(tasks, 'ROOT', tmp_path)
    monkeypatch.setattr(tasks, 'DIRECTORY', tmp_path / '.project')
    monkeypatch.setattr(tasks, 'STATE', tmp_path / '.project/tasks.json')
    monkeypatch.setattr(tasks, 'LOCK', tmp_path / '.project/tasks.lock')
    source = tmp_path / 'module.py'
    source.write_text('version = 1')
    args = SimpleNamespace(task_id='E07-demo', iteration='E0', step=['develop', 'verify'], file=['module.py'])
    tasks.start(args)
    tasks.transition(SimpleNamespace(task_id=args.task_id, action='step', name='develop'))
    tasks.transition(SimpleNamespace(task_id=args.task_id, action='pause'))
    resumed = tasks.transition(SimpleNamespace(task_id=args.task_id, action='resume'))
    assert resumed['resumed_steps'] == ['develop'] and resumed['pending_steps'] == ['verify']
    source.write_text('version = 2')
    tasks.transition(SimpleNamespace(task_id=args.task_id, action='pause'))
    invalidated = tasks.transition(SimpleNamespace(task_id=args.task_id, action='resume'))
    assert invalidated['invalidated_steps'] == ['develop']
    assert invalidated['pending_steps'] == ['verify', 'develop'] and not invalidated['completed_steps']
    with pytest.raises(SystemExit):
        tasks.transition(SimpleNamespace(task_id=args.task_id, action='complete', evidence=None))
    assert not (tmp_path / '.project/tasks.tmp').exists()


def test_git_clean_does_not_hide_unverified_source(tmp_path, monkeypatch):
    baseline = tmp_path / 'baseline.json'
    monkeypatch.setattr(dev.test_runner, 'fingerprints', lambda: ('fp', {'backend/app/models.py': 'new'}))
    monkeypatch.setattr(dev.test_runner, 'git_changes', lambda root=None: {'available': True, 'files': []})
    monkeypatch.setattr(dev, 'BASELINE', baseline)
    assert dev.unverified_changes()['baseline_status'] == 'missing'
    baseline.write_text(json.dumps({'backend/app/models.py': 'old'}))
    assert dev.unverified_changes()['changed'] == ['backend/app/models.py']


def test_dev_impact_reuses_existing_mapping_and_expands_unknown_files():
    tests, browsers, _, broad = runner.select_incremental(['scripts/dev.py'])
    assert tests == ['test_engineering_governance.py'] and not broad
    tests, browsers, _, _ = runner.select_incremental(['frontend/src/views/PoolView.vue'])
    assert 'unit' in tests and browsers == ['snapshot']
    _, _, _, broad = runner.select_incremental(['backend/app/new_file.py'])
    assert broad and 'test_engineering_governance.py' in runner.BROAD


def test_failed_output_is_short_traceable_and_redacted(tmp_path, monkeypatch):
    run = tmp_path / 'failed-run'
    log = run / 'backend.log'
    log.parent.mkdir()
    log.write_text('\n'.join(f'line-{number}' for number in range(25)) + '\napi_key=very-secret-value')
    result = {'run_id': 'failed-run', 'status': 'failed', 'started_at': '2026-12-14T00:00:00Z',
              'stats': {'tests': 1, 'failures': 1, 'errors': 0, 'skipped': 0},
              'failures': [{'step': 'backend', 'reason': 'api_key=very-secret-value', 'log': str(log)}]}
    (run / 'result.json').write_text(json.dumps(result))
    monkeypatch.setattr(dev, 'RUNS', tmp_path)
    output = dev.errors()
    tail = output['failures'][0]['log_tail']
    assert len(tail.splitlines()) == 20 and 'line-24' in tail and 'line-0' not in tail
    assert 'very-secret-value' not in tail and '<redacted>' in tail
    assert 'very-secret-value' not in json.dumps(output)
    assert output['evidence_path'].endswith('failed-run')


def test_existing_parallelism_and_duplicate_lock_are_preserved():
    source = (ROOT / 'scripts/test_runner.py').read_text(encoding='utf-8')
    assert 'ThreadPoolExecutor(max_workers=3)' in source
    assert 'fcntl.LOCK_EX | fcntl.LOCK_NB' in source
    assert '已有验收正在运行，本次未重复启动。' in source


def test_summary_reports_real_reuse_and_never_invents_tokens(monkeypatch):
    row = {'run_id': 'r1', 'level': 'l2', 'status': 'passed', 'duration_seconds': 2.5,
           'stats': {'tests': 10, 'failures': 0, 'errors': 0, 'skipped': 0},
           'reuse': {'used': True, 'source_run': 'r0', 'reused_tests': 30},
           'resumed_steps': {'backend': 'r0'}, 'timings': {'backend': 1.2}}
    monkeypatch.setattr(dev, 'results', lambda: [row])
    monkeypatch.setitem(sys.modules, 'test_resources', SimpleNamespace(
        cleanup_history=lambda: {'databases': 2, 'directories': 3, 'bytes': 4, 'records': 1}))
    output = dev.summary()
    assert (output['executed'], output['reused'], output['coverage']) == (10, 30, 40)
    assert output['steps_retried'] == 1 and output['actual_duration_seconds'] is None
    assert output['cleanup_history']['databases'] == 2
    assert output['timings']['backend'] == 1.2
    assert output['token_usage'] is None and output['token_status'] == 'unavailable'


def task_paths(root, monkeypatch):
    monkeypatch.setattr(tasks, 'ROOT', root)
    monkeypatch.setattr(tasks, 'DIRECTORY', root / '.project')
    monkeypatch.setattr(tasks, 'STATE', root / '.project/tasks.json')
    monkeypatch.setattr(tasks, 'LOCK', root / '.project/tasks.lock')


def complete(task_id, evidence=None):
    return tasks.transition(SimpleNamespace(task_id=task_id, action='complete', evidence=evidence))


def evidence_file(root, task_id, status='passed', fingerprint=None):
    state = tasks.load()['tasks'][task_id]
    path = root / 'evidence' / f'{task_id}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'status': status, 'task_id': task_id,
                                'source_fingerprint': fingerprint if fingerprint is not None else state['source_fingerprint'],
                                'covered_steps': state['pending_steps'] + list(state['completed_steps'])}))
    return str(path)


def test_complete_requires_current_valid_evidence(tmp_path, monkeypatch):
    root = tmp_path / 'investment-app'
    task_paths(root, monkeypatch)
    source = root / 'module.py'
    source.parent.mkdir(parents=True)
    source.write_text('v1')
    task_id = 'R01-evidence'
    tasks.start(SimpleNamespace(task_id=task_id, iteration='E0', step=['develop'], file=['module.py']))
    tasks.transition(SimpleNamespace(task_id=task_id, action='step', name='develop'))
    with pytest.raises(SystemExit):
        complete(task_id)
    state = tasks.load()['tasks'][task_id]
    assert (state['status'], state['verification']['result']) == ('developed', 'not_run')
    with pytest.raises(SystemExit):
        complete(task_id, evidence_file(root, task_id, 'failed'))
    assert tasks.load()['tasks'][task_id]['verification']['result'] == 'invalid_evidence'
    with pytest.raises(SystemExit):
        complete(task_id, evidence_file(root, task_id, fingerprint='wrong-version'))
    with pytest.raises(SystemExit):
        complete(task_id, str(root / 'evidence/missing.json'))
    result = complete(task_id, evidence_file(root, task_id))
    assert result['status'] == 'completed' and result['verification']['result'] == 'passed'


def test_complete_and_resume_invalidate_only_changed_step_sources(tmp_path, monkeypatch):
    root = tmp_path / 'investment-app'
    task_paths(root, monkeypatch)
    root.mkdir()
    (root / 'one.py').write_text('one-v1')
    (root / 'two.py').write_text('two-v1')
    task_id = 'R01-independent'
    tasks.start(SimpleNamespace(task_id=task_id, iteration='E0', step=['develop', 'verify'], file=['one.py']))
    tasks.transition(SimpleNamespace(task_id=task_id, action='step', name='develop', file=['one.py']))
    tasks.transition(SimpleNamespace(task_id=task_id, action='step', name='verify', file=['two.py']))
    (root / 'one.py').write_text('one-v2')
    tasks.transition(SimpleNamespace(task_id=task_id, action='pause'))
    state = tasks.transition(SimpleNamespace(task_id=task_id, action='resume'))
    assert state['invalidated_steps'] == ['develop'] and list(state['completed_steps']) == ['verify']
    with pytest.raises(SystemExit):
        complete(task_id, evidence_file(root, task_id))
    assert tasks.load()['tasks'][task_id]['pending_steps'] == ['develop']


def _task_worker(payload):
    root, action, task_id = payload
    module = load('task_state')
    root = Path(root)
    module.ROOT = root
    module.DIRECTORY = root / '.project'
    module.STATE = root / '.project/tasks.json'
    module.LOCK = root / '.project/tasks.lock'
    if action == 'start':
        try:
            module.start(SimpleNamespace(task_id=task_id, iteration='E0', step=['develop'], file=[]))
        except SystemExit:
            return 'rejected'
    else:
        module.transition(SimpleNamespace(task_id=task_id, action='pause'))
    return task_id


def test_real_concurrent_create_update_and_duplicate_are_not_lost(tmp_path):
    root = tmp_path / 'investment-app'
    root.mkdir()
    context = multiprocessing.get_context('fork')
    with ProcessPoolExecutor(max_workers=2, mp_context=context) as pool:
        futures = [pool.submit(_task_worker, (str(root), 'start', name)) for name in ('R03-A', 'R03-B')]
        assert {future.result(timeout=10) for future in futures} == {'R03-A', 'R03-B'}
        futures = [pool.submit(_task_worker, (str(root), 'pause', name)) for name in ('R03-A', 'R03-B')]
        assert {future.result(timeout=10) for future in futures} == {'R03-A', 'R03-B'}
        futures = [pool.submit(_task_worker, (str(root), 'start', 'R03-same')) for _ in range(2)]
        assert {future.result(timeout=10) for future in futures} == {'R03-same', 'rejected'}
    state = json.loads((root / '.project/tasks.json').read_text())['tasks']
    assert set(state) == {'R03-A', 'R03-B', 'R03-same'}
    assert state['R03-A']['status'] == state['R03-B']['status'] == 'paused'
    assert state['R03-same']['pending_steps'] == ['develop']


def test_write_failure_preserves_original_state(tmp_path, monkeypatch):
    root = tmp_path / 'investment-app'
    task_paths(root, monkeypatch)
    tasks.start(SimpleNamespace(task_id='R03-write', iteration='E0', step=['develop'], file=[]))
    original = tasks.STATE.read_bytes()
    def fail_replace(*_):
        raise OSError('simulated atomic replace failure')
    monkeypatch.setattr(tasks.os, 'replace', fail_replace)
    with pytest.raises(OSError):
        tasks.transition(SimpleNamespace(task_id='R03-write', action='pause'))
    assert tasks.STATE.read_bytes() == original
    assert json.loads(original)['tasks']['R03-write']['status'] == 'in_progress'


@pytest.mark.parametrize('payload,secrets', [
    ('Authorization: Bearer DUMMY_BEARER\nCookie: session=DUMMY_COOKIE; theme=dark', ['DUMMY_BEARER', 'DUMMY_COOKIE']),
    ({'outer': [{'access_token': 'DUMMY_TOKEN', 'safe': 1}], 'password': 'DUMMY_PASSWORD'}, ['DUMMY_TOKEN', 'DUMMY_PASSWORD']),
    ({'database': 'postgresql://user:DUMMY_DB_PASSWORD@127.0.0.1:5432/test'}, ['DUMMY_DB_PASSWORD']),
    ('first line\ncommand --api-key DUMMY_CLI_KEY\nlast line', ['DUMMY_CLI_KEY']),
], ids=['text', 'nested-array', 'database-url', 'multiline-log'])
def test_redaction_covers_text_nested_array_and_multiline(payload, secrets):
    cleaned = redaction.redact(payload)
    rendered = cleaned if isinstance(cleaned, str) else json.dumps(cleaned)
    assert all(secret not in rendered for secret in secrets)
    assert '<redacted>' in rendered
    if isinstance(payload, dict):
        assert cleaned['outer'][0]['safe'] == 1 if 'outer' in cleaned else True


@pytest.mark.parametrize('executed,reused', [(40, 0), (0, 40), (10, 30)])
def test_execution_reuse_and_coverage_are_separate(executed, reused):
    row = {'stats': {'tests': executed, 'failures': 0, 'errors': 0, 'skipped': 0},
           'reuse': {'used': bool(reused), 'reused_tests': reused}}
    metrics = runner.coverage_stats(row)
    assert metrics['executed'] == executed and metrics['reused'] == reused
    assert metrics['coverage'] == 40


def test_cleanup_history_is_deduplicated_and_current_is_not_cumulative(tmp_path, monkeypatch):
    resources = load('test_resources')
    monkeypatch.setattr(resources, 'HISTORY', tmp_path / 'history.jsonl')
    resources.record_cleanup({'databases': 1, 'directories': 2, 'database_bytes': 10, 'file_bytes': 20, 'kept': []})
    lines = resources.HISTORY.read_text().splitlines()
    resources.HISTORY.write_text('\n'.join([lines[0], lines[0]]) + '\n')
    history = resources.cleanup_history()
    assert history == {'databases': 1, 'directories': 2, 'bytes': 30, 'records': 1}
    assert resources.cleanup_current({'databases': 0, 'directories': 0, 'database_bytes': 0, 'file_bytes': 0})['databases'] == 0
