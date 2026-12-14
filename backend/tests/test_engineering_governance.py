"""Focused guards for E01-E10 governance utilities; no business model calculation."""
import importlib.util
import json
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


def test_git_clean_does_not_hide_unverified_source(monkeypatch):
    monkeypatch.setattr(dev, 'git_changes', lambda: {'available': True, 'added': [], 'modified': [], 'deleted': [], 'untracked': []})
    monkeypatch.setattr(dev.test_runner, 'fingerprints', lambda: ('fp', {'backend/app/models.py': 'new'}))
    monkeypatch.setattr(dev, 'BASELINE', Path('/nonexistent/baseline'))
    # A clean Git worktree with no acceptance baseline is explicitly unknown, not verified.
    assert dev.unverified_changes()['available'] is False
    monkeypatch.setattr(dev, 'BASELINE', Path('/tmp/baseline'))
    monkeypatch.setattr(dev, 'read_json', lambda path, default=None: {'backend/app/models.py': 'old'})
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
              'failures': [{'step': 'backend', 'reason': 'assertion failed', 'log': str(log)}]}
    (run / 'result.json').write_text(json.dumps(result))
    monkeypatch.setattr(dev, 'RUNS', tmp_path)
    output = dev.errors()
    tail = output['failures'][0]['log_tail']
    assert len(tail.splitlines()) == 20 and 'line-24' in tail and 'line-0' not in tail
    assert 'very-secret-value' not in tail and '<redacted>' in tail
    assert output['evidence_path'].endswith('failed-run')


def test_existing_parallelism_and_duplicate_lock_are_preserved():
    source = (ROOT / 'scripts/test_runner.py').read_text(encoding='utf-8')
    assert 'ThreadPoolExecutor(max_workers=3)' in source
    assert 'fcntl.LOCK_EX | fcntl.LOCK_NB' in source
    assert '已有验收正在运行，本次未重复启动。' in source


def test_summary_reports_real_reuse_and_never_invents_tokens(monkeypatch):
    row = {'run_id': 'r1', 'status': 'passed', 'duration_seconds': 2.5,
           'stats': {'tests': 8, 'failures': 0, 'errors': 0, 'skipped': 0},
           'reuse': {'used': True}, 'resumed_steps': {'backend': 'r0'}, 'timings': {'backend': 1.2}}
    monkeypatch.setattr(dev, 'results', lambda: [row])
    output = dev.summary()
    assert output['executed'] == 8 and output['reused'] == 1 and output['reused_steps'] == 1
    assert output['timings']['backend'] == 1.2
    assert output['token_usage'] is None and output['token_status'] == 'not_available'
