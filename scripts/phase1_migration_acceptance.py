#!/usr/bin/env python3
"""P1-A01: formal data is read-only; every write targets a named isolated copy."""
import json
import os
import subprocess
import sys
from pathlib import Path

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "evidence/phase1-20261213-r1"
import uuid
from test_resources import clean_rehearsal

TEMP_ID = uuid.uuid4().hex[:12]
WORK = ROOT / "var/phase1-runs" / RUN.name / ("migration-" + TEMP_ID)
WORK.mkdir(parents=True, exist_ok=False)
CREATED = []
PYTHON = ROOT / ".venv/bin/python"
PSQL_BIN = Path("/opt/homebrew/Cellar/postgresql@14/14.13_2/bin")
ADMIN = "postgresql://zhaoxiang@127.0.0.1:5432/postgres"
BASE_URL = "postgresql+psycopg://zhaoxiang@127.0.0.1:5432"
NAMES = {key: f"yanxu_p1_{key}_{TEMP_ID}" for key in ("empty", "clone", "restore")}
LOG = RUN / "a01-migration.log"


def log(message):
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(message.rstrip() + "\n")


def run(args, env=None, stdout=None):
    log("$ " + " ".join(map(str, args)))
    result = subprocess.run(list(map(str, args)), cwd=ROOT / "backend", env=env,
                            stdout=stdout or subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if result.stdout:
        log(result.stdout)
    if result.returncode:
        raise RuntimeError(f"command failed {result.returncode}: {args}")
    return result.stdout


def recreate(name):
    with psycopg.connect(ADMIN, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        CREATED.append(name)
        (WORK/'.test-owner.json').write_text(json.dumps({'pid':os.getpid(), 'databases':CREATED}))


def alembic(name, target):
    env = dict(os.environ)
    env.update({"YANXU_DATABASE_URL": f"{BASE_URL}/{name}", "YANXU_VAR_DIR": str(WORK / name)})
    run([PYTHON, "-m", "alembic", "-c", "alembic.ini", "upgrade", target], env=env)


def schema(name):
    with psycopg.connect(f"postgresql://zhaoxiang@127.0.0.1:5432/{name}") as conn:
        tables = conn.execute("""SELECT table_name FROM information_schema.tables
            WHERE table_schema='public' AND table_type='BASE TABLE' AND table_name<>'alembic_version' ORDER BY 1""").fetchall()
        columns = conn.execute("""SELECT table_name,column_name,data_type,is_nullable,coalesce(column_default,'')
            FROM information_schema.columns WHERE table_schema='public' AND table_name<>'alembic_version'
            ORDER BY 1,2""").fetchall()
        revision = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        counts = {table: conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))).fetchone()[0]
                  for table in ("research_version", "forecast", "valuation", "holding", "artifact", "source", "quote")}
    return {"tables": tables, "columns": columns, "revision": revision, "counts": counts}


def main():
    LOG.write_text("P1-A01 isolated migration acceptance\n", encoding="utf-8")
    for name in NAMES.values():
        recreate(name)
    alembic(NAMES["empty"], "head")
    dump_0003 = WORK / "formal-0003.dump"
    with dump_0003.open("wb") as output:
        run([PSQL_BIN / "pg_dump", "--format=custom", "--no-owner", "--dbname=yanxu"], stdout=output)
    with psycopg.connect(ADMIN, autocommit=True) as conn:
        with dump_0003.open("rb") as source:
            # pg_restore reads the dump file; no formal database session is modified.
            pass
    run([PSQL_BIN / "pg_restore", "--no-owner", "--exit-on-error", f"--dbname={NAMES['clone']}", dump_0003])
    before = schema(NAMES["clone"])
    assert before["revision"] == "20261213_0003", before["revision"]
    alembic(NAMES["clone"], "head")
    upgraded = schema(NAMES["clone"])
    env = dict(os.environ)
    env.update({"YANXU_DATABASE_URL": f"{BASE_URL}/{NAMES['clone']}", "YANXU_VAR_DIR": str(WORK / "clone-downgrade")})
    run([PYTHON, "-m", "alembic", "-c", "alembic.ini", "downgrade", "20261213_0003"], env=env)
    downgraded = schema(NAMES["clone"])
    assert downgraded["counts"] == before["counts"]
    alembic(NAMES["clone"], "head")
    final = schema(NAMES["clone"])
    empty = schema(NAMES["empty"])
    assert final["tables"] == empty["tables"]
    assert final["columns"] == empty["columns"]
    assert final["counts"] == before["counts"]
    upgraded_dump = WORK / "clone-0004.dump"
    with upgraded_dump.open("wb") as output:
        run([PSQL_BIN / "pg_dump", "--format=custom", "--no-owner", f"--dbname={NAMES['clone']}"], stdout=output)
    run([PSQL_BIN / "pg_restore", "--no-owner", "--exit-on-error", f"--dbname={NAMES['restore']}", upgraded_dump])
    restored = schema(NAMES["restore"])
    assert restored["tables"] == final["tables"] and restored["columns"] == final["columns"]
    assert restored["counts"] == final["counts"]
    hash_file = ROOT / "evidence/baseline/original-assets.sha256.json"
    expected = json.loads(hash_file.read_text(encoding="utf-8"))
    import hashlib
    actual = {relative: hashlib.sha256((ROOT.parent / relative).read_bytes()).hexdigest() for relative in expected}
    assert actual == expected, "original research assets changed"
    report = {"test": "P1-A01", "passed": True, "databases": NAMES, "formal_write": False,
              "empty_vs_0003_clone_same_structure": True, "downgrade_0004_to_0003": True,
              "second_upgrade": True, "backup_restore": True, "original_hashes_unchanged": True,
              "business_table_count": len(final["tables"]), "formal_counts": final["counts"]}
    (RUN / "a01-migration.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    finally:
        clean_rehearsal(CREATED, WORK)
