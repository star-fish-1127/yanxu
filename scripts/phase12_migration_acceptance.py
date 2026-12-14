#!/usr/bin/env python3
"""A01 phase-12 migration rehearsal; every write is in a named isolated database."""
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
# The 2026-12-13 delivery evidence stays untouched; a later run writes to its own folder
# (the acceptance runner passes YANXU_MIGRATION_RUN=<run dir>).
RUN = Path(os.environ.get("YANXU_MIGRATION_RUN") or ROOT / "evidence/phase12-20261213-r1")
RUN.mkdir(parents=True, exist_ok=True)
import uuid
from test_resources import clean_rehearsal

TEMP_ID = uuid.uuid4().hex[:12]
WORK = ROOT / "var/phase12-runs" / RUN.name / ("migration-" + TEMP_ID)
WORK.mkdir(parents=True, exist_ok=False)
CREATED = []
PYTHON = ROOT / ".venv/bin/python"
PSQL_BIN = Path("/opt/homebrew/Cellar/postgresql@14/14.13_2/bin")
ADMIN = "postgresql://zhaoxiang@127.0.0.1:5432/postgres"
BASE_URL = "postgresql+psycopg://zhaoxiang@127.0.0.1:5432"
PLAIN_URL = "postgresql://zhaoxiang@127.0.0.1:5432"
NAMES = {key: f"yanxu_p12_{key}_{TEMP_ID}" for key in ("empty", "clone3", "clone4", "restore")}
LOG = RUN / "a01-migration.log"


def log(message):
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(str(message).rstrip() + "\n")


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
    env.update({"YANXU_DATABASE_URL": f"{BASE_URL}/{name}", "YANXU_VAR_DIR": str(WORK / name / target)})
    run([PYTHON, "-m", "alembic", "-c", "alembic.ini", "upgrade" if not target.startswith("-") else "downgrade", target.lstrip("-")], env=env)


def schema(name):
    with psycopg.connect(f"{PLAIN_URL}/{name}") as conn:
        tables = [row[0] for row in conn.execute("""SELECT table_name FROM information_schema.tables
            WHERE table_schema='public' AND table_type='BASE TABLE' AND table_name<>'alembic_version' ORDER BY 1""")]
        columns = conn.execute("""SELECT table_name,column_name,data_type,is_nullable,coalesce(column_default,''),
            coalesce(numeric_precision,0),coalesce(numeric_scale,0),coalesce(character_maximum_length,0)
            FROM information_schema.columns WHERE table_schema='public' AND table_name<>'alembic_version' ORDER BY 1,2""").fetchall()
        constraints = conn.execute("""SELECT conrelid::regclass::text,conname,pg_get_constraintdef(oid)
            FROM pg_constraint WHERE connamespace='public'::regnamespace ORDER BY 1,2""").fetchall()
        indexes = conn.execute("""SELECT tablename,indexname,indexdef FROM pg_indexes
            WHERE schemaname='public' ORDER BY 1,2""").fetchall()
        revision = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        counts = {table: conn.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table))).fetchone()[0] for table in tables}
    return {"tables": tables, "columns": columns, "constraints": constraints, "indexes": indexes, "revision": revision, "counts": counts}


def normalize_index(table, name, definition):
    # pg_restore can deparse the same text[] predicate with a different cast layout.
    # Keep the index identity/columns and every predicate value; normalize only syntax.
    def array_content(match):
        values = re.findall(r"'([^']*)'", match.group(1))
        return "ARRAY[" + ",".join(repr(value) for value in values) + "]"
    normalized = re.sub(r"ARRAY\[(.*?)\](?::text\[\])?", array_content, definition)
    normalized = normalized.replace("::character varying", "").replace("::text[]", "").replace("::text", "")
    normalized = re.sub(r"[\s()]+", "", normalized)
    return table, name, normalized


def structure(row):
    # Auto-generated legacy constraint names are not semantic schema differences.
    normalized = {key: row[key] for key in ("tables", "columns", "revision")}
    normalized["constraints"] = sorted((table, definition) for table, _name, definition in row["constraints"])
    normalized["indexes"] = sorted(normalize_index(*item) for item in row["indexes"])
    return normalized


def original_hashes():
    expected = json.loads((ROOT / "evidence/baseline/original-assets.sha256.json").read_text(encoding="utf-8"))
    actual = {relative: hashlib.sha256((ROOT.parent / relative).read_bytes()).hexdigest() for relative in expected}
    assert actual == expected, "original research assets changed"
    return actual


def skill_hashes():
    root = ROOT.parent / ".skills"
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for name in ("hk-stock-tracker", "hk-deep-research") for path in sorted((root / name).rglob("*")) if path.is_file()}


