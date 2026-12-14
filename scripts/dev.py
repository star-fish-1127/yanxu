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


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, json.JSONDecodeError):
        return default


def results():
    return sorted((read_json(path, {}) for path in RUNS.glob('*/result.json')),
                  key=lambda row: row.get('started_at', ''), reverse=True)


def compact_result(row):
    stats = row.get('stats', {})
    resumed = row.get('resumed_steps', {})
    return {
        'status': row.get('status'), 'run_id': row.get('run_id'),
        'duration_seconds': row.get('duration_seconds'),
        'executed': stats.get('tests', 0),
        'failed': stats.get('failures', 0) + stats.get('errors', 0),
        'skipped': stats.get('skipped', 0),
        'reused': int(bool(row.get('reuse', {}).get('used'))),
        'reused_steps': len(resumed),
        'retry_count': int(bool(resumed or row.get('continued_backend_files'))),
        'timings': row.get('timings', {}),
        'evidence_path': str(RUNS / str(row.get('run_id'))),
        'failures': row.get('failures', []),
    }


def git_changes():
    result = subprocess.run(['git', '-C', str(ROOT), 'status', '--porcelain=v1', '-z'],
                            capture_output=True)
    if result.returncode:
        return {'available': False, 'added': [], 'modified': [], 'deleted': [], 'untracked': []}
    entries = result.stdout.decode('utf-8', errors='replace').split('\0')
    groups = {'added': [], 'modified': [], 'deleted': [], 'untracked': []}
    index = 0
    while index < len(entries) - 1:
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        code, name = entry[:2], entry[3:]
        if code[0] in 'RC':
            index += 1  # skip the rename/copy source
        if code == '??':
            groups['untracked'].append(name)
        elif 'D' in code:
            groups['deleted'].append(name)
        elif 'A' in code:
            groups['added'].append(name)
        else:
            groups['modified'].append(name)
    return {'available': True, **groups}


def unverified_changes():
    baseline = read_json(BASELINE)
    if baseline is None:
        return {'available': False, 'changed': [], 'reason': '尚无已验证文件基线'}
    hashes = test_runner.fingerprints()[1]
    changed = sorted({name for name, value in hashes.items() if baseline.get(name) != value}
                     | {name for name in baseline if name not in hashes})
    return {'available': True, 'changed': changed}


def effective_changes():
    git = git_changes()
    unverified = unverified_changes()
    git_names = {name for key, values in git.items() if isinstance(values, list) for name in values}
    changed = sorted(git_names | set(unverified['changed']))
    return git, unverified, changed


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


def redact(text):
    return re.sub(r'(?i)(authorization|cookie|api[_-]?key|token|secret)(["\s:=]+)[^\s,"}]+', r'\1\2<redacted>', text)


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
            first['log_tail'] = redact('\n'.join(log.read_text(encoding='utf-8', errors='replace').splitlines()[-20:]))
    return data


def cleanup(args):
    import test_resources
    return test_resources.sweep(args.historical, not args.apply)


def verify(args):
    command = [str(ROOT / '.venv/bin/python'), str(ROOT / 'scripts/test_runner.py')]
    command += args.args or ['l2']
    completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    latest = results()[0] if results() else None
    if completed.returncode == 0 and latest:
        return completed.returncode, compact_result(latest)
    output = {'status': 'failed', 'exit_code': completed.returncode,
              'output_tail': redact('\n'.join((completed.stdout + completed.stderr).splitlines()[-20:]))}
    if latest and latest.get('status') == 'failed':
        output['evidence_path'] = str(RUNS / str(latest.get('run_id')))
    return completed.returncode or 1, output


def summary():
    row = results()[0] if results() else {}
    data = compact_result(row) if row else {'status': 'not_run'}
    cleanup_files = [ROOT / 'evidence/cleanup-resume-1214/cleanup.json',
                     ROOT / 'evidence/cleanup-resume-1214/cleanup-final.json']
    records = [read_json(path, {}) for path in cleanup_files]
    data['resource_cleanup'] = {
        'databases': sum(item.get('databases', 0) for item in records),
        'directories': sum(item.get('directories', 0) for item in records),
        'database_bytes': sum(item.get('database_bytes', 0) for item in records),
        'file_bytes': sum(item.get('file_bytes', 0) for item in records),
    }
    data['token_usage'] = None
    data['token_status'] = 'not_available'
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
        git, unverified, changed = effective_changes()
        if args.command == 'changes':
            data = {'git': git, 'unverified': unverified, 'effective_changed': changed}
        else:
            selected = args.path or changed
            tests, browsers, frontend, broad = test_runner.select_incremental(selected)
            data = {'changed': selected, 'backend_tests': sorted(test_runner.expand_tests(tests)),
                    'browsers': browsers, 'frontend': frontend, 'expanded_scope': broad}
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
        print(json.dumps(data, ensure_ascii=False))
    else:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
