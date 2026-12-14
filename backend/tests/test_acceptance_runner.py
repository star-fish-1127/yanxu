"""Unit guards for incremental selection; no model calculation is mocked in product tests.

These are the review-1214-acceptance runner counterexamples kept as assertions:
P0-01 mixed changes keep the unit set *and* the finance files (unit never swallows them);
P0-02 the baseline only advances over coverage a passed run really executed, so an L1
run or a failed run cannot clear a pending finance change, and deletions count as changes;
P1-01/P1-02 view/Skill changes reach browser/model-parity checks and the fingerprint list
contains the real frozen samples, backend dependencies and frontend build configs.
"""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest


spec = importlib.util.spec_from_file_location('acceptance_runner', Path(__file__).parents[2] / 'scripts/test_runner.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

FINANCE = 'backend/app/services/finance_service.py'


def test_incremental_mapping_is_targeted():
    tests, browsers, frontend, broad = runner.select_incremental([FINANCE])
    assert 'test_phase2_finance.py' in tests and 'test_recheck_1214.py' in tests
    assert 'test_round3_simulations.py' not in tests and not broad
    assert frontend and not browsers


def test_unknown_backend_change_expands_scope():
    tests, _, frontend, broad = runner.select_incremental(['backend/app/new_unknown.py'])
    assert broad and frontend
    assert set(runner.BROAD).issubset(tests)


def test_frontend_mapping_retains_real_browser_checks():
    _, browsers, frontend, _ = runner.select_incremental(['frontend/src/views/ResearchDetail.vue'])
    assert frontend and {'research', 'snapshot', 'finance', 'e2e'} <= set(browsers)


def test_same_fingerprint_failure_blocks_older_reuse(monkeypatch):
    failed = {'status': 'failed', 'fingerprint': 'abc'}
    passed = {'status': 'passed', 'fingerprint': 'abc', 'scope': {'backend_tests': ['unit'], 'backend_test_files': list(runner.UNIT_TEST_FILES), 'browser': [], 'frontend': True}, 'run_id': 'old'}
    monkeypatch.setattr(runner, 'previous_results', lambda: [failed, passed])
    assert runner.find_reuse('l1', ['unit'], [], True, 'abc') is None


def test_p0_01_unit_never_swallows_explicitly_selected_files():
    """A mixed change must keep 26 unit cases and the finance files in one plan."""
    expanded = runner.expand_tests(['unit', 'test_phase2_finance.py', 'test_phase12_remediation.py',
                                   'test_recheck_1214.py', 'test_phase12_joint.py'])
    assert set(runner.UNIT_TEST_FILES) <= expanded
    assert {'test_phase2_finance.py', 'test_phase12_remediation.py', 'test_recheck_1214.py', 'test_phase12_joint.py'} <= expanded
    assert len(expanded) == len(runner.UNIT_TEST_FILES) + 4
    tests, _, _, _ = runner.select_incremental(['scripts/test_runner.py', FINANCE])
    assert set(runner.expand_tests(tests)) >= set(runner.UNIT_TEST_FILES) | {'test_phase2_finance.py'}


def test_p0_02_l1_or_failed_run_cannot_clear_finance_baseline():
    hashes = {FINANCE: 'new-hash', 'frontend/src/views/FinanceView.vue': 'hash-2'}
    baseline = {FINANCE: 'old-hash', 'frontend/src/views/FinanceView.vue': 'old-hash-2'}
    unit_only = set(runner.UNIT_TEST_FILES)
    # L1 (unit only) or a failed business run must leave the finance change pending.
    assert FINANCE not in runner.covered_changes(hashes, unit_only, set(), False, baseline)
    assert 'frontend/src/views/FinanceView.vue' not in runner.covered_changes(hashes, unit_only, set(), False, baseline)
    finance_files = set(runner.expand_tests(runner.select_incremental([FINANCE])[0]))
    assert FINANCE in runner.covered_changes(hashes, finance_files, set(), True, baseline)
    # The page change additionally needs its browser checks, not just a successful build.
    assert 'frontend/src/views/FinanceView.vue' not in runner.covered_changes(hashes, finance_files, set(), True, baseline)
    assert 'frontend/src/views/FinanceView.vue' in runner.covered_changes(hashes, finance_files, {'forms', 'finance', 'e2e'}, True, baseline)


def test_p0_02_deleted_file_is_a_change_and_can_be_cleared_after_its_scope_runs():
    hashes = {'frontend/src/App.vue': 'hash-2'}
    baseline = {FINANCE: 'gone-hash', 'frontend/src/App.vue': 'hash-2'}
    finance_files = set(runner.expand_tests(runner.select_incremental([FINANCE])[0]))
    covered = runner.covered_changes(hashes, finance_files, set(), True, baseline)
    assert FINANCE in covered  # deleted finance change is covered once its scope really ran
    baseline = runner.advance_baseline(baseline, hashes, covered)
    assert baseline[FINANCE] is None and 'frontend/src/App.vue' in baseline


def test_p1_02_release_never_reuses_and_fingerprint_contains_real_inputs(monkeypatch):
    monkeypatch.setattr(runner, 'previous_results', lambda: [{'status': 'passed', 'fingerprint': 'fp',
        'scope': {'planned_backend_tests': runner.all_tests(), 'backend_test_files': runner.all_tests(), 'browser': [], 'frontend': True}, 'run_id': 'old'}])
    assert runner.find_reuse('l4', runner.all_tests(), [], True, 'fp') is None
    _, hashes = runner.fingerprints()
    expected = {'../保利物业/保利物业输入.json', '../网易/网易输入.json', '../中海油/中海油输入.json',
                'backend/requirements.txt', 'frontend/vite.config.ts', 'frontend/tsconfig.json', 'frontend/playwright.config.ts',
                'var/versions/157b23f4-4a55-46bf-ab24-dfc426372003/保利物业输入.json'}
    assert {name for name in expected if (runner.ROOT / name).exists()} <= set(hashes)
    assert not any('网易 NetEase' in name for name in hashes)


def test_p1_01_skill_and_view_changes_expand_scope():
    tests, _, frontend, _ = runner.select_incremental(['../.skills/hk-deep-research/scripts/recalc.py'])
    assert {'test_simulation_parity.py', 'test_round3_simulations.py'} <= set(tests) and frontend
    tests, browsers, frontend, _ = runner.select_incremental(['frontend/src/views/PoolView.vue'])
    assert frontend and 'unit' in tests and browsers


def test_junit_report_reads_actual_files_and_stats(tmp_path):
    xml = tmp_path / 'backend.xml'
    xml.write_text('<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="pytest" errors="0" failures="0" skipped="0" tests="3" time="1.0">'
        '<testcase classname="tests.test_core" name="t1" time="0.1"/><testcase classname="tests.test_core" name="t2" time="0.2"/>'
        '<testcase classname="tests.test_phase2_finance" name="t3" time="0.3"/></testsuite></testsuites>', encoding='utf-8')
    stats, files = runner.junit_report(xml)
    assert stats['tests'] == 3 and stats['skipped'] == 0
    assert files == {'test_core.py', 'test_phase2_finance.py'}


def test_l4_scope_includes_legacy_e2e_and_migration_step():
    runner_source = (Path(__file__).parents[2] / 'scripts/test_runner.py').read_text(encoding='utf-8')
    assert "tests, browsers = all_tests(), ['research', 'snapshot', 'forms', 'finance', 'e2e']" in runner_source
    assert 'phase12_migration_acceptance.py' in runner_source
    assert json.loads((Path(__file__).parents[2] / 'scripts/test-map.json').read_text(encoding='utf-8'))[
        'frontend/src/views/FinanceView.vue'] == ['browser:forms', 'browser:finance', 'e2e']


def _attempt(root, label, hashes, fresh=False, files=('test_one.py', 'test_two.py')):
    path = root / (label + '-l4')
    (path / 'logs').mkdir(parents=True)
    return runner.Checkpoints(path, 'l4', hashes, list(files), fresh)


def _backend_result(attempt, files, failed=None):
    logs = attempt.directory / 'logs'
    (logs / 'backend.log').write_text('backend output')
    cases = ''.join(f'<testcase classname="tests.{name}">' +
                    ('<failure/>' if name == failed else '') + '</testcase>' for name in files)
    (logs / 'backend.xml').write_text(
        f'<testsuite tests="{len(files)}" failures="{int(bool(failed))}">{cases}</testsuite>')
    attempt.record({'name':'backend', 'exit_code':int(bool(failed))})


def test_resume_after_browser_failure_and_frontend_fix(tmp_path):
    hashes = {FINANCE:'one', 'frontend/src/views/FinanceView.vue':'old'}
    first = _attempt(tmp_path, '01', hashes)
    _backend_result(first, ['test_one', 'test_two'])
    (first.directory/'logs/browser-forms.log').write_text('ok')
    first.record({'name':'browser-forms', 'exit_code':0})
    first.record({'name':'browser-e2e', 'exit_code':1})
    runner.save_json(first.directory/'result.json', {'status':'failed'})
    hashes['frontend/src/views/FinanceView.vue']='new'
    retry = _attempt(tmp_path, '02', hashes)
    assert retry.restore('backend')['continued_from'] == '01-l4'
    assert not retry.restore('browser-forms') and not retry.restore('browser-e2e')
    assert runner.junit_report(retry.directory/'logs/backend.xml')[0]['tests'] == 2
    runner.save_json(retry.directory/'result.json', {'status':'passed'})
    assert not _attempt(tmp_path, '03', hashes).restore('backend')


def test_backend_retry_only_failed_file_with_full_evidence(tmp_path):
    first = _attempt(tmp_path,'01',{})
    _backend_result(first, ['test_one','test_two'], 'test_two')
    retry = _attempt(tmp_path,'02',{})
    assert retry.retry_files() == ['test_two.py']
    _backend_result(retry, ['test_two'])
    stats, files = runner.junit_report(retry.directory/'logs/backend.xml')
    assert stats['tests'] == 2 and stats['failures'] == 0 and files == set(first.plan)
    assert retry.carried_files == ['test_one.py']
    assert (retry.directory/'logs/backend-retry.xml').is_file()


def test_resume_rejects_changed_source_corrupt_proof_and_fresh_run(tmp_path):
    for mode in ['source','corrupt','fresh','plan','date']:
        root = tmp_path/mode
        first = _attempt(root,'01',{FINANCE:'old'})
        _backend_result(first, ['test_one','test_two'])
        if mode == 'corrupt':
            (first.directory/'logs/backend.xml').write_text('corrupt')
        if mode == 'date':
            first.day = '2020-01-01'
            first.save()
        files = first.plan if mode != 'plan' else ['test_one.py']
        second = _attempt(root,'02',{FINANCE:'new' if mode=='source' else 'old'},mode=='fresh',files)
        assert second.restore('backend') is None


def test_repeated_unit_reuse_and_browser_mapping(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, 'OUT_ROOT', tmp_path)
    first = _attempt(tmp_path, '01', {}, files=['test_one.py','test_two.py'])
    _backend_result(first, ['test_one','test_two'])
    scope = {'planned_backend_tests':first.plan, 'backend_test_files':first.plan,'frontend':True}
    monkeypatch.setattr(runner, 'UNIT_TEST_FILES', set(first.plan))
    prior = {'run_id':'01-l4','fingerprint':'fp','status':'passed','scope':scope}
    monkeypatch.setattr(runner, 'previous_results',lambda:[dict(prior,status='reused'),prior])
    assert runner.find_reuse('l1',['unit'],[],True,'fp') is None
    (first.directory/'logs/frontend-unit.log').write_text('ok')
    first.record({'name':'frontend-unit','exit_code':0})
    assert runner.find_reuse('l2',['unit'],[],True,'fp') == prior
    (first.directory/'logs/backend.xml').write_text('<testsuite/>')
    assert runner.find_reuse('l2',['unit'],[],True,'fp') is None
    for view in ('PoolView','SignalsView'):
        assert 'snapshot' in runner.select_incremental([f'frontend/src/views/{view}.vue'])[1]


def test_cleaner_rejects_non_test_and_symlink_targets(tmp_path,monkeypatch):
    import pytest
    spec = importlib.util.spec_from_file_location('resources',Path(runner.__file__).with_name('test_resources.py'))
    resources = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(resources)
    monkeypatch.setattr(resources,'VAR',tmp_path)
    for name in ['yanxu','postgres','yanxu_e2e_abc','yanxu_test_prod','yanxu_restore_final_20261213']:
        with pytest.raises(ValueError):
            resources.drop_idle(None,name,True)
    path=tmp_path/'test-runs'/'123456789abc'
    path.parent.mkdir()
    path.symlink_to(tmp_path,target_is_directory=True)
    with pytest.raises(ValueError):
        resources.runtime_db(path)


def _git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True).stdout


