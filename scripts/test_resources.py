"""Project-scoped PostgreSQL and scratch space lifecycle. No FORCE, no production paths."""
import argparse
import atexit
import fcntl
import json
import os
import re
import shutil
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
VAR = ROOT / 'var'
ADMIN = 'postgresql://zhaoxiang@127.0.0.1:5432/postgres'
RUN_ID = r'[0-9a-f]{12}'
KINDS = {
    'test-runs': (RUN_ID, 'yanxu_test_'),
    'e2e-round3': (RUN_ID, 'yanxu_e2e_'),
    'e2e-phase1': ('p1-' + RUN_ID, 'yanxu_e2e_'),
    'e2e-phase12': ('p12-' + RUN_ID, 'yanxu_e2e_'),
}
# Only historical rehearsal targets explicitly created by this project's scripts.
LEGACY_DB = {'yanxu_p1_a01_' + k for k in ('empty','clone','restore')} | {
    'yanxu_p12_' + k for k in ('empty','clone3','clone4','restore')}
LEGACY_DB.update({'yanxu_migration_test_20261213', 'yanxu_phase1_migration_smoke',
                  'yanxu_restore_test_20261213', 'yanxu_test'})
TEMP_DB = re.compile(r'yanxu_(?:test|e2e(?:_p1|_p12)?|p(?:1|12)_(?:empty|clone[34]?|restore))_' + RUN_ID)
MARKER = '.test-owner.json'
HISTORY = VAR / 'test-runs/cleanup-history.jsonl'


def cleanup_current(total):
    return {'databases': total.get('databases', 0), 'directories': total.get('directories', 0),
            'bytes': total.get('database_bytes', 0) + total.get('file_bytes', 0),
            'kept': total.get('kept', [])}


def record_cleanup(total):
    current = cleanup_current(total)
    if not current['databases'] and not current['directories'] and not current['kept']:
        return
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    record = {'cleanup_id': uuid.uuid4().hex, 'at': datetime.now(timezone.utc).isoformat(), **current}
    with HISTORY.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with HISTORY.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(record, ensure_ascii=False) + '\n')


def cleanup_history():
    records = {}
    if HISTORY.is_file():
        for line in HISTORY.read_text(encoding='utf-8').splitlines():
            try:
                record = json.loads(line)
                records[record['cleanup_id']] = record
            except (ValueError, KeyError, json.JSONDecodeError):
                continue
    rows = list(records.values())
    return {'databases': sum(row.get('databases', 0) for row in rows),
            'directories': sum(row.get('directories', 0) for row in rows),
            'bytes': sum(row.get('bytes', 0) for row in rows),
            'records': len(rows)}


def runtime_db(path):
    group = path.parent.name
    pattern, prefix = KINDS[group]
    if (path != VAR/group/path.name or not re.fullmatch(pattern, path.name)
            or path.resolve() != path or (path/'.keep-runtime').exists()):
        raise ValueError(f'Not disposable: {path}')
    return prefix + path.name.replace('-', '_')


def drop_idle(conn, name, historical=False, dry=False):
    if not TEMP_DB.fullmatch(name) and not (historical and name in LEGACY_DB):
        raise ValueError('Refusing non-test database: ' + name)
    row = conn.execute("""SELECT pg_get_userbyid(datdba)=current_user, pg_database_size(oid),
        EXISTS (SELECT 1 FROM pg_stat_activity WHERE datid=d.oid)
        FROM pg_database d WHERE datname=%s""", (name,)).fetchone()
    if row is None:
        return True, 0
    owner, size, busy = row
    if busy or not owner:
        print('kept busy/non-owned', name, file=sys.stderr)
        return False, 0
    if not dry:
        # PostgreSQL itself rejects new connections racing this check.
        conn.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(name)))
    return True, size


def mark_runtime(path):
    name = runtime_db(path)
    path.mkdir(exist_ok=True, parents=True)
    (path/MARKER).write_text(json.dumps({'pid':os.getpid(), 'database':name}))
    atexit.register(cleanup_runtime, path)


def cleanup_runtime(path):
    name = runtime_db(path)
    if not path.is_dir():
        return
    marker = path/MARKER
    if not marker.is_file() or json.loads(marker.read_text())['database'] != name:
        raise ValueError('Missing matching runtime marker')
    with psycopg.connect(ADMIN, autocommit=True) as conn:
        if not drop_idle(conn, name)[0]:
            raise RuntimeError('Database still connected: ' + name)
    shutil.rmtree(path)


