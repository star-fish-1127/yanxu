#!/usr/bin/env python3
"""Unified low-output development entry. Read-only commands never migrate data."""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / 'var/test-runs/acceptance'
BASELINE = RUNS / 'latest-files.json'
sys.path.insert(0, str(ROOT / 'scripts'))
import test_runner
from redaction import redact, redact_text


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, json.JSONDecodeError):
        return default


def results():
    return sorted((read_json(path, {}) for path in RUNS.glob('*/result.json')),
                  key=lambda row: row.get('started_at', ''), reverse=True)


def compact_result(row):
    metrics = test_runner.coverage_stats(row)
    reuse = row.get('reuse', {})
    reused_source = reuse.get('source_run') if reuse.get('used') else None
    return {
        'status': row.get('status'), 'run_id': row.get('run_id'),
        'duration_seconds': row.get('duration_seconds'),
        'actual_duration_seconds': row.get('actual_duration_seconds',
                                            None if reused_source else row.get('duration_seconds')),
        **metrics,
        'reused_source': reused_source,
        'timings': row.get('timings', {}),
        'cleanup_current': row.get('cleanup_current', {'status': 'unavailable'}),
        'token_usage': None,
        'evidence_path': str(RUNS / str(row.get('run_id'))),
        'failures': redact(row.get('failures', [])),
    }


def unverified_changes():
    state = test_runner.change_state(baseline_file=BASELINE)
    return {'available': state['baseline_status'] == 'valid', 'changed': state['unverified'],
            'baseline_status': state['baseline_status']}


def effective_changes():
    state = test_runner.change_state(baseline_file=BASELINE)
    return state, state['changed']


def doctor():
    checks = {}
    checks['python'] = {'ok': sys.version_info >= (3, 11), 'value': sys.version.split()[0]}
    for command in ('node', 'npm', 'git'):
        path = __import__('shutil').which(command)
        version = subprocess.run([path, '--version'], capture_output=True, text=True).stdout.strip() if path else None
        checks[command] = {'ok': bool(path), 'value': version}
    try:
        import psycopg
        url = os.getenv('YANXU_DATABASE_URL', 'postgresql://zhaoxiang@127.0.0.1:5432/yanxu').replace('+psycopg', '')
        with psycopg.connect(url, connect_timeout=3) as connection:
            checks['postgresql'] = {'ok': connection.execute('SELECT 1').fetchone()[0] == 1}
    except Exception as exc:
        checks['postgresql'] = {'ok': False, 'error': type(exc).__name__}
    for name, path in {
        'venv': ROOT / '.venv/bin/python', 'frontend_dependencies': ROOT / 'frontend/node_modules',
        'skill_tracker': ROOT.parent / '.skills/hk-stock-tracker/SKILL.md',
        'skill_research': ROOT.parent / '.skills/hk-deep-research/SKILL.md',
    }.items():
        checks[name] = {'ok': path.exists()}
    ok = all(item['ok'] for item in checks.values())
    return {'status': 'passed' if ok else 'failed', 'checks': checks}


def status():
    app = subprocess.run([str(ROOT / 'scripts/app.sh'), 'status'], capture_output=True, text=True)
    migration = {'version': None, 'status': 'unknown'}
    try:
        import psycopg
        url = os.getenv('YANXU_DATABASE_URL', 'postgresql://zhaoxiang@127.0.0.1:5432/yanxu').replace('+psycopg', '')
        with psycopg.connect(url, connect_timeout=3) as connection:
            migration = {'version': connection.execute('SELECT version_num FROM alembic_version').fetchone()[0],
                         'status': 'readonly'}
    except Exception as exc:
        migration['error'] = type(exc).__name__
    branch = subprocess.run(['git', '-C', str(ROOT), 'branch', '--show-current'], capture_output=True, text=True)
    tasks = read_json(ROOT / '.project/tasks.json', {'tasks': {}})['tasks']
    task_counts = {}
    for task in tasks.values():
        task_counts[task['status']] = task_counts.get(task['status'], 0) + 1
    return {'application': app.stdout.strip(), 'application_running': app.returncode == 0,
            'migration': migration, 'git_branch': branch.stdout.strip(), 'tasks': task_counts}