def _git_repo(path):
    path.mkdir()
    _git(path, 'init', '-q')
    _git(path, 'config', 'user.email', 'test@example.invalid')
    _git(path, 'config', 'user.name', 'Test')
    (path / 'tracked.py').write_text('v1')
    _git(path, 'add', 'tracked.py')
    _git(path, 'commit', '-qm', 'base')
    return path


def test_git_changes_recognizes_add_modify_delete_rename_and_failure(tmp_path):
    repo = _git_repo(tmp_path / 'repo')
    for name in ('delete.py', 'rename.py'):
        (repo / name).write_text(name)
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-qm', 'more')
    (repo / 'tracked.py').write_text('v2')
    (repo / 'delete.py').unlink()
    _git(repo, 'mv', 'rename.py', 'renamed.py')
    (repo / 'new.py').write_text('new')
    changes = runner.git_changes(repo)
    assert changes['modified'] == ['tracked.py']
    assert changes['deleted'] == ['delete.py', 'rename.py']
    assert changes['renamed'] == [{'from': 'rename.py', 'to': 'renamed.py'}]
    assert 'renamed.py' in changes['added']
    assert changes['untracked'] == ['new.py']
    assert not runner.git_changes(tmp_path / 'not-a-repo')['available']


def test_change_state_distinguishes_missing_corrupt_unverified_and_verified_dirty(tmp_path, monkeypatch):
    repo = _git_repo(tmp_path / 'repo')
    baseline = tmp_path / 'latest-files.json'
    monkeypatch.setattr(runner, 'fingerprints', lambda: ('fp', {'tracked.py': 'current'}))
    state = runner.change_state(baseline_file=baseline, root=repo)
    assert state['baseline_status'] == 'missing'
    _, reason, _ = runner.resolve_changes(None, repo, baseline)
    assert reason == '无有效历史基线，采用广泛增量范围'
    baseline.write_text('{broken')
    assert runner.change_state(baseline_file=baseline, root=repo)['baseline_status'] == 'corrupt'
    baseline.write_text(json.dumps({'tracked.py': 'old'}))
    state = runner.change_state(baseline_file=baseline, root=repo)
    assert state['unverified'] == ['tracked.py']
    baseline.write_text(json.dumps({'tracked.py': 'current'}))
    state = runner.change_state(baseline_file=baseline, root=repo)
    assert state['completely_unchanged'] and state['changed'] == []
    selected, reason, _ = runner.resolve_changes(None, repo, baseline)
    assert selected == [] and reason == '完全无变化，仅允许普通单测复用'
    (repo / 'tracked.py').write_text('dirty-but-content-already-verified')
    state = runner.change_state(baseline_file=baseline, root=repo)
    assert state['git']['files'] == ['tracked.py'] and state['unverified'] == []
    assert state['verified_uncommitted'] == ['tracked.py'] and state['changed'] == []
    assert not state['completely_unchanged']
    monkeypatch.setattr(runner, 'git_changes', lambda root: {'available': False, 'files': []})
    selected, reason, _ = runner.resolve_changes(None, repo, baseline)
    assert selected == ['backend/tests/conftest.py'] and 'Git 状态不可用' in reason


