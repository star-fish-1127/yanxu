#!/usr/bin/env python3
"""Local atomic task checkpoints with evidence validation and transactional writes."""
import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from redaction import redact, redact_text

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / '.project'
STATE = DIRECTORY / 'tasks.json'
LOCK = DIRECTORY / 'tasks.lock'


class TaskError(Exception):
    pass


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
        raise TaskError(f'任务状态损坏，请先人工检查 {STATE}: {exc}')


def save_unlocked(data):
    temporary = STATE.with_suffix('.tmp')
    temporary.write_text(json.dumps(redact(data), ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(temporary, STATE)


@contextmanager
def transaction():
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    with LOCK.open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            data = load()
            yield data
        except TaskError:
            save_unlocked(data)
            raise
        else:
            save_unlocked(data)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def fingerprint(files):
    if not files:
        import test_runner
        return test_runner.fingerprints()[0]
    digest = hashlib.sha256()
    for name in sorted(set(files)):
        path = (ROOT / name).resolve()
        try:
            path.relative_to(ROOT.parent)
        except ValueError:
            raise TaskError(f'任务输入超出投资工作区: {name}')
        digest.update(name.encode())
        digest.update(path.read_bytes() if path.is_file() else b'<missing>')
    return digest.hexdigest()


def commit():
    result = subprocess.run(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else None


def get(data, task_id):
    try:
        return data['tasks'][task_id]
    except KeyError:
        raise TaskError(f'任务不存在: {task_id}')


def invalidate(task):
    valid, invalid = [], []
    for name, record in list(task['completed_steps'].items()):
        files = record.get('files', task['modified_files'])
        if record['fingerprint'] == fingerprint(files):
            valid.append(name)
        else:
            invalid.append(name)
            del task['completed_steps'][name]
            if name not in task['pending_steps']:
                task['pending_steps'].append(name)
    task['invalidated_steps'] = invalid
    task['invalidation_reasons'] = {name: '相关输入指纹已变化' for name in invalid}
    task['resumed_steps'] = valid
    task['source_fingerprint'] = fingerprint(task['modified_files'])
    return valid, invalid


def junit_evidence(path):
    try:
        root = ET.parse(path).getroot()
        if root.tag not in ('testsuite', 'testsuites'):
            return None, 'JUnit 缺少 testsuite'
        suites = list(root.iter('testsuite'))
        if not suites:
            return None, 'JUnit 缺少 testsuite'

        def actual_cases(node):
            cases = list(node.iter('testcase'))
            return {name: len(cases) if name == 'tests' else sum(case.find(tag) is not None for case in cases)
                    for name, tag in (('tests', ''), ('failures', 'failure'), ('errors', 'error'), ('skipped', 'skipped'))}

        def declared_stats(node, required):
            stats = {}
            for name in ('tests', 'failures', 'errors', 'skipped'):
                if name not in node.attrib:
                    if required:
                        return None, f'JUnit 缺少统计字段 {name}'
                    continue
                stats[name] = int(node.attrib[name])
                if stats[name] < 0:
                    raise ValueError
            return stats, None

        # Validate every suite against its own subtree. The final aggregate walks each
        # testcase once, so nested parent/child declarations cannot double-count it.
        for suite in suites:
            declared, error = declared_stats(suite, True)
            if error:
                return None, error
            if declared != actual_cases(suite):
                return None, 'JUnit 声明统计与实际 testcase 不一致'
        if root.tag == 'testsuites':
            declared, error = declared_stats(root, False)
            if error:
                return None, error
            actual = actual_cases(root)
            if any(declared[name] != actual[name] for name in declared):
                return None, 'JUnit 汇总声明与实际 testcase 不一致'
        return actual_cases(root), None
    except (OSError, ValueError, ET.ParseError):
        return None, 'JUnit 不存在、不可读取或格式无效'


def automation_evidence_error(evidence_path, data):
    metrics = data.get('metrics')
    if not isinstance(metrics, dict):
        return '自动化测试证据缺少 metrics'
    required = {'executed', 'reused', 'coverage', 'failed', 'skipped'}
    if not required <= set(metrics):
        return '自动化测试证据缺少关键统计字段'
    if any(isinstance(metrics.get(name), bool) or not isinstance(metrics.get(name), int) or metrics[name] < 0
           for name in required):
        return '自动化测试统计必须是非负整数'
    if metrics['failed'] or metrics.get('errors', 0):
        return '通过摘要仍声明失败或错误'
    if metrics['coverage'] <= 0 or metrics['executed'] + metrics['reused'] != metrics['coverage']:
        return '自动化测试覆盖统计自相矛盾'
    declared = data.get('junit')
    if not isinstance(declared, str) or not declared.strip():
        return '自动化测试证据缺少 JUnit 关联'
    junit = (evidence_path.parent / declared).resolve()
    try:
        junit.relative_to(evidence_path.parent.resolve())
    except ValueError:
        return 'JUnit 路径超出允许的证据目录'
    stats, error = junit_evidence(junit)
    if error:
        return error
    if stats['failures'] or stats['errors']:
        return 'JUnit 实际存在失败或错误'
    if stats['tests'] <= 0 or stats['tests'] == stats['skipped']:
        return '必须执行的测试全部跳过或零覆盖'
    if (metrics['coverage'], metrics['failed'], metrics['skipped']) != (stats['tests'], stats['failures'] + stats['errors'], stats['skipped']):
        return '摘要统计与实际 JUnit 不一致'
    return None


def evidence_error(task, evidence):
    if not evidence:
        return '缺少验收证据'
    path = (ROOT / evidence).resolve()
    try:
        path.relative_to(ROOT.parent)
        if not path.is_file() or path.stat().st_size > 1024 * 1024:
            return '验收证据文件不存在或过大'
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, json.JSONDecodeError):
        return '验收证据不可读取'
    if data.get('status') != 'passed':
        return '验收证据状态不是 passed'
    if data.get('task_id') != task['task_id']:
        return '验收证据属于其他任务'
    if data.get('source_fingerprint') != fingerprint(task['modified_files']):
        return '验收证据输入版本不匹配'
    if not set(task['completed_steps']) <= set(data.get('covered_steps', [])):
        return '验收证据未覆盖全部已完成步骤'
    if 'metrics' in data or 'junit' in data:
        return automation_evidence_error(path, data)
    document_steps = {'document', 'docs', 'documentation'}
    if not task['completed_steps'] or not set(task['completed_steps']) <= document_steps:
        return '非文档任务缺少自动化测试统计与 JUnit'
    return None  # Pure documentation/manual evidence does not require JUnit.


def start_unlocked(args, data):
    if args.task_id in data['tasks']:
        raise TaskError(f'任务已存在，请使用 resume: {args.task_id}')
    files = list(dict.fromkeys(args.file))
    data['tasks'][args.task_id] = {
        'iteration': args.iteration, 'task_id': args.task_id, 'status': 'in_progress',
        'completed_steps': {}, 'pending_steps': list(dict.fromkeys(args.step)), 'blockers': [],
        'modified_files': files, 'verification': {'result': 'not_run'}, 'evidence': None,
        'git_commit': commit(), 'source_fingerprint': fingerprint(files), 'updated_at': now(),
    }
    return data['tasks'][args.task_id]


def transition_unlocked(args, data):
    task = get(data, args.task_id)
    action = args.action
    if action == 'step':
        if task['status'] != 'in_progress' or args.name not in task['pending_steps']:
            raise TaskError(f'非法步骤完成: {args.name}')
        files = list(dict.fromkeys(getattr(args, 'file', None) or task['modified_files']))
        for name in files:
            if name not in task['modified_files']:
                task['modified_files'].append(name)
        task['pending_steps'].remove(args.name)
        task['completed_steps'][args.name] = {'fingerprint': fingerprint(files), 'files': files, 'at': now()}
    elif action == 'pause':
        if task['status'] != 'in_progress':
            raise TaskError('仅进行中的任务可以暂停')
        task['status'] = 'paused'
    elif action == 'resume':
        if task['status'] not in ('paused', 'failed', 'in_progress'):
            raise TaskError('当前状态不能恢复')
        _, invalid = invalidate(task)
        task['status'] = 'in_progress'
        if invalid:
            task['verification'] = {'result': 'not_run'}
    elif action == 'complete':
        _, invalid = invalidate(task)
        if task['pending_steps']:
            task['status'] = 'in_progress'
            task['verification'] = {'result': 'not_run'}
            raise TaskError('仍有未完成或失效步骤: ' + ','.join(task['pending_steps']))
        error = evidence_error(task, args.evidence)
        if error:
            task['status'] = 'developed'
            task['verification'] = {'result': 'not_run' if error == '缺少验收证据' else 'invalid_evidence',
                                    'reason': error}
            raise TaskError(error)
        else:
            task['status'] = 'completed'
            task['verification'] = {'result': 'passed', 'at': now()}
            task['evidence'] = args.evidence
    elif action == 'fail':
        if task['status'] == 'completed':
            raise TaskError('已完成任务不能改为失败')
        task['status'] = 'failed'
        task['verification'] = {'result': 'failed', 'at': now()}
        if args.blocker:
            task['blockers'] = [redact_text(args.blocker)]
    task['updated_at'] = now()
    task['git_commit'] = commit()
    return task


def execute(args):
    try:
        with transaction() as data:
            return start_unlocked(args, data) if args.action == 'start' else transition_unlocked(args, data)
    except TaskError as exc:
        raise SystemExit(str(exc))


def start(args):
    args.action = 'start'
    return execute(args)


def transition(args):
    return execute(args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    start_parser = sub.add_parser('start', help='Start a task with pending steps and optional input files')
    start_parser.add_argument('task_id')
    start_parser.add_argument('--iteration', default='E0')
    start_parser.add_argument('--step', action='append', default=[])
    start_parser.add_argument('--file', action='append', default=[])
    for name in ('pause', 'resume', 'complete', 'fail', 'step'):
        item = sub.add_parser(name, help=f'{name} a task')
        item.add_argument('task_id')
        if name == 'step':
            item.add_argument('name')
            item.add_argument('--file', action='append', default=[])
        if name == 'complete':
            item.add_argument('--evidence')
        if name == 'fail':
            item.add_argument('--blocker')
    status = sub.add_parser('status', help='Show one task or all local tasks')
    status.add_argument('task_id', nargs='?')
    args = parser.parse_args()
    if args.action == 'status':
        output = get(load(), args.task_id) if args.task_id else load()
    else:
        output = execute(args)
    print(json.dumps(redact(output), ensure_ascii=False))


if __name__ == '__main__':
    raise SystemExit(main())