def main():
    LOG.write_text("P1-A01 phase-12 isolated migration acceptance\n", encoding="utf-8")
    assets_before = original_hashes()
    skills_before = skill_hashes()
    formal_before = schema("yanxu")
    assert formal_before["revision"] == "20261213_0003", formal_before["revision"]
    for name in NAMES.values():
        recreate(name)
    alembic(NAMES["empty"], "head")
    dump_0003 = WORK / "formal-0003.dump"
    with dump_0003.open("wb") as output:
        run([PSQL_BIN / "pg_dump", "--format=custom", "--no-owner", "--dbname=yanxu"], stdout=output)
    for key in ("clone3", "clone4"):
        run([PSQL_BIN / "pg_restore", "--no-owner", "--exit-on-error", f"--dbname={NAMES[key]}", dump_0003])
    before3 = schema(NAMES["clone3"])
    before4 = schema(NAMES["clone4"])
    assert before3["revision"] == before4["revision"] == "20261213_0003"
    old_counts = before3["counts"]

    alembic(NAMES["clone3"], "head")
    final3 = schema(NAMES["clone3"])
    alembic(NAMES["clone4"], "20261213_0004")
    at4 = schema(NAMES["clone4"])
    assert at4["revision"] == "20261213_0004"
    assert {key: value for key, value in at4["counts"].items() if key in old_counts} == old_counts
    alembic(NAMES["clone4"], "head")
    final4 = schema(NAMES["clone4"])
    empty = schema(NAMES["empty"])
    # The head revision advances as migrations are appended; never pin it to an old id.
    head = subprocess.run([str(PYTHON), "-m", "alembic", "-c", "alembic.ini", "heads"], cwd=ROOT / "backend",
        capture_output=True, text=True, check=True).stdout.strip().split()[0]
    assert final3["revision"] == final4["revision"] == empty["revision"] == head, (final3["revision"], head)
    assert structure(final3) == structure(final4) == structure(empty)
    # B02: the appended 0007 migration must land in every rehearsal path and must mark
    # old unitless compatibility archives as pending review rather than guessing 元.
    unit_columns = {name for table, name, *_ in empty["columns"] if table == "actual_record"}
    assert {"value_unit", "value_currency", "metric_code", "normalized_value", "normalized_unit",
            "normalized_currency", "normalized_difference", "entry_type", "unit_status"} <= unit_columns
    with psycopg.connect(f"{PLAIN_URL}/{NAMES['clone3']}") as conn:
        statuses = conn.execute("SELECT entry_type, unit_status, count(*) FROM actual_record GROUP BY 1,2 ORDER BY 1,2").fetchall()
    assert all(status in {"standard_fact", "legacy_archive"} and unit in {"verified", "pending_review"}
               for status, unit, _ in statuses), statuses
    log("actual_record unit contract statuses=" + str(statuses))
    for final in (final3, final4):
        assert {key: value for key, value in final["counts"].items() if key in old_counts} == old_counts

    # One-step rollback from head is rehearsed first (covers the newest appended
    # migration), then the deeper 0005 -> 0004 case, and the copy is upgraded again.
    alembic(NAMES["clone4"], "-head-1")
    step_back = schema(NAMES["clone4"])
    assert {key: value for key, value in step_back["counts"].items() if key in old_counts} == old_counts
    assert "value_unit" not in {name for table, name, *_ in step_back["columns"] if table == "actual_record"}
    alembic(NAMES["clone4"], "head")
    assert structure(schema(NAMES["clone4"])) == structure(empty)
    alembic(NAMES["clone4"], "-20261213_0004")
    rolled = schema(NAMES["clone4"])
    assert rolled["revision"] == "20261213_0004"
    assert {key: value for key, value in rolled["counts"].items() if key in old_counts} == old_counts
    alembic(NAMES["clone4"], "head")
    assert structure(schema(NAMES["clone4"])) == structure(empty)

    upgraded_dump = WORK / "clone-0005.dump"
    with upgraded_dump.open("wb") as output:
        run([PSQL_BIN / "pg_dump", "--format=custom", "--no-owner", f"--dbname={NAMES['clone3']}"], stdout=output)
    run([PSQL_BIN / "pg_restore", "--no-owner", "--exit-on-error", f"--dbname={NAMES['restore']}", upgraded_dump])
    restored = schema(NAMES["restore"])
    assert structure(restored) == structure(final3) and restored["counts"] == final3["counts"]
    formal_after = schema("yanxu")
    assert structure(formal_after) == structure(formal_before) and formal_after["counts"] == formal_before["counts"]
    assert original_hashes() == assets_before and skill_hashes() == skills_before
    report = {"test": "P1-A01", "passed": True, "databases": NAMES, "formal_write": False,
        "empty_0003_and_0004_same_structure": True, "rollback_0005_to_0004": True,
        "second_upgrade": True, "backup_restore": True, "formal_revision": formal_after["revision"],
        "formal_counts_unchanged": True, "original_asset_count": len(assets_before),
        "original_hashes_unchanged": True, "skill_file_count": len(skills_before), "skill_hashes_unchanged": True,
        "business_table_count": len(final3["tables"]), "column_count": len(final3["columns"]),
        "constraint_count": len(final3["constraints"]), "index_count": len(final3["indexes"]),
        "final_counts": final3["counts"]}
    (RUN / "a01-migration.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    finally:
        clean_rehearsal(CREATED, WORK)