def test_run_step_redacts_command_and_log(tmp_path):
    command = [sys.executable, '-c',
               "import sys; print('api_key=DUMMY_LOG_SECRET'); print('token=DUMMY_REASON_SECRET', file=sys.stderr); sys.exit(2)",
               '--api-key', 'DUMMY_COMMAND_SECRET']
    result = runner.run_step('redaction-probe', command, tmp_path, tmp_path)
    log = tmp_path / 'redaction-probe.log'
    rendered = json.dumps(result) + log.read_text()
    assert all(secret not in rendered for secret in ('DUMMY_LOG_SECRET', 'DUMMY_REASON_SECRET', 'DUMMY_COMMAND_SECRET'))
    assert result['exit_code'] == 2 and '<redacted>' in rendered


def test_new_entrypoints_and_module_index_have_targeted_mappings():
    mapping = json.loads((runner.ROOT / 'scripts/test-map.json').read_text())
    for name in ('scripts/dev.sh', 'scripts/app.sh', 'scripts/redaction.py', 'scripts/task_state.py'):
        assert mapping[name] == ['test_engineering_governance.py']
    assert mapping['docs/module-index.md'] == ['test_engineering_governance.py']
    assert mapping['frontend/index.html'] == ['unit']


def test_cleanup_is_attached_to_current_result_and_summary(tmp_path):
    result = {'run_id': 'cleanup-run', 'level': 'l1', 'status': 'passed', 'duration_seconds': 1.0,
              'scope': {'backend_test_files': ['test_core.py']}, 'stats': {'tests': 1, 'skipped': 0},
              'reuse': {}, 'not_run': {'backend': []}, 'failures': [], 'timings': {'backend': 1.0}}
    path = tmp_path / 'result.json'
    path.write_text(json.dumps(result))
    runner.attach_cleanup(path, {'databases': 0, 'directories': 0, 'bytes': 0, 'kept': []})
    saved = json.loads(path.read_text())
    assert saved['cleanup_current']['databases'] == 0
    assert '本次清理' in (tmp_path / 'summary.md').read_text()


