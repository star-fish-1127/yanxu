#!/usr/bin/env python3
"""L1-L4 acceptance runner. No production imports.

P0-01: planned scope and actually executed scope are separated and cross-checked
against the JUnit report, so a run can no longer "pass" while business tests were
silently dropped by the `unit` marker.
P0-02: the incremental baseline is advanced only over files a *passed* run actually
covered; deletions are detected; L4 never reuses a completed run.
"""
import argparse
import fcntl
import sys
import uuid
from zoneinfo import ZoneInfo
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time
import urllib.request
from datetime import datetime, timezone
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
from redaction import redact, redact_text

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'backend'
FRONTEND = ROOT / 'frontend'
OUT_ROOT = ROOT / 'var/test-runs/acceptance'
RESULT_PATH = None
MAP = json.loads((ROOT / 'scripts/test-map.json').read_text(encoding='utf-8'))
SPECIAL = ['test_core.py', 'test_job_controls.py', 'test_review_controls.py',
           'test_phase1_recheck_fixes.py', 'test_phase2_finance.py',
           'test_phase12_remediation.py', 'test_phase12_joint.py', 'test_recheck_1214.py',
           'test_review_1214.py',
           'test_round3_workflows.py', 'test_round3_concurrency.py', 'test_round3_regressions.py',
           'test_round3_report_adapters.py', 'test_simulation_drivers.py']
UNIT_TEST_FILES = {'test_acceptance_runner.py', 'test_comparison_basis.py', 'test_round2_controls.py',
                   'test_round3_units.py', 'test_simulation_drivers.py', 'test_engineering_governance.py'}
BROAD = ['test_acceptance_runner.py', 'test_engineering_governance.py', 'test_comparison_basis.py', 'test_core.py', 'test_job_controls.py', 'test_phase1_recheck_fixes.py',
         'test_phase2_finance.py', 'test_phase12_joint.py', 'test_phase12_remediation.py', 'test_recheck_1214.py',
         'test_review_1214.py',
         'test_review_controls.py', 'test_round2_acceptance.py', 'test_round2_controls.py', 'test_round3_units.py',
         'test_round3_concurrency.py', 'test_round3_regressions.py', 'test_round3_report_adapters.py',
         'test_round3_workflows.py', 'test_simulation_drivers.py']
BROWSERS = ('research', 'snapshot', 'forms', 'finance')


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def source_files():
    files = []
    for base, patterns in ((BACKEND / 'app', ('*.py',)), (BACKEND / 'tests', ('*.py',)),
                           (BACKEND / 'alembic', ('*.py',)), (FRONTEND / 'src', ('*',)), (FRONTEND / 'e2e', ('*.ts', '*.js')),
                           (ROOT / 'evidence/phase12-recheck-1214', ('probe.py', 'probe.js', 'forms.js')),
                           (ROOT / 'evidence/review-1214-acceptance', ('probe.py', 'probe.js', 'forms.js')),
                           (ROOT.parent / '.skills', ('*.py', '*.md', '*.json', '*.xlsx'))):
        for pattern in patterns:
            files.extend(p for p in base.rglob(pattern) if p.is_file() and '__pycache__' not in p.parts)
    files.extend(p for p in (ROOT / 'scripts').glob('test*') if p.is_file())
    files.extend(ROOT/'scripts'/n for n in ('phase12_e2e_server.py', 'phase12_migration_acceptance.py',
                                           'dev.py', 'dev.sh', 'app.sh', 'task_state.py', 'redaction.py',
                                           'module_index.py', 'modules.json'))
    files.extend(ROOT/name for name in ('frontend/index.html', 'docs/module-index.md'))
    # P1-02: everything that can move an acceptance verdict belongs in the fingerprint:
    # backend deps, frontend build/type configs, and the real frozen research samples.
    for name in ('backend/pytest.ini', 'backend/requirements.txt', 'backend/pyproject.toml',
                 'frontend/package.json', 'frontend/package-lock.json', 'frontend/vite.config.ts',
                 'frontend/tsconfig.json', 'frontend/vitest.config.ts', 'frontend/playwright.config.ts',
                 'frontend/tsconfig.app.json', 'frontend/tsconfig.node.json', 'frontend/tsconfig.json'):
        path = ROOT / name
        if path.exists():
            files.append(path)
    lock = ROOT.parent / 'requirements.lock'
    if lock.exists():
        files.append(lock)
    # Catalog folder is '网易' (the old '网易 NetEase' entry never existed, so the sample
    # was silently missing from the fingerprint).
    for company in ('保利物业', '网易', '中海油'):
        files.extend((ROOT.parent / company).glob('*输入.json'))
    files.extend((ROOT / 'var/versions/157b23f4-4a55-46bf-ab24-dfc426372003').glob('*输入.json'))
    return sorted(set(files))