def errors():
    row = next((item for item in results() if item.get('status') == 'failed'), None)
    if not row:
        return {'status': 'passed', 'message': '没有已记录的失败验收'}
    data = compact_result(row)
    failures = data['failures']
    if failures:
        first = failures[0]
        log = Path(first.get('log', ''))
        if log.is_file():
            first['log_tail'] = redact_text('\n'.join(log.read_text(encoding='utf-8', errors='replace').splitlines()[-20:]))
    return data


def cleanup(args):
    import test_resources
    return test_resources.sweep(args.historical, not args.apply)


def impact(paths=None):
    plan = test_runner.build_plan('l2', paths or None)
    return {'changed': plan['changed'], 'selection_reason': plan['selection_reason'],
            'backend_tests': plan['backend_tests'], 'browsers': plan['browsers'],
            'frontend_unit': plan['frontend'], 'frontend_build': plan['frontend_build'],
            'expanded_scope': plan['expanded_scope'],
            'reusable_backend_tests': plan['reusable_backend_tests'],
            'reuse_source': (plan['reuse_candidate'] or {}).get('run_id')}


def verify(args):
    command = [str(ROOT / '.venv/bin/python'), str(ROOT / 'scripts/test_runner.py')]
    command += args.args or ['l2']
    completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    latest = results()[0] if results() else None
    if completed.returncode == 0 and latest:
        return completed.returncode, compact_result(latest)
    output = {'status': 'failed', 'exit_code': completed.returncode,
              'output_tail': redact_text('\n'.join((completed.stdout + completed.stderr).splitlines()[-20:]))}
    if latest and latest.get('status') == 'failed':
        output['evidence_path'] = str(RUNS / str(latest.get('run_id')))
    return completed.returncode or 1, output


def summary():
    import test_resources
    rows = results()
    data = compact_result(rows[0]) if rows else {'status': 'not_run', 'token_usage': None}
    data['recent_levels'] = [{'level': row.get('level'), 'status': row.get('status'),
                              'duration_seconds': row.get('duration_seconds'),
                              'metrics': test_runner.coverage_stats(row)} for row in rows[:8]]
    data['cleanup_history'] = test_resources.cleanup_history()
    data['token_status'] = 'unavailable'
    return data


def main():
    json_output = '--json' in sys.argv
    argv = [item for item in sys.argv[1:] if item != '--json']
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('doctor', 'status', 'changes', 'errors', 'summary'):
        sub.add_parser(name, help=f'{name}; add --json for machine output')
    impact_parser = sub.add_parser('impact', help='Map effective changes to tests without running them')
    impact_parser.add_argument('--path', action='append', default=[])
    verify_parser = sub.add_parser('verify', help='Run the existing acceptance runner, default L2')
    verify_parser.add_argument('args', nargs=argparse.REMAINDER)
    cleanup_parser = sub.add_parser('cleanup', help='Preview test-resource cleanup by default')
    cleanup_parser.add_argument('--apply', action='store_true')
    cleanup_parser.add_argument('--historical', action='store_true')
    task_parser = sub.add_parser('task', help='Manage local task checkpoints')
    task_parser.add_argument('args', nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)

    code = 0
    if args.command == 'doctor':
        data = doctor(); code = int(data['status'] != 'passed')
    elif args.command == 'status':
        data = status()
    elif args.command in ('changes', 'impact'):
        state, _ = effective_changes()
        if args.command == 'changes':
            data = {'git': state['git'], 'baseline_status': state['baseline_status'],
                    'unverified': state['unverified'], 'verified_uncommitted': state['verified_uncommitted'],
                    'effective_changed': state['changed'], 'completely_unchanged': state['completely_unchanged']}
        else:
            data = impact(args.path)
    elif args.command == 'errors':
        data = errors(); code = int(data.get('status') == 'failed')
    elif args.command == 'cleanup':
        data = cleanup(args)
    elif args.command == 'summary':
        data = summary()
    elif args.command == 'verify':
        code, data = verify(args)
    elif args.command == 'task':
        completed = subprocess.run([str(ROOT / '.venv/bin/python'), str(ROOT / 'scripts/task_state.py')] + args.args)
        return completed.returncode
    if json_output:
        print(json.dumps(redact(data), ensure_ascii=False))
    else:
        print(json.dumps(redact(data), ensure_ascii=False, indent=2))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