def test_f03_verified_delete_and_rename_do_not_repeat_but_restore_retriggers(tmp_path):
    repo = _git_repo(tmp_path / 'delete-repo')
    target = repo / FINANCE
    target.parent.mkdir(parents=True)
    target.write_text('v1')
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-qm', 'finance')
    baseline = {FINANCE: 'old'}
    baseline_path = tmp_path / 'delete-baseline.json'
    baseline_path.write_text(json.dumps(baseline))
    target.unlink()
    first = runner.change_state({}, baseline_path, repo)
    assert first['changed'] == [FINANCE]
    runner.advance_baseline(baseline, {}, [FINANCE])
    baseline_path.write_text(json.dumps(baseline))
    second = runner.change_state({}, baseline_path, repo)
    assert second['changed'] == [] and second['verified_uncommitted'] == [FINANCE]
    target.write_text('restored')
    restored = runner.change_state({FINANCE: 'restored'}, baseline_path, repo)
    assert restored['changed'] == [FINANCE]

    rename_repo = _git_repo(tmp_path / 'rename-repo')
    old, new = 'backend/app/old.py', 'backend/app/new.py'
    (rename_repo / old).parent.mkdir(parents=True)
    (rename_repo / old).write_text('v1')
    _git(rename_repo, 'add', '.')
    _git(rename_repo, 'commit', '-qm', 'old')
    _git(rename_repo, 'mv', old, new)
    rename_baseline = {old: 'old-hash'}
    rename_baseline_path = tmp_path / 'rename-baseline.json'
    rename_baseline_path.write_text(json.dumps(rename_baseline))
    renamed = runner.change_state({new: 'new-hash'}, rename_baseline_path, rename_repo)
    assert set(renamed['changed']) == {old, new}
    runner.advance_baseline(rename_baseline, {new: 'new-hash'}, [old, new])
    rename_baseline_path.write_text(json.dumps(rename_baseline))
    repeated = runner.change_state({new: 'new-hash'}, rename_baseline_path, rename_repo)
    assert repeated['changed'] == [] and set(repeated['verified_uncommitted']) == {old, new}