def fingerprints():
    hashes = {os.path.relpath(p, ROOT): digest(p) for p in source_files()}
    hashes['runtime/python-node'] = sys.version + subprocess.check_output(['node','--version'], text=True).strip()
    canonical = json.dumps(hashes, sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(canonical).hexdigest(), hashes


def all_tests():
    return sorted(p.name for p in (BACKEND / 'tests').glob('test_*.py'))


def expand_tests(tests):
    """`unit` is a set of files, never a replacement for explicitly selected files."""
    expanded = set(UNIT_TEST_FILES) if 'unit' in tests else set()
    expanded |= {name for name in tests if name.endswith('.py')}
    return expanded


def git_changes(root=ROOT):
    result = subprocess.run(['git', '-C', str(root), 'status', '--porcelain=v1', '-z'],
                            capture_output=True, timeout=5)
    groups = {'added': [], 'modified': [], 'deleted': [], 'renamed': [], 'untracked': []}
    if result.returncode:
        return {'available': False, **groups, 'files': []}
    entries = result.stdout.decode('utf-8', errors='replace').split('\0')
    index = 0
    while index < len(entries) - 1:
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        code, name = entry[:2], entry[3:]
        if code[0] in 'RC':
            old = entries[index]
            index += 1
            groups['renamed'].append({'from': old, 'to': name})
            groups['deleted'].append(old)
            groups['added'].append(name)
        elif code == '??':
            groups['untracked'].append(name)
        elif 'D' in code:
            groups['deleted'].append(name)
        elif 'A' in code:
            groups['added'].append(name)
        else:
            groups['modified'].append(name)
    files = sorted({name for key, values in groups.items() if key != 'renamed' for name in values})
    return {'available': True, **groups, 'files': files}


def changed_from_git():
    return git_changes()['files']


def change_state(hashes=None, baseline_file=None, root=ROOT):
    """Single source of truth for Git, verified content and first-run state."""
    hashes = fingerprints()[1] if hashes is None else hashes
    path = baseline_file or OUT_ROOT / 'latest-files.json'
    baseline, baseline_status = None, 'missing'
    if path.is_file():
        try:
            candidate = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(candidate, dict):
                baseline, baseline_status = candidate, 'valid'
            else:
                baseline_status = 'corrupt'
        except (OSError, ValueError, json.JSONDecodeError):
            baseline_status = 'corrupt'
    git = git_changes(root)
    if baseline is None:
        return {'git': git, 'baseline': {}, 'baseline_status': baseline_status,
                'unverified': [], 'verified_uncommitted': [], 'changed': git['files'],
                'completely_unchanged': False}
    unverified = sorted({name for name, value in hashes.items() if baseline.get(name) != value}
                        | {name for name, value in baseline.items()
                           if name not in hashes and value is not None})
    verified = sorted(name for name in git['files']
                      if (name in hashes and baseline.get(name) == hashes[name])
                      or (name not in hashes and name in baseline and baseline[name] is None))
    pending_git = [name for name in git['files'] if name not in verified]
    changed = sorted(set(unverified) | set(pending_git))
    return {'git': git, 'baseline': baseline, 'baseline_status': baseline_status,
            'unverified': unverified, 'verified_uncommitted': verified, 'changed': changed,
            'completely_unchanged': git['available'] and not changed and not git['files']}


def resolve_changes(explicit=None, root=ROOT, baseline_file=None):
    state = change_state(baseline_file=baseline_file, root=root)
    if explicit:
        return list(explicit), '显式变更映射', state
    if state['baseline_status'] != 'valid':
        return ['backend/tests/conftest.py'], '无有效历史基线，采用广泛增量范围', state
    if not state['git']['available']:
        return ['backend/tests/conftest.py'], 'Git 状态不可用，采用广泛增量范围', state
    reason = '与已验证内容基线及 Git 联合对比（含新增/修改/删除/重命名）'
    if state['completely_unchanged']:
        reason = '完全无变化，仅允许普通单测复用'
    elif not state['changed'] and state['verified_uncommitted']:
        reason = '已验证但未提交变化，无新增测试范围'
    return state['changed'], reason, state


def select_incremental(changed):
    tests, browsers, frontend, broad = set(), set(), False, False
    for name in changed:
        name = name.strip().replace('\\', '/').removeprefix('./')
        if name.startswith('investment-app/'):
            name = name[len('investment-app/'):]
        if name in MAP:
            for target in MAP[name]:
                if target.startswith('browser:'):
                    browsers.add(target.split(':')[1])
                elif target == 'unit':
                    tests.add('unit')
                elif target == 'e2e':
                    browsers.add('e2e')
                else:
                    tests.add(target)
            frontend = frontend or name.startswith('frontend/')
        elif name in ('frontend/src/views/PoolView.vue', 'frontend/src/views/SignalsView.vue'):
            tests.add('unit')
            browsers.add('snapshot')
        elif name == 'scripts/phase12_e2e_server.py':
            browsers.add('e2e')
        elif name == 'scripts/phase12_migration_acceptance.py':
            tests.add('test_acceptance_runner.py')
        elif name.startswith('frontend/src/views/'):
            # P1-01: a view change must at least be type-checked, built and browser-linked.
            frontend = True
            tests.add('unit')
            browsers.add('forms' if 'Finance' in name or 'NewResearch' in name else 'research')
        elif name.startswith('frontend/'):
            frontend = True
        elif name.startswith('../.skills/') or name.startswith('.skills/'):
            # P1-01: skill/recalculation changes trigger the real model parity checks.
            tests.update({'test_simulation_parity.py', 'test_round3_simulations.py'})
            frontend = True
        elif name in ('backend/tests/conftest.py', 'backend/pytest.ini') or name.startswith('backend/alembic/') or name in ('backend/app/models.py', 'backend/app/schemas.py'):
            broad = True
        elif name.startswith('backend/app/') or name.startswith('backend/tests/'):
            broad = True  # Unknown impact is deliberately expanded, never guessed away.
        elif name.startswith(('docs/', 'evidence/', 'var/')) or name == 'README.md':
            pass
        else:
            tests.add('unit')
    if broad:
        tests.update(BROAD)
        frontend = True
    if tests or browsers:
        frontend = True
    return sorted(tests), sorted(browsers), frontend, broad


def build_plan(level='l2', explicit=None, no_reuse=False, root=ROOT, baseline_file=None):
    """Single final plan used by impact and the real execution entry."""
    changed, reason, change_info = resolve_changes(explicit, root, baseline_file)
    tests, browsers, frontend, broad = select_incremental(changed)
    frontend_build = False
    if level == 'l1':
        tests, browsers, frontend = ['unit'], [], True
        reason = 'L1 纯单元测试'
    elif level == 'l3':
        tests, browsers = SPECIAL, ['research', 'snapshot', 'forms', 'finance', 'e2e']
        frontend, frontend_build = True, True
        reason = 'L3 整改专项 + 构建 + 真实浏览器联动 + 存量补录端到端'
    elif level == 'l4':
        tests, browsers = all_tests(), ['research', 'snapshot', 'forms', 'finance', 'e2e']
        frontend, frontend_build = True, True
        reason = 'L4 全量后端 + 前端 + 浏览器 + 存量E2E + 迁移演练'
    if level == 'l2' and not explicit and not changed:
        fingerprint = fingerprints()[0]
        latest = next((row for row in previous_results() if row.get('level') == 'L2'
                       and row.get('fingerprint') == fingerprint), None)
        if latest and latest.get('status') == 'failed':
            scope = latest.get('scope', {})
            tests = scope.get('planned_backend_tests', ['unit'])
            browsers = scope.get('browser_planned', scope.get('browser', []))
            frontend = scope.get('frontend', frontend)
            reason = '同一指纹上次失败，保留失败范围并禁止复用更早通过证据'
    if not tests and not browsers and not frontend:
        tests = ['unit']
        reason += '；无业务代码变化，仅执行快速单元测试'
    frontend_build = frontend_build or bool(browsers) or any(
        path.removeprefix('investment-app/').startswith('frontend/') for path in changed) and level == 'l2'
    planned_files = sorted(expand_tests(tests))
    candidate = None
    if not no_reuse and (level == 'l1' or not changed):
        candidate = find_reuse(level, tests, browsers, frontend, fingerprints()[0])
    return {'level': level, 'changed': changed, 'selection_reason': reason,
            'planned_backend_tests': tests, 'backend_tests': planned_files,
            'browsers': list(browsers), 'frontend': frontend, 'frontend_build': frontend_build,
            'expanded_scope': broad, 'reuse_candidate': candidate,
            'reusable_backend_tests': planned_files if candidate else [],
            'change_info': change_info}


def previous_results():
    if not OUT_ROOT.exists():
        return []
    rows = []
    for path in OUT_ROOT.glob('*/result.json'):
        try:
            rows.append(json.loads(path.read_text(encoding='utf-8')))
        except (OSError, json.JSONDecodeError):
            pass
    return sorted(rows, key=lambda row: row.get('started_at', ''), reverse=True)


def continued_retry_count(progress, fingerprint, changed, planned_files):
    """Count retries only within the same attempt chain, not merely on the same day."""
    if progress.source is None:
        return 0
    try:
        previous = json.loads((progress.source / 'result.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None
    previous_changed = set(previous.get('changed_files', []))
    current_changed = set(changed)
    scope = previous.get('scope', {})
    previous_tests = set(scope.get('backend_tests') or expand_tests(scope.get('planned_backend_tests', [])))
    same_inputs = (previous.get('fingerprint') == fingerprint
                   and previous_changed == current_changed and previous_tests == set(planned_files))
    shared_change = bool(current_changed & previous_changed)
    actually_continued = bool(progress.resumed or progress.carried_files)
    if not (same_inputs or shared_change or actually_continued):
        return 0
    count = previous.get('retry_count')
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        return None
    return count + 1


def find_reuse(level, tests, browsers, frontend, fingerprint):
    if level == 'l4':
        return None  # P1-02: a release-level verdict is always produced by a real run.
    requested = expand_tests(tests)
    # Only ordinary unit checks can be reused across completed runs.
    if browsers or not requested or not requested <= UNIT_TEST_FILES:
        return None
    for row in previous_results():
        if row.get('fingerprint') != fingerprint:
            continue
        if row.get('status') == 'reused':
            continue
        if row.get('status') != 'passed':
            return None  # Never hide a same-fingerprint failure behind older evidence.
        scope = row.get('scope', {})
        old_tests = expand_tests(set(scope.get('planned_backend_tests', scope.get('backend_tests', []))))
        executed = set(scope.get('backend_test_files', []))
        if not requested.issubset(old_tests) or not requested.issubset(executed):
            continue
        if not set(browsers).issubset(scope.get('browser', [])):
            continue
        if frontend and not scope.get('frontend'):
            continue
        if row.get('stats', {}).get('skipped'):
            return None  # A skipped required case is not evidence.
        junit = OUT_ROOT / row['run_id'] / 'logs/backend.xml'
        try:
            done = json.loads((junit.parent.parent/'progress.json').read_text())['done']
            required = ['backend'] + (['frontend-unit'] if frontend else [])
            for name in required:
                files = [name+'.log'] + (['backend.xml'] if name == 'backend' else [])
                if any(digest(junit.parent/f) != done[name]['evidence'][f] for f in files):
                    return None
        except (OSError, ValueError, KeyError, TypeError):
            return None
        stats, actual = junit_report(junit)
        if not requested <= actual or any(stats.get(k) for k in ('failures','errors','skipped')):
            return None
        return row
    return None


def run_step(name, command, cwd, log_dir, env=None):
    started = time.monotonic()
    log = log_dir / f'{name}.log'
    process = subprocess.run(command, cwd=cwd, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, errors='replace')
    log.write_text(redact_text(process.stdout), encoding='utf-8')
    return {'name': name, 'exit_code': process.returncode, 'duration_seconds': round(time.monotonic() - started, 3),
            'log': str(log), 'command': redact(command)}


def junit_report(path):
    """Return (stats, executed test-file names) straight from the JUnit evidence."""
    if not path.exists():
        return {}, set()
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return {}, set()
    suite = root if root.tag == 'testsuite' else root.find('testsuite')
    if suite is None:
        return {}, set()
    stats = {'tests': int(suite.attrib.get('tests', 0)), 'failures': int(suite.attrib.get('failures', 0)),
             'errors': int(suite.attrib.get('errors', 0)), 'skipped': int(suite.attrib.get('skipped', 0)),
             'pytest_seconds': float(suite.attrib.get('time', 0))}
    files = set()
    for case in suite.iter('testcase'):
        classname = case.attrib.get('classname', '')
        if classname.startswith('tests.'):
            files.add(classname.split('.', 2)[1] + '.py')
    return stats, files


def junit_measure(path, requested=None):
    """Count real cases, optionally limited to the currently requested modules."""
    stats = {'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0}
    files = set()
    try:
        cases = list(ET.parse(path).iter('testcase'))
    except (OSError, ET.ParseError):
        return stats, files
    for case in cases:
        classname = case.get('classname', '')
        if not classname.startswith('tests.'):
            continue
        module = classname.split('.', 2)[1] + '.py'
        if requested is not None and module not in requested:
            continue
        files.add(module)
        stats['tests'] += 1
        for key, tag in (('failures', 'failure'), ('errors', 'error'), ('skipped', 'skipped')):
            stats[key] += int(case.find(tag) is not None)
    return stats, files


def reuse_measure(row, requested):
    return junit_measure(OUT_ROOT / row['run_id'] / 'logs/backend.xml', set(requested))


def level_history():
    history = {}
    for row in previous_results():
        level = row.get('level')
        # The freshest real attempt per level tells the truth; an older "reused"
        # row must never mask a later pass/failure, and a superseded failed attempt
        # must not look like the current verdict either.
        known = history.get(level)
        if row.get('status') == 'reused':
            continue
        if known is None or str(row.get('started_at', '')) >= str(known.get('started_at', '')):
            history[level] = row
    return [{'level': level, 'status': row['status'], 'duration_seconds': row['duration_seconds'],
             'target_met': row.get('target_met'), 'run_id': row.get('run_id')} for level, row in sorted(history.items())]


def write_outputs(run_dir, result):
    (run_dir / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    scope = result['scope']
    verdict = {'passed': '通过', 'reused': '复用通过证据', 'failed': '失败'}[result['status']]
    metrics = result.get('metrics', coverage_stats(result))
    lines = [f"# 验收摘要 · {result['level']}", '',
             f"- 结论：**{verdict}**",
             f"- 总耗时 {result['duration_seconds']:.2f}s，实际执行 {metrics['executed']}、复用 {metrics['reused']}、合计覆盖 {metrics['coverage']} 用例（失败 {metrics['failed']}、跳过 {metrics['skipped']}）",
             f"- 实际步骤 {metrics['steps_executed']}，续跑复用步骤 {metrics['steps_reused']}，实际重试 {metrics['retry_count']}；后端覆盖 {len(scope.get('backend_test_files', []))} 个文件",
             f"- 本次清理：{result.get('cleanup_current', {'status': 'unavailable'})}；前端/浏览器用例数及 Token：unavailable",
             f"- 前端{'单测+构建' if scope.get('frontend_build') else ('单测' if scope.get('frontend') else '未执行')}，浏览器计划 {scope.get('browser_planned') or '无'} / 已检查 {scope.get('browser') or '无'}",
             f"- 迁移演练：{'已执行' if result.get('timings', {}).get('migration-rehearsal') is not None else '不在本级别计划内'}",
             f"- 变更选择：{result.get('selection_reason', '')}",
             f"- 复用：{result['reuse'].get('source_run') or '无'}",
             f"- 未执行后端：{', '.join(result['not_run']['backend']) or '无'}", '']
    if result.get('resumed_steps'):
        lines.append('已从未完成的同轮验收继续，以下步骤保留原始证据。')
        lines.extend(f"- {key} 来自 {source}" for key,source in result['resumed_steps'].items())
        lines.append(f"本次实跑后端文件 {len(result['fresh_backend_files'])} 个，合计覆盖含续跑证据。")
        lines.append(f"本次重新执行 {', '.join(result['executed_steps']) or '无'}")
    if result['failures']:
        lines.append('## 失败原因')
        lines.extend(f"- {row['step']}：{row['reason']}" for row in result['failures'])
    if result.get('level_history'):
        lines.extend(['', '## 各级实测（本次运行计入，取每级最近一次真实执行）'])
        history = {row['level']: row for row in result['level_history']}
        history[result['level']] = {'level': result['level'], 'status': result['status'],
                                    'duration_seconds': result['duration_seconds'],
                                    'target_met': result.get('target_met'), 'run_id': result.get('run_id')}
        lines.extend(f"- {row['level']}：{row['status']}，{row['duration_seconds']:.1f}s，目标达成={row.get('target_met')}，run {row.get('run_id')}"
                     for row in sorted(history.values(), key=lambda item: item['level']))
    if result.get('optimization'):
        lines.extend(['', '## 耗时优化', result['optimization']])
    (run_dir / 'summary.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def advance_baseline(baseline, hashes, verified, full=False):
    if full:
        # A real L4 verifies every current file. Keep only deletion markers that were
        # already verified or were covered by this run; never invent new tombstones.
        deleted = {name for name in verified if name not in hashes}
        deleted.update(name for name, value in baseline.items() if name not in hashes and value is None)
        baseline.clear()
        baseline.update(hashes)
        baseline.update({name: None for name in deleted})
        return baseline
    for name in verified:
        baseline[name] = hashes.get(name)  # None marks a verified deletion/rename old path.
    return baseline


def update_baseline(level, status, baseline, hashes, verified):
    if status != 'passed' or level == 'l1':
        return baseline
    return advance_baseline(baseline, hashes, verified, full=level == 'l4')


def covered_changes(change_hashes, executed_files, executed_browsers, frontend_done, baseline):
    """A change is verified only when the passed run actually executed its mapped scope."""
    covered = []
    # Deleted files are part of the diff too: their mapped scope must have run before the
    # stale baseline entry is dropped, otherwise a deletion never gets re-verified.
    for name in set(change_hashes) | set(baseline):
        tests, browsers, frontend, _ = select_incremental([name])
        requested = expand_tests(tests)
        if not requested and not browsers and not frontend:
            covered.append(name)  # docs/evidence/var: no executable coverage exists.
            continue
        if requested.issubset(executed_files) and set(browsers).issubset(executed_browsers) and (not frontend or frontend_done):
            covered.append(name)
    return covered


def step_key(name, hashes, plan):
    """Only changes to independent stages may be ignored when continuing a failed run."""
    def relevant(path):
        if path == 'scripts/phase12_migration_acceptance.py':
            return name == 'migration-rehearsal'
        if path.startswith('frontend/e2e/') or path == 'scripts/phase12_e2e_server.py':
            return name == 'browser-e2e'
        if path.startswith('evidence/'):
            return name.startswith('browser-') and name != 'browser-e2e'
        if path.startswith('frontend/'):
            return name != 'backend' and name != 'migration-rehearsal'
        if path.startswith('backend/tests/'):
            return name == 'backend' or name.startswith('browser-')
        return True
    selected = {p: v for p, v in hashes.items() if relevant(p)}
    payload = [name, sorted(plan) if name == 'backend' else [], selected]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def coverage_stats(result):
    combined = result.get('stats', {})
    execution = result.get('execution_stats')
    if execution is None:
        if result.get('status') == 'reused' or 'backend' in result.get('resumed_steps', {}):
            execution = {'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0}
        else:
            execution = combined
    reuse_stats = result.get('reuse_stats')
    if reuse_stats is None:
        reuse = result.get('reuse', {})
        if reuse.get('used'):
            requested = expand_tests(result.get('scope', {}).get('planned_backend_tests', []))
            source = reuse.get('source_result')
            row = None
            if source and Path(source).is_file():
                row = json.loads(Path(source).read_text(encoding='utf-8'))
            elif reuse.get('source_run'):
                row = {'run_id': reuse['source_run']}
            reuse_stats, _ = reuse_measure(row, requested) if row else ({}, set())
        elif 'backend' in result.get('resumed_steps', {}):
            reuse_stats = combined
        else:
            reuse_stats = {'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0}
    skipped = execution.get('skipped', 0) + reuse_stats.get('skipped', 0)
    executed = max(0, execution.get('tests', 0) - execution.get('skipped', 0))
    reused = max(0, reuse_stats.get('tests', 0) - reuse_stats.get('skipped', 0))
    failed = execution.get('failures', 0) + execution.get('errors', 0)
    verified = result.get('status') in ('passed', 'reused') and not failed and not skipped
    resumed = result.get('resumed_steps', {})
    timings = result.get('timings', {})
    retries = result.get('retry_count', 'unavailable')
    if retries is None or isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
        retries = 'unavailable'
    attempts = 0 if result.get('status') == 'reused' else retries + 1 if isinstance(retries, int) else 'unavailable'
    return {'executed': executed, 'reused': reused, 'coverage': executed + reused if verified else 0,
            'failed': failed, 'skipped': skipped,
            'planned_files': len(expand_tests(result.get('scope', {}).get('planned_backend_tests', []))),
            'selected_files': len(result.get('scope', {}).get('backend_test_files', [])),
            'reused_files': len(result.get('reused_files', [])),
            'not_run_files': len(result.get('not_run', {}).get('backend', [])),
            'steps_total': len(timings),
            'steps_executed': len(result.get('executed_steps', timings)),
            'steps_reused': len(resumed),
            'attempt_count': attempts,
            'retry_count': retries,
            'steps_retried': len(resumed) + int('backend-retry' in timings),
            'frontend_tests': None, 'browser_tests': None}


def attach_cleanup(path, cleaned):
    if not path or not Path(path).is_file():
        return
    path = Path(path)
    result = json.loads(path.read_text(encoding='utf-8'))
    result['cleanup_current'] = cleaned
    write_outputs(path.parent, result)


def save_json(path, content):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(content, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


class Checkpoints:
    """Resume only the latest unfinished attempt, never a completed release."""
    def __init__(self, directory, level, hashes, plan, fresh):
        self.directory = directory
        self.hashes, self.plan = hashes, plan
        self.done, self.previous, self.resumed = {}, {}, {}
        self.source = None
        self.carry, self.carried_files = [], []
        self.day = datetime.now(ZoneInfo('Asia/Hong_Kong')).date().isoformat()
        if not fresh:
            candidates = sorted((p for p in directory.parent.glob('*-' + level)
                                 if p != directory and p.is_dir()), reverse=True)
            if candidates:
                old = candidates[0]
                try:
                    summary = json.loads((old/'result.json').read_text()) if (old/'result.json').exists() else {}
                    data = json.loads((old/'progress.json').read_text())
                    if summary.get('status') in (None, 'failed') and data['day'] == self.day:
                        self.source, self.previous = old, data['done']
                except (OSError, ValueError, KeyError):
                    pass
        self.save()

    def save(self):
        save_json(self.directory/'progress.json', {'day': self.day, 'done': self.done})

    def evidence(self, name):
        paths = [self.directory/'logs'/f'{name}.log']
        if name == 'backend':
            paths.append(self.directory/'logs'/'backend.xml')
        return paths

    def restore(self, name):
        record = self.previous.get(name)
        if not record or record.get('key') != step_key(name, self.hashes, self.plan):
            return None
        # Build outputs are transient. A new attempt always builds its own assets.
        if name == 'frontend-build' or name == 'migration-rehearsal':
            return None
        paths = self.evidence(name)
        try:
            for dest in paths:
                old = self.source/'logs'/dest.name
                if not old.is_file() or digest(old) != record['evidence'].get(dest.name):
                    return None
            for dest in paths:
                shutil.copyfile(self.source/'logs'/dest.name, dest)
        except OSError:
            return None
        self.resumed[name] = record['origin']
        self.done[name] = record
        self.save()
        return {'name': name, 'exit_code': 0, 'duration_seconds': 0,
                'log': str(paths[0]), 'command': [], 'continued_from': record['origin']}

    def retry_files(self):
        """A complete pytest failure report allows retry by failed module, never by guess."""
        self.carry = []
        item = self.previous.get('backend-partial')
        if not item or item['key'] != step_key('backend', self.hashes, self.plan):
            return self.plan
        xml = self.source/'logs/backend.xml'
        if not xml.is_file() or digest(xml) != item['sha256']:
            return self.plan
        cases = list(ET.parse(xml).iter('testcase'))
        def module(case):
            return case.attrib['classname'].split('.')[1] + '.py'
        failed = {module(c) for c in cases if c.find('failure') is not None}
        if not failed or failed == set(self.plan):
            return self.plan
        self.carry = [c for c in cases if module(c) not in failed]
        return sorted(failed)

    def combine(self, step):
        if not self.carry or step['exit_code'] not in (0,1):
            return
        xml = self.directory/'logs/backend.xml'
        if not xml.exists():
            return
        # Preserve both raw reports. Only combine disjoint sets of whole modules.
        stats, files = junit_report(xml)
        old = {c.attrib['classname'].split('.')[1]+'.py' for c in self.carry}
        if not stats or old & files or old | files != set(self.plan):
            return
        tree = ET.parse(xml)
        suite = tree.getroot()
        if suite.tag != 'testsuite':
            suite = suite.find('testsuite')
        shutil.copyfile(xml, xml.with_name('backend-retry.xml'))
        suite.extend(self.carry)
        suite.set('tests', str(stats['tests']+len(self.carry)))
        tree.write(xml, encoding='utf-8', xml_declaration=True)
        self.resumed['backend-partial'] = self.source.name
        self.carried_files = sorted(old)

    def record(self, step):
        if step['name']=='backend' and step['exit_code'] in (0,1):
            self.combine(step)
            if step['exit_code']==1:
                xml = self.directory/'logs/backend.xml'
                stats,files = junit_report(xml)
                if (files==set(self.plan) and stats.get('failures') and not stats['errors'] and not stats['skipped']
                        and len(list(ET.parse(xml).iter('testcase'))) == stats['tests']
                        and all(c.get('classname','').startswith('tests.') for c in ET.parse(xml).iter('testcase'))):
                    self.done['backend-partial'] = {'key':step_key('backend', self.hashes, self.plan),'sha256':digest(xml)}
                    self.save()
        name = step['name']
        if step['exit_code'] or name in self.resumed or name in ('frontend-build', 'migration-rehearsal'):
            return
        if name == 'backend':
            stats, files = junit_report(self.directory/'logs'/'backend.xml')
            if not stats or not stats['tests'] or set(self.plan) != files or any(stats[k] for k in ('skipped','failures','errors')):
                return
        self.done[name] = {'key': step_key(name, self.hashes, self.plan),
                           'origin': self.directory.name,
                           'evidence': {p.name: digest(p) for p in self.evidence(name)}}
        self.save()


def browser_e2e(logs, env):
    """A unique port and scratch directory prevent cross-run seed/DB collisions."""
    from test_resources import cleanup_runtime
    scratch = logs.parent/'e2e-runtime'
    scratch.mkdir()
    runtime = ROOT/'var/e2e-phase12'/('p12-' + uuid.uuid4().hex[:12])
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    seed = scratch/'seed.json'
    e2e_env = env | {'YANXU_E2E_EVIDENCE': str(logs/'e2e'), 'YANXU_E2E_SEED_FILE': str(seed),
                     'PLAYWRIGHT_BROWSERS_PATH': str(ROOT/'var/playwright-browsers'),
                     'YANXU_E2E_BASE_URL': base}
    server_log = logs/'e2e-server.log'
    with server_log.open('w') as stream:
        server = subprocess.Popen([str(ROOT/'.venv/bin/python'), str(ROOT/'scripts/phase12_e2e_server.py'),
                                   '--port', str(port), '--run-id', runtime.name],
                                  cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT)
    try:
        for _ in range(600):
            if server.poll() is not None:
                break
            data = server_log.read_text(encoding='utf-8', errors='replace')
            if 'PHASE12_SEED=' in data:
                try:
                    info = json.loads(data.rsplit('PHASE12_SEED=', 1)[1].splitlines()[0])
                    if info['run_id'] != runtime.name:
                        raise RuntimeError('E2E seed mismatch')
                    with urllib.request.urlopen(base + '/api/v1/health', timeout=2) as response:
                        if response.status == 200:
                            save_json(seed, info)
                            return run_step('browser-e2e', ['npx', 'playwright', 'test', 'e2e/phase12.spec.ts'],
                                            FRONTEND, logs, e2e_env)
                except (OSError, json.JSONDecodeError, IndexError):
                    pass
            time.sleep(1)
        return {'name':'browser-e2e', 'exit_code':1, 'duration_seconds':0, 'log':str(server_log),'command':[]}
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=10)
        shutil.rmtree(scratch)
        if runtime.exists():
            cleanup_runtime(runtime)


def main():
    global RESULT_PATH
    parser = argparse.ArgumentParser()
    parser.add_argument('level', nargs='?', default='l2', choices=('l1', 'l2', 'l3', 'l4'))
    parser.add_argument('--changed', action='append', default=[], help='Changed path; repeatable')
    parser.add_argument('--no-reuse', action='store_true')
    args = parser.parse_args()
    started_at = datetime.now(timezone.utc)
    started = time.monotonic()
    run_dir = OUT_ROOT / (started_at.strftime('%Y%m%dT%H%M%S%f') + '-' + args.level)
    RESULT_PATH = run_dir / 'result.json'
    logs = run_dir / 'logs'
    logs.mkdir(parents=True, exist_ok=True)
    fingerprint, hashes = fingerprints()
    state_path = OUT_ROOT / 'latest-files.json'
    plan = build_plan(args.level, args.changed, args.no_reuse)
    changed, selection_reason, change_info = plan['changed'], plan['selection_reason'], plan['change_info']
    baseline = change_info['baseline']
    tests, browsers, frontend, broad = (plan['planned_backend_tests'], plan['browsers'],
                                        plan['frontend'], plan['expanded_scope'])
    frontend_build = plan['frontend_build']
    planned_files = plan['backend_tests']
    reuse = {'used': False, 'source_run': None}
    old = plan['reuse_candidate']
    if old:
        duration = time.monotonic() - started
        reuse_stats, reused_evidence_files = reuse_measure(old, planned_files)
        result = {'run_id':run_dir.name, 'level': args.level.upper(), 'status': 'reused', 'started_at': started_at.isoformat(),
                  'duration_seconds': round(duration, 3), 'actual_duration_seconds': None,
                  'fingerprint': fingerprint, 'changed_files': changed, 'retry_count': 0,
                  'selection_reason': selection_reason, 'scope': {'planned_backend_tests':tests, 'backend_test_files':[], 'frontend':False,'browser':[]},
                  'reused_files': sorted(reused_evidence_files),
                  'reuse': {'used': True, 'source_run': old['run_id'],
                            'source_result': str(OUT_ROOT / old['run_id'] / 'result.json')},
                  'execution_stats': {'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0},
                  'reuse_stats': reuse_stats,
                  'timings': {}, 'stats': reuse_stats, 'failures': [],
                  'not_run': {'backend': all_tests(),
                              'frontend':True, 'browser':list(BROWSERS)}}
        result['metrics'] = coverage_stats(result)
        write_outputs(run_dir, result)
        print(run_dir / 'summary.md')
        return 0

    env = os.environ.copy()
    env['PYTHONUNBUFFERED'] = '1'
    steps, failures = [], []
    progress = Checkpoints(run_dir, args.level, hashes, planned_files, args.no_reuse)

    def complete(step):
        if step['name'] == 'backend':
            if step.get('continued_from'):
                step['execution_stats'] = {'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0}
            else:
                # Capture the raw retry report before Checkpoints combines historical cases.
                step['execution_stats'] = junit_measure(logs/'backend.xml', set(planned_files))[0]
        steps.append(step)
        progress.record(step)
        if step['exit_code']:
            tail = Path(step['log']).read_text(encoding='utf-8', errors='replace').splitlines()[-4:]
            failures.append({'step': step['name'], 'reason': redact_text(' | '.join(tail)[:1600]), 'log': step['log']})

    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        futures = []
        def submit(name, command, cwd):
            restored = progress.restore(name)
            if restored:
                complete(restored)
            else:
                futures.append(pool.submit(run_step, name, command, cwd, logs, env))
        if planned_files:
            command = [str(ROOT/'.venv/bin/python'), '-m', 'pytest', '-q', f"--junitxml={logs/'backend.xml'}"]
            submit('backend', command + [f'tests/{name}' for name in progress.retry_files()], BACKEND)
        if frontend:
            submit('frontend-unit', ['npm', 'test'], FRONTEND)
            if frontend_build:
                submit('frontend-build', ['npm', 'run', 'build'], FRONTEND)
        for future in concurrent.futures.as_completed(futures):
            complete(future.result())

    stats, executed_files = junit_report(logs/'backend.xml')
    execution_stats = next((step['execution_stats'] for step in steps if step['name'] == 'backend'),
                           {'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0})
    if 'backend' in progress.resumed:
        reuse_stats = junit_measure(logs/'backend.xml', set(planned_files))[0]
    elif progress.carried_files:
        reuse_stats = junit_measure(logs/'backend.xml', set(progress.carried_files))[0]
    else:
        reuse_stats = {'tests': 0, 'failures': 0, 'errors': 0, 'skipped': 0}
    missing = sorted(set(planned_files) - executed_files)
    if missing or any(stats.get(k) for k in ('skipped','failures','errors')):
        failures.append({'step':'backend-scope', 'reason':f'必测文件缺失 {missing}，JUnit {stats}',
                         'log':str(logs/'backend.xml')})
    executed_browsers = []
    if browsers and not failures:
        for section in browsers:
            if section == 'e2e':
                continue
            name = 'browser-' + section
            step = progress.restore(name) or run_step(name, [str(ROOT/'.venv/bin/python'), '-u',
                str(ROOT/'evidence/phase12-recheck-1214/probe.py'), section], BACKEND, logs,
                env | {'PYTHONPATH': '.', 'UI':str(FRONTEND/'dist')})
            complete(step)
            executed_browsers.append(section)
        if 'e2e' in browsers and not failures:
            complete(progress.restore('browser-e2e') or browser_e2e(logs, env))
            executed_browsers.append('e2e')
    pending = sorted(set(browsers) - set(executed_browsers))
    if pending:
        failures.append({'step':'browser', 'reason':f'前置步骤失败，未执行 {pending}', 'log':str(logs)})
    if args.level == 'l4' and not failures:
        complete(run_step('migration-rehearsal', [str(ROOT/'.venv/bin/python'), str(ROOT/'scripts/phase12_migration_acceptance.py')],
                          ROOT, logs, env | {'YANXU_MIGRATION_RUN': str(run_dir)}))

    if fingerprints()[0] != fingerprint:
        failures.append({'step':'source-drift','reason':'执行期间相关文件发生变化，重新运行以验证变更','log':str(logs)})
    status = 'failed' if failures else 'passed'
    duration = time.monotonic() - started
    targets = {'l1': 60, 'l2': 180, 'l3': 900}
    optimization = None
    if args.level == 'l4':
        backend_seconds = next((s['duration_seconds'] for s in steps if s['name']=='backend'), 0)
        optimization = f'本次后端实跑 {backend_seconds:.1f}s，当前尝试总耗时 {duration:.1f}s。'
    retry_count = continued_retry_count(progress, fingerprint, changed, planned_files)
    result = {'run_id': run_dir.name, 'level': args.level.upper(), 'status': status,
              'started_at': started_at.isoformat(), 'duration_seconds': round(duration, 3),
              'actual_duration_seconds': round(duration, 3),
              'target_seconds': targets.get(args.level),
              'target_met': duration <= targets[args.level] if args.level in targets else None,
              'fingerprint': fingerprint, 'changed_files': changed, 'selection_reason': selection_reason,
              'retry_count': retry_count,
              'scope': {'planned_backend_tests': tests, 'backend_tests': planned_files,
                        'backend_test_files': sorted(executed_files),
                        'frontend': frontend, 'frontend_build': frontend_build or bool(browsers),
                        'browser': executed_browsers, 'browser_planned': list(browsers)},
              'resumed_steps':progress.resumed, 'continued_backend_files':progress.carried_files,
              'fresh_backend_files':[] if 'backend' in progress.resumed else sorted(executed_files-set(progress.carried_files)),
              'executed_steps':[step['name'] for step in steps if 'continued_from' not in step],
              'reuse': reuse, 'execution_stats': execution_stats, 'reuse_stats': reuse_stats,
              'timings': {step['name']: step['duration_seconds'] for step in steps},
              'stats': stats, 'failures': failures,
              'not_run': {'backend': sorted(set(all_tests()) - executed_files), 'frontend': not frontend,
                          'browser': sorted(set(browsers or BROWSERS) - set(executed_browsers))},
              'optimization': optimization, 'level_history': level_history()}
    result['metrics'] = coverage_stats(result)
    write_outputs(run_dir, result)
    # Only a passed run advances its actually covered scope; L1 never consumes changes.
    verified = []
    if status == 'passed':
        verified = covered_changes(hashes, executed_files,
                                   set(executed_browsers), frontend, baseline)
        if not frontend_build:
            verified = [name for name in verified if not name.startswith('frontend/')]
    baseline = update_baseline(args.level, status, baseline, hashes, verified)
    if status == 'passed':
        if args.level == 'l1':
            print(run_dir / 'summary.md')
            return 0
        save_json(state_path, baseline)
    print(run_dir / 'summary.md')
    return 1 if failures else 0


if __name__ == '__main__':
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    with (OUT_ROOT/'.runner.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit('已有验收正在运行，本次未重复启动。')
        from test_resources import sweep, cleanup_current
        try:
            code = main()
        finally:
            if not {'-h', '--help'}.intersection(sys.argv):
                try:
                    cleaned = cleanup_current(sweep(dry=False))
                except Exception as exc:
                    cleaned = {'status': 'failed', 'error': redact_text(f'{type(exc).__name__}: {exc}')}
                    attach_cleanup(RESULT_PATH, cleaned)
                    raise
                attach_cleanup(RESULT_PATH, cleaned)
        raise SystemExit(code)