def clean_rehearsal(names, work):
    if work.parent.parent not in (VAR/'phase12-runs', VAR/'phase1-runs') or work.resolve()!=work:
        raise ValueError('Unexpected rehearsal directory')
    if not re.fullmatch('migration-' + RUN_ID, work.name):
        raise ValueError('Missing rehearsal ID')
    with psycopg.connect(ADMIN, autocommit=True) as conn:
        for name in names:
            if not name.endswith('_'+work.name[10:]) or not drop_idle(conn,name)[0]:
                raise RuntimeError('Unverified or active rehearsal: '+name)
    shutil.rmtree(work)


def alive(pid):
    try:
        os.kill(pid,0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def sweep(historical=False, dry=True):
    """Sweep marked dead workers. Old unmarked files require explicit historical mode."""
    total = {'databases':0, 'database_bytes':0, 'directories':0, 'file_bytes':0, 'kept':[]}
    # A clean run (including a cache hit) needs no PostgreSQL session.
    if not historical:
        patterns = [f'{group}/*/{MARKER}' for group in KINDS]
        patterns += [f'{group}/*/migration-*/{MARKER}' for group in ('phase1-runs','phase12-runs')]
        if not any(next(VAR.glob(pattern), None) for pattern in patterns):
            return total
    def remove(path):
        if path.resolve()!=path or not path.is_dir() or not path.is_relative_to(VAR):
            raise ValueError(f'Unsafe cleanup path: {path}')
        total['file_bytes'] += sum(p.lstat().st_size for p in path.rglob('*') if not p.is_symlink() and p.is_file())
        if not dry:
            shutil.rmtree(path)
        total['directories'] += 1

    with psycopg.connect(ADMIN, autocommit=True) as conn:
        def release(name):
            ok,size = drop_idle(conn,name,historical,dry)
            if size:
                total['databases'] += 1
                total['database_bytes'] += size
            if not ok:
                total['kept'].append(name)
            return ok

        for group,(pattern,_) in KINDS.items():
            paths = [p for p in (VAR/group).glob('*') if re.fullmatch(pattern,p.name) and p.is_dir() and not p.is_symlink()]
            # app.sh uses the latest phase-one sandbox for normal interactive work.
            pinned = max((p for p in paths if not (p/MARKER).exists()),key=lambda p:p.stat().st_mtime,default=None) if group=='e2e-phase1' else None
            for path in paths:
                if path == pinned or (path/'.keep-runtime').exists():
                    total['kept'].append(path.name)
                    continue
                name = runtime_db(path)
                marker = path/MARKER
                if marker.is_file():
                    data = json.loads(marker.read_text())
                    if data.get('database')!=name or alive(data['pid']):
                        continue
                elif not historical or time.time()-path.stat().st_mtime < 300:
                    continue
                elif group=='test-runs':
                    if not all((path/x).is_dir() for x in ('versions','imports','jobs','logs')):
                        continue
                elif (path/'runtime.json').is_file():
                    data=json.loads((path/'runtime.json').read_text())
                    if data.get('database')!=name or data.get('run_id')!=path.name:
                        continue
                elif not (path/'formal-0003.dump').exists() and any(path.iterdir()):
                    continue
                if release(name):
                    remove(path)
        for group in ('phase1-runs','phase12-runs'):
            for work in (VAR/group).glob('*/migration-*'):
                marker = work/MARKER
                if not marker.is_file() or work.resolve()!=work or not re.fullmatch('migration-'+RUN_ID,work.name):
                    continue
                data = json.loads(marker.read_text())
                if alive(data['pid']):
                    continue
                names=data['databases']
                if all(TEMP_DB.fullmatch(n) and n.endswith('_'+work.name[10:]) for n in names):
                    if all(release(n) for n in names):
                        remove(work)
        if historical:
            for name in sorted(LEGACY_DB):
                release(name)
            for path in (VAR/'test-runs/acceptance').glob('*/browser-dist'):
                if re.fullmatch(r'\d{8}T\d{6}-l[234]',path.parent.name) and (path/'index.html').is_file():
                    remove(path)
            for name in ('review-1214-ui','round3-frontend-build','recheck-1214-build',
                         'phase12-independent-build','phase1-review-build','phase1-recheck-build','independent-1214-final-ui'):
                path=VAR/name
                if (path/'index.html').is_file() and (path/'assets').is_dir():
                    remove(path)
            for name in ('phase12-runs','phase1-runs'):
                for path in (VAR/name).glob('*/migration'):
                    if (path/'formal-0003.dump').is_file() and time.time()-path.stat().st_mtime>300:
                        remove(path)
    if not dry:
        record_cleanup(total)
    return total


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--historical',action='store_true')
    parser.add_argument('--apply',action='store_true')
    options=parser.parse_args()
    print(json.dumps(sweep(options.historical,not options.apply),ensure_ascii=False))