def test_f03_first_run_and_no_change_final_plan(tmp_path, monkeypatch):
    repo = _git_repo(tmp_path / 'repo')
    monkeypatch.setattr(runner, 'fingerprints', lambda: ('fp', {}))
    monkeypatch.setattr(runner, 'previous_results', lambda: [])
    first = runner.build_plan('l2', root=repo, baseline_file=tmp_path / 'missing.json')
    assert first['expanded_scope'] and 'test_engineering_governance.py' in first['backend_tests']
    monkeypatch.setattr(runner, 'resolve_changes', lambda *a, **k: ([], '无变化', {
        'baseline': {}, 'baseline_status': 'valid', 'git': {'available': True, 'files': []}}))
    monkeypatch.setattr(runner, 'find_reuse', lambda *a: {'run_id': 'valid-old'})
    plan = runner.build_plan('l2')
    assert plan['backend_tests'] == sorted(runner.UNIT_TEST_FILES)
    assert plan['reusable_backend_tests'] == plan['backend_tests']
    assert plan['reuse_candidate']['run_id'] == 'valid-old'


def test_g03_l4_baseline_preserves_only_verified_deletions_and_renames(tmp_path):
    repo = _git_repo(tmp_path / 'delete-l4-repo')
    target = repo / FINANCE
    target.parent.mkdir(parents=True)
    target.write_text('v1')
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-qm', 'finance')
    target.unlink()
    baseline_path = tmp_path / 'l4-delete.json'
    baseline_path.write_text(json.dumps({FINANCE: 'old'}))
    assert runner.change_state({}, baseline_path, repo)['changed'] == [FINANCE]
    unverified_path = tmp_path / 'l4-unverified.json'
    unverified = runner.update_baseline('l4', 'passed', {FINANCE: 'old'}, {}, [])
    unverified_path.write_text(json.dumps(unverified))
    assert FINANCE not in unverified and runner.change_state({}, unverified_path, repo)['changed'] == [FINANCE]

    baseline = {FINANCE: 'old'}
    runner.update_baseline('l4', 'passed', baseline, {}, [FINANCE])
    assert baseline[FINANCE] is None
    preserved = dict(baseline)
    runner.update_baseline('l4', 'passed', preserved, {'backend/app/current.py': 'hash'}, ['backend/app/current.py'])
    assert preserved[FINANCE] is None
    baseline_path.write_text(json.dumps(baseline))
    repeated = runner.change_state({}, baseline_path, repo)
    assert repeated['changed'] == [] and repeated['verified_uncommitted'] == [FINANCE]
    target.write_text('restored')
    assert runner.change_state({FINANCE: 'restored'}, baseline_path, repo)['changed'] == [FINANCE]
    runner.update_baseline('l4', 'passed', baseline, {FINANCE: 'restored'}, [FINANCE])
    baseline_path.write_text(json.dumps(baseline))
    target.write_text('modified')
    added = repo / 'backend/app/added.py'
    added.write_text('new')
    changed = runner.change_state({FINANCE: 'modified', 'backend/app/added.py': 'added'}, baseline_path, repo)
    assert set(changed['changed']) == {FINANCE, 'backend/app/added.py'}

    rename_repo = _git_repo(tmp_path / 'rename-l4-repo')
    old, new = 'backend/app/old.py', 'backend/app/new.py'
    (rename_repo / old).parent.mkdir(parents=True)
    (rename_repo / old).write_text('v1')
    _git(rename_repo, 'add', '.')
    _git(rename_repo, 'commit', '-qm', 'old')
    _git(rename_repo, 'mv', old, new)
    rename_baseline = {old: 'old-hash'}
    runner.update_baseline('l4', 'passed', rename_baseline, {new: 'new-hash'}, [old, new])
    assert rename_baseline[old] is None and rename_baseline[new] == 'new-hash'
    rename_path = tmp_path / 'l4-rename.json'
    rename_path.write_text(json.dumps(rename_baseline))
    repeated = runner.change_state({new: 'new-hash'}, rename_path, rename_repo)
    assert repeated['changed'] == [] and set(repeated['verified_uncommitted']) == {old, new}

    for level, status in [('l4', 'failed'), ('l1', 'passed')]:
        unchanged = {FINANCE: 'old'}
        runner.update_baseline(level, status, unchanged, {}, [FINANCE])
        assert unchanged == {FINANCE: 'old'}
