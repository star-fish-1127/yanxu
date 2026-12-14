#!/usr/bin/env python3
"""Local, atomic development-task checkpoints. No secrets or business data."""
import argparse
import fcntl
import hashlib
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / '.project'
STATE = DIRECTORY / 'tasks.json'
LOCK = DIRECTORY / 'tasks.lock'


def now():
    return datetime.now(timezone.utc).isoformat()


def load():
    if not STATE.is_file():
        return {'tasks': {}}
    try:
        data = json.loads(STATE.read_text(encoding='utf-8'))
        if not isinstance(data.get('tasks'), dict):
            raise ValueError
        return data
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise SystemExit(f'任务状态损坏，请先人工检查 {STATE}: {exc}')


def save(data):
    DIRECTORY.mkdir(exist_ok=True)
    with LOCK.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        temporary = STATE.with_suffix('.tmp')
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(temporary, STATE)


def fingerprint(files):
    """Hash only declared inputs; an empty list means the runner's full source fingerprint."""
    if not files:
        import test_runner
        return test_runner.fingerprints()[0]
    digest = hashlib.sha256()
    for name in sorted(set(files)):
        path = (ROOT / name).resolve()
        try:
            path.relative_to(ROOT.parent)
        except ValueError:
            raise SystemExit(f'任务输入超出投资工作区: {name}')
        digest.update(name.encode())
        if path.is_file():
            digest.update(path.read_bytes())
        else:
            digest.update(b'<missing>')
    return digest.hexdigest()


def commit():
    result = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'],
                            capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None


def get(data, task_id):
    try:
        return data['tasks'][task_id]
    except KeyError:
        raise SystemExit(f'任务不存在: {task_id}')


def start(args):
    data = load()
    if args.task_id in data['tasks']:
        raise SystemExit(f'任务已存在，请使用 resume: {args.task_id}')
    pending = list(dict.fromkeys(args.step))
    task = {
        'iteration': args.iteration, 'task_id': args.task_id, 'status': 'in_progress',
        'completed_steps': {}, 'pending_steps': pending, 'blockers': [],
        'modified_files': list(dict.fromkeys(args.file)),
        'verification': {'result': 'not_run'}, 'evidence': None,
        'git_commit': commit(), 'source_fingerprint': fingerprint(args.file),
        'updated_at': now(),
    }
    data['tasks'][args.task_id] = task
    save(data)
    return task


def transition(args):
    data = load()
    task = get(data, args.task_id)
    action = args.action
    if action == 'step':
        if args.name not in task['pending_steps']:
            raise SystemExit(f'步骤不在待执行列表: {args.name}')
        task['pending_steps'].remove(args.name)
        task['completed_steps'][args.name] = {'fingerprint': fingerprint(task['modified_files']), 'at': now()}
        task['status'] = 'in_progress'
    elif action == 'pause':
        task['status'] = 'paused'
    elif action == 'resume':
        current = fingerprint(task['modified_files'])
        valid, invalid = [], []
        for name, record in task['completed_steps'].items():
            (valid if record['fingerprint'] == current else invalid).append(name)
        for name in invalid:
            del task['completed_steps'][name]
            if name not in task['pending_steps']:
                task['pending_steps'].append(name)
        task['source_fingerprint'] = current
        task['status'] = 'in_progress'
        task['verification'] = {'result': 'not_run'} if invalid else task['verification']
        task['resumed_steps'] = valid
        task['invalidated_steps'] = invalid
    elif action == 'complete':
        if task['pending_steps']:
            raise SystemExit('仍有未完成步骤: ' + ','.join(task['pending_steps']))
        task['status'] = 'completed'
        task['verification'] = {'result': 'passed', 'at': now()}
        task['evidence'] = args.evidence
    elif action == 'fail':
        task['status'] = 'failed'
        task['verification'] = {'result': 'failed', 'at': now()}
        if args.blocker:
            task['blockers'] = [args.blocker]
    task['updated_at'] = now()
    task['git_commit'] = commit()
    save(data)
    return task


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    start_parser = sub.add_parser('start', help='Start a task with pending steps and optional input files')
    start_parser.add_argument('task_id')
    start_parser.add_argument('--iteration', default='E0')
    start_parser.add_argument('--step', action='append', default=[])
    start_parser.add_argument('--file', action='append', default=[])
    start_parser.set_defaults(handler=start)
    for name in ('pause', 'resume', 'complete', 'fail', 'step'):
        item = sub.add_parser(name, help=f'{name} a task')
        item.add_argument('task_id')
        if name == 'step':
            item.add_argument('name')
        if name == 'complete':
            item.add_argument('--evidence')
        if name == 'fail':
            item.add_argument('--blocker')
        item.set_defaults(handler=transition)
    status = sub.add_parser('status', help='Show one task or all local tasks')
    status.add_argument('task_id', nargs='?')
    args = parser.parse_args()
    if args.action == 'status':
        data = load()
        output = get(data, args.task_id) if args.task_id else data
    else:
        output = args.handler(args)
    print(json.dumps(output, ensure_ascii=False))


if __name__ == '__main__':
    raise SystemExit(main())
