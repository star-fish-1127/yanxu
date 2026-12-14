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
           'stats': {'tests': 40, 'failures': 0, 'errors': 0, 'skipped': 0},
           'execution_stats': {'tests': 10, 'failures': 0, 'errors': 0, 'skipped': 0},
           'reuse_stats': {'tests': 30, 'failures': 0, 'errors': 0, 'skipped': 0},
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


def evidence_file(root, task_id, status='passed', fingerprint=None, automated=True):
    state = tasks.load()['tasks'][task_id]
    path = root / 'evidence' / f'{task_id}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {'status': status, 'task_id': task_id,
            'source_fingerprint': fingerprint if fingerprint is not None else state['source_fingerprint'],
            'covered_steps': state['pending_steps'] + list(state['completed_steps'])}
    if automated:
        (path.parent / 'valid.xml').write_text(
            '<testsuite tests="1" failures="0" errors="0" skipped="0"><testcase classname="tests.test_ok" name="ok"/></testsuite>')
        data.update(junit='valid.xml', metrics={'executed': 1, 'reused': 0, 'coverage': 1, 'failed': 0, 'skipped': 0})
    path.write_text(json.dumps(data))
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
    row = {'status': 'passed',
           'stats': {'tests': executed + reused, 'failures': 0, 'errors': 0, 'skipped': 0},
           'execution_stats': {'tests': executed, 'failures': 0, 'errors': 0, 'skipped': 0},
           'reuse_stats': {'tests': reused, 'failures': 0, 'errors': 0, 'skipped': 0},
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


def _f01_task(root, task_id, step='verify'):
    root.mkdir(exist_ok=True)
    (root / 'module.py').write_text('v1')
    tasks.start(SimpleNamespace(task_id=task_id, iteration='E0', step=[step], file=['module.py']))
    tasks.transition(SimpleNamespace(task_id=task_id, action='step', name=step))


def test_f01_automated_evidence_requires_consistent_real_junit(tmp_path, monkeypatch):
    root = tmp_path / 'investment-app'
    task_paths(root, monkeypatch)
    _f01_task(root, 'F01-main')
    evidence = Path(evidence_file(root, 'F01-main'))
    original = json.loads(evidence.read_text())
    for mutation in ('failed-summary', 'missing-junit', 'failed-junit', 'wrong-task', 'old-fingerprint', 'missing-stats', 'all-skipped'):
        data = dict(original)
        data['metrics'] = dict(original['metrics'])
        if mutation == 'failed-summary':
            data['metrics']['failed'] = 1
        elif mutation == 'missing-junit':
            data['junit'] = 'missing.xml'
        elif mutation == 'failed-junit':
            (evidence.parent / 'valid.xml').write_text('<testsuite tests="1" failures="1" errors="0" skipped="0"><testcase classname="tests.test_ok"><failure/></testcase></testsuite>')
        elif mutation == 'wrong-task':
            data['task_id'] = 'other'
        elif mutation == 'old-fingerprint':
            data['source_fingerprint'] = 'old'
        elif mutation == 'missing-stats':
            data['metrics'].pop('coverage')
        elif mutation == 'all-skipped':
            data['metrics'].update(executed=0, reused=1, skipped=1)
            (evidence.parent / 'valid.xml').write_text('<testsuite tests="1" failures="0" errors="0" skipped="1"><testcase classname="tests.test_ok"><skipped/></testcase></testsuite>')
        evidence.write_text(json.dumps(data))
        with pytest.raises(SystemExit):
            complete('F01-main', str(evidence))
        state = tasks.load()['tasks']['F01-main']
        assert state['status'] == 'developed' and list(state['completed_steps']) == ['verify']
        if mutation in ('failed-junit', 'all-skipped'):
            evidence.write_text(json.dumps(original))
            (evidence.parent / 'valid.xml').write_text('<testsuite tests="1" failures="0" errors="0" skipped="0"><testcase classname="tests.test_ok"/></testsuite>')
    complete('F01-main', evidence_file(root, 'F01-main'))
    assert tasks.load()['tasks']['F01-main']['status'] == 'completed'


def test_f01_source_invalidation_and_pure_document_evidence(tmp_path, monkeypatch):
    root = tmp_path / 'investment-app'
    task_paths(root, monkeypatch)
    _f01_task(root, 'F01-source')
    (root / 'module.py').write_text('v2')
    with pytest.raises(SystemExit):
        complete('F01-source', evidence_file(root, 'F01-source'))
    assert tasks.load()['tasks']['F01-source']['pending_steps'] == ['verify']
    _f01_task(root, 'F01-document', 'document')
    result = complete('F01-document', evidence_file(root, 'F01-document', automated=False))
    assert result['status'] == 'completed' and result['verification']['result'] == 'passed'


@pytest.mark.parametrize('case_id,xml,metrics,allowed', [
    ('G01-01', '<testsuite tests="2" failures="0" errors="0" skipped="0"><testcase/><testcase/></testsuite>',
     {'executed': 2, 'reused': 0, 'coverage': 2, 'failed': 0, 'skipped': 0}, True),
    ('G01-02', '<testsuites tests="3" failures="0" errors="0" skipped="0"><testsuite tests="1" failures="0" errors="0" skipped="0"><testcase/></testsuite><testsuite tests="2" failures="0" errors="0" skipped="0"><testcase/><testcase/></testsuite></testsuites>',
     {'executed': 3, 'reused': 0, 'coverage': 3, 'failed': 0, 'skipped': 0}, True),
    ('G01-03', '<testsuites><testsuite tests="1" failures="0" errors="0" skipped="0"><testcase/></testsuite><testsuite tests="1" failures="1" errors="0" skipped="0"><testcase><failure/></testcase></testsuite></testsuites>',
     {'executed': 2, 'reused': 0, 'coverage': 2, 'failed': 0, 'skipped': 0}, False),
    ('G01-04', '<testsuite tests="1" failures="0" errors="0" skipped="0"><testcase><failure/></testcase></testsuite>',
     {'executed': 1, 'reused': 0, 'coverage': 1, 'failed': 0, 'skipped': 0}, False),
    ('G01-05', '<testsuite tests="1" failures="0" errors="1" skipped="0"><testcase><error/></testcase></testsuite>',
     {'executed': 1, 'reused': 0, 'coverage': 1, 'failed': 0, 'skipped': 0}, False),
    ('G01-06', '<testsuite tests="2" failures="0" errors="0" skipped="0"><testcase/></testsuite>',
     {'executed': 1, 'reused': 0, 'coverage': 1, 'failed': 0, 'skipped': 0}, False),
    ('G01-07', '<testsuites><testsuite tests="3" failures="0" errors="0" skipped="0"><testcase/><testsuite tests="2" failures="0" errors="0" skipped="0"><testcase/><testcase/></testsuite></testsuite></testsuites>',
     {'executed': 3, 'reused': 0, 'coverage': 3, 'failed': 0, 'skipped': 0}, True),
    ('G01-08-empty', '<testsuite tests="0" failures="0" errors="0" skipped="0"></testsuite>',
     {'executed': 0, 'reused': 0, 'coverage': 0, 'failed': 0, 'skipped': 0}, False),
    ('G01-08-skipped', '<testsuite tests="1" failures="0" errors="0" skipped="1"><testcase><skipped/></testcase></testsuite>',
     {'executed': 0, 'reused': 1, 'coverage': 1, 'failed': 0, 'skipped': 1}, False),
    ('G01-08-corrupt', '<testsuite', {'executed': 1, 'reused': 0, 'coverage': 1, 'failed': 0, 'skipped': 0}, False),
])
def test_g01_real_task_completion_validates_all_junit_cases(tmp_path, monkeypatch, case_id, xml, metrics, allowed):
    root = tmp_path / 'investment-app'
    task_paths(root, monkeypatch)
    _f01_task(root, case_id)
    evidence = Path(evidence_file(root, case_id))
    data = json.loads(evidence.read_text())
    data['metrics'] = metrics
    evidence.write_text(json.dumps(data))
    (evidence.parent / 'valid.xml').write_text(xml)
    if allowed:
        assert complete(case_id, str(evidence))['status'] == 'completed'
    else:
        with pytest.raises(SystemExit):
            complete(case_id, str(evidence))
        assert tasks.load()['tasks'][case_id]['status'] != 'completed'


def test_f02_special_authentication_and_task_persistence_are_redacted(tmp_path, monkeypatch, capsys):
    assert 'abc+DUMMY' not in redaction.redact_text('Authorization: Bearer abc+DUMMY')
    basic = 'Authorization: Basic abc/DUMMY=='
    assert 'abc/DUMMY==' not in redaction.redact_text(basic)
    root = tmp_path / 'investment-app'
    task_paths(root, monkeypatch)
    tasks.start(SimpleNamespace(task_id='F02-task', iteration='E0', step=['verify'], file=[]))
    tasks.transition(SimpleNamespace(task_id='F02-task', action='fail',
                                     blocker='Authorization: Bearer abc+DUMMY; ordinary assertion preserved'))
    raw = tasks.STATE.read_text()
    assert 'abc+DUMMY' not in raw and 'ordinary assertion preserved' in raw
    monkeypatch.setattr(sys, 'argv', ['task_state.py', 'status', 'F02-task'])
    tasks.main()
    output = capsys.readouterr().out
    assert 'abc+DUMMY' not in output and 'ordinary assertion preserved' in output


def test_f02_dev_error_summary_and_verify_outputs_are_redacted(monkeypatch):
    secret = 'Authorization: Basic abc/DUMMY=='
    row = {'run_id': 'secret-run', 'status': 'failed', 'stats': {'tests': 1},
           'failures': [{'step': 'backend', 'reason': secret, 'log': '/missing'}]}
    monkeypatch.setattr(dev, 'results', lambda: [row])
    assert 'abc/DUMMY==' not in json.dumps(dev.errors())
    assert 'abc/DUMMY==' not in json.dumps(dev.summary())
    monkeypatch.setattr(dev.subprocess, 'run', lambda *a, **k: SimpleNamespace(returncode=1, stdout=secret, stderr=''))
    monkeypatch.setattr(dev, 'results', lambda: [])
    _, output = dev.verify(SimpleNamespace(args=['l1']))
    assert 'abc/DUMMY==' not in json.dumps(output)


def _f04_runtime(tmp_path, monkeypatch, frontend=False):
    root = tmp_path / 'runner-project'
    backend = root / 'backend'
    (root / '.venv/bin').mkdir(parents=True)
    backend.mkdir()
    python = root / '.venv/bin/python'
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    python.chmod(0o755)
    (backend / 'tests').mkdir()
    (backend / 'tests/__init__.py').write_text('')
    (backend / 'tests/test_sample.py').write_text(
        'import pytest\n@pytest.mark.parametrize("n", range(40))\ndef test_ok(n): assert True\n')
    out = root / 'acceptance'
    monkeypatch.setattr(runner, 'ROOT', root)
    monkeypatch.setattr(runner, 'BACKEND', backend)
    monkeypatch.setattr(runner, 'OUT_ROOT', out)
    monkeypatch.setattr(runner, 'UNIT_TEST_FILES', {'test_sample.py'})
    monkeypatch.setattr(runner, 'fingerprints', lambda: ('fp', {}))
    monkeypatch.setattr(runner, 'resolve_changes', lambda *a, **k: ([], '隔离样本无变化', {
        'baseline': {}, 'baseline_status': 'valid', 'git': {'available': True, 'files': []}}))
    monkeypatch.setattr(runner, 'select_incremental', lambda changed: (['unit'], [], frontend, False))
    monkeypatch.setattr(dev, 'RUNS', out)
    monkeypatch.setattr(dev, 'test_runner', runner)
    return root, backend, out


def _f04_run(out, monkeypatch, fresh=False):
    argv = ['test_runner.py', 'l2'] + (['--no-reuse'] if fresh else [])
    monkeypatch.setattr(sys, 'argv', argv)
    code = runner.main()
    path = max(out.glob('*-l2'), key=lambda item: item.name) / 'result.json'
    return code, json.loads(path.read_text()), path.parent


def test_f03_failed_latest_blocks_older_success_with_same_fingerprint(tmp_path, monkeypatch):
    _, backend, out = _f04_runtime(tmp_path, monkeypatch)
    code, first, _ = _f04_run(out, monkeypatch)
    assert code == 0 and first['metrics']['coverage'] == 40
    (backend / 'tests/test_fail.py').write_text('def test_fail(): assert False\n')
    monkeypatch.setattr(runner, 'UNIT_TEST_FILES', {'test_sample.py', 'test_fail.py'})
    code, failed, _ = _f04_run(out, monkeypatch)
    assert code == 1 and failed['metrics']['failed'] == 1
    monkeypatch.setattr(runner, 'UNIT_TEST_FILES', {'test_sample.py'})
    assert runner.find_reuse('l2', ['unit'], [], False, 'fp') is None


def test_f04_real_executor_full_reuse_subset_and_dev_summary(tmp_path, monkeypatch):
    _, backend, out = _f04_runtime(tmp_path, monkeypatch)
    code, first, _ = _f04_run(out, monkeypatch)
    assert code == 0 and (first['metrics']['executed'], first['metrics']['reused'], first['metrics']['coverage']) == (40, 0, 40)
    impact = dev.impact()
    code, reused, _ = _f04_run(out, monkeypatch)
    assert code == 0 and reused['status'] == 'reused'
    assert (reused['metrics']['executed'], reused['metrics']['reused'], reused['metrics']['coverage']) == (0, 40, 40)
    assert impact['backend_tests'] == ['test_sample.py'] and impact['reuse_source'] == reused['reuse']['source_run']
    summary = dev.summary()
    assert (summary['executed'], summary['reused'], summary['coverage']) == (0, 40, 40)
    (backend / 'tests/test_extra.py').write_text(
        'import pytest\n@pytest.mark.parametrize("n", range(5))\ndef test_extra(n): assert True\n')
    monkeypatch.setattr(runner, 'UNIT_TEST_FILES', {'test_sample.py', 'test_extra.py'})
    code, larger, larger_dir = _f04_run(out, monkeypatch)
    assert code == 0 and larger['metrics']['executed'] == 45
    monkeypatch.setattr(runner, 'UNIT_TEST_FILES', {'test_sample.py'})
    code, subset, _ = _f04_run(out, monkeypatch)
    assert code == 0 and subset['metrics']['reused'] == 40 and subset['metrics']['coverage'] == 40
    (larger_dir / 'logs/backend.xml').write_text('corrupt')
    assert runner.find_reuse('l2', ['unit'], [], False, 'fp') is None


def test_f04_backend_resume_only_frontend_executes(tmp_path, monkeypatch):
    _, _, out = _f04_runtime(tmp_path, monkeypatch, frontend=True)
    original = runner.run_step
    frontend_exit = {'code': 1}
    def controlled(name, command, cwd, log_dir, env=None):
        if name == 'frontend-unit':
            (log_dir / 'frontend-unit.log').write_text('controlled frontend result')
            return {'name': name, 'exit_code': frontend_exit['code'], 'duration_seconds': 0.01,
                    'log': str(log_dir / 'frontend-unit.log'), 'command': []}
        return original(name, command, cwd, log_dir, env)
    monkeypatch.setattr(runner, 'run_step', controlled)
    code, failed, _ = _f04_run(out, monkeypatch)
    assert code == 1 and failed['metrics']['executed'] == 40 and failed['metrics']['coverage'] == 0
    frontend_exit['code'] = 0
    code, resumed, _ = _f04_run(out, monkeypatch)
    assert code == 0 and (resumed['metrics']['executed'], resumed['metrics']['reused'], resumed['metrics']['coverage']) == (0, 40, 40)
    assert resumed['executed_steps'] == ['frontend-unit']
    assert resumed['metrics']['steps_reused'] == 1 and resumed['metrics']['retry_count'] == 1
    summary = dev.summary()
    assert (summary['executed'], summary['reused'], summary['coverage']) == (0, 40, 40)


def test_f04_partial_retry_preserves_raw_and_combined_reports(tmp_path, monkeypatch):
    _, backend, out = _f04_runtime(tmp_path, monkeypatch)
    (backend / 'tests/test_pass.py').write_text(
        'import pytest\n@pytest.mark.parametrize("n", range(30))\ndef test_pass(n): assert True\n')
    (backend / 'tests/test_retry.py').write_text(
        'import pytest\nfrom pathlib import Path\n@pytest.mark.parametrize("n", range(10))\n'
        'def test_retry(n): assert not Path("FAIL").exists()\n')
    monkeypatch.setattr(runner, 'UNIT_TEST_FILES', {'test_pass.py', 'test_retry.py'})
    (backend / 'FAIL').write_text('fail the first attempt')
    code, failed, _ = _f04_run(out, monkeypatch)
    assert code == 1 and failed['metrics']['executed'] == 40 and failed['metrics']['coverage'] == 0
    (backend / 'FAIL').unlink()
    code, retried, retried_dir = _f04_run(out, monkeypatch)
    assert code == 0 and (retried['metrics']['executed'], retried['metrics']['reused'], retried['metrics']['coverage']) == (10, 30, 40)
    assert retried['metrics']['retry_count'] == 1 and retried['continued_backend_files'] == ['test_pass.py']
    assert runner.junit_measure(retried_dir / 'logs/backend-retry.xml')[0]['tests'] == 10
    assert runner.junit_measure(retried_dir / 'logs/backend.xml')[0]['tests'] == 40
    summary = dev.summary()
    assert (summary['executed'], summary['reused'], summary['coverage']) == (10, 30, 40)


def test_g02_real_retry_chain_without_reusable_steps_and_new_task(tmp_path, monkeypatch):
    _, backend, out = _f04_runtime(tmp_path, monkeypatch)
    (backend / 'tests/test_sample.py').write_text(
        'import pytest\nfrom pathlib import Path\n@pytest.mark.parametrize("n", range(40))\n'
        'def test_ok(n): assert not Path("FAIL").exists()\n')
    (backend / 'FAIL').write_text('fail twice')
    code, first, _ = _f04_run(out, monkeypatch)
    assert code == 1 and (first['metrics']['retry_count'], first['metrics']['attempt_count']) == (0, 1)
    code, second, _ = _f04_run(out, monkeypatch)
    assert code == 1 and (second['metrics']['retry_count'], second['metrics']['attempt_count']) == (1, 2)
    assert first['metrics']['steps_reused'] == second['metrics']['steps_reused'] == 0
    (backend / 'FAIL').unlink()
    code, third, third_dir = _f04_run(out, monkeypatch)
    assert code == 0 and (third['metrics']['retry_count'], third['metrics']['attempt_count']) == (2, 3)
    assert third['metrics']['steps_reused'] == 0
    assert '实际重试 2' in (third_dir / 'summary.md').read_text()
    summary = dev.summary()
    assert (summary['retry_count'], summary['attempt_count']) == (2, 3)
    (backend / 'tests/test_extra.py').write_text(
        'import pytest\n@pytest.mark.parametrize("n", range(5))\ndef test_extra(n): assert True\n')
    monkeypatch.setattr(runner, 'UNIT_TEST_FILES', {'test_sample.py', 'test_extra.py'})
    code, independent, _ = _f04_run(out, monkeypatch)
    assert code == 0 and (independent['metrics']['retry_count'], independent['metrics']['attempt_count']) == (0, 1)


def test_g02_forced_fresh_single_retry_and_legacy_unavailable(tmp_path, monkeypatch):
    _, backend, out = _f04_runtime(tmp_path, monkeypatch)
    (backend / 'tests/test_sample.py').write_text(
        'import pytest\nfrom pathlib import Path\n@pytest.mark.parametrize("n", range(40))\n'
        'def test_ok(n): assert not Path("FAIL").exists()\n')
    (backend / 'FAIL').write_text('fail')
    code, first, _ = _f04_run(out, monkeypatch)
    assert code == 1 and first['metrics']['retry_count'] == 0
    code, fresh, _ = _f04_run(out, monkeypatch, fresh=True)
    assert code == 1 and (fresh['metrics']['retry_count'], fresh['metrics']['attempt_count']) == (0, 1)
    (backend / 'FAIL').unlink()
    code, retried, retried_dir = _f04_run(out, monkeypatch)
    assert code == 0 and (retried['metrics']['retry_count'], retried['metrics']['attempt_count']) == (1, 2)
    assert '实际重试 1' in (retried_dir / 'summary.md').read_text()
    (backend / 'tests/test_extra.py').write_text('def test_extra(): assert True\n')
    monkeypatch.setattr(runner, 'UNIT_TEST_FILES', {'test_sample.py', 'test_extra.py'})
    (backend / 'FAIL').write_text('legacy failure')
    code, legacy, legacy_dir = _f04_run(out, monkeypatch)
    assert code == 1 and legacy['metrics']['retry_count'] == 0
    legacy_data = json.loads((legacy_dir / 'result.json').read_text())
    legacy_data.pop('retry_count')
    (legacy_dir / 'result.json').write_text(json.dumps(legacy_data))
    code, unknown, unknown_dir = _f04_run(out, monkeypatch)
    assert code == 1 and unknown['metrics']['retry_count'] == 'unavailable'
    assert unknown['metrics']['attempt_count'] == 'unavailable'
    assert '实际重试 unavailable' in (unknown_dir / 'summary.md').read_text()
    assert dev.summary()['retry_count'] == 'unavailable'


def test_independent_alpha_and_beta_tasks_do_not_share_retry_count(tmp_path, monkeypatch):
    root, backend, out = _f04_runtime(tmp_path, monkeypatch)
    (root / 'alpha.py').write_text('alpha = 1\n')
    (root / 'beta.py').write_text('beta = 1\n')
    (backend / 'tests/test_alpha.py').write_text('def test_alpha(): assert False\n')
    (backend / 'tests/test_beta.py').write_text('def test_beta(): assert True\n')
    monkeypatch.setattr(runner, 'UNIT_TEST_FILES', {'test_alpha.py', 'test_beta.py'})
    task = {'fingerprint': 'alpha-fp', 'changed': ['alpha.py'], 'test': 'test_alpha.py'}
    monkeypatch.setattr(runner, 'fingerprints', lambda: (task['fingerprint'], {}))
    monkeypatch.setattr(runner, 'resolve_changes', lambda *a, **k: (list(task['changed']), '独立临时任务', {
        'baseline': {}, 'baseline_status': 'valid', 'git': {'available': True, 'files': list(task['changed'])}}))
    monkeypatch.setattr(runner, 'select_incremental', lambda changed: ([task['test']], [], False, False))
    code, alpha, _ = _f04_run(out, monkeypatch)
    assert code == 1 and alpha['metrics']['retry_count'] == 0
    task.update(fingerprint='beta-fp', changed=['beta.py'], test='test_beta.py')
    code, beta, _ = _f04_run(out, monkeypatch)
    assert code == 0 and beta['status'] == 'passed'
    assert (beta['metrics']['retry_count'], beta['metrics']['attempt_count']) == (0, 1)
    assert beta['metrics']['steps_reused'] == 0 and beta['resumed_steps'] == {}
    assert beta['continued_backend_files'] == []
    assert dev.summary()['retry_count'] == 0
