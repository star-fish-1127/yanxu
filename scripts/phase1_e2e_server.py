#!/usr/bin/env python3
"""Isolated P1 browser server: real formal copy, real Skill, no AI or fixture."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import psycopg
from psycopg import sql

APP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_ROOT / "backend"))
sys.path.insert(0, str(APP_ROOT / "scripts"))
from agent_home import ensure_shared_agent_home
from test_resources import mark_runtime

SHARED_AGENT_HOME = ensure_shared_agent_home()
parser = argparse.ArgumentParser()
parser.add_argument("--reuse", type=Path, help="Existing isolated run directory for a real restart")
parser.add_argument("--port", type=int, default=8001, help="Isolated HTTP port")
parser.add_argument("--keep-runtime", action="store_true", help="Preserve for explicit restart tests")
args = parser.parse_args()
if args.reuse:
    VAR_DIR = args.reuse.resolve()
    previous = json.loads((VAR_DIR / "runtime.json").read_text(encoding="utf-8"))
    RUN_ID, DB_NAME = previous["run_id"], previous["database"]
else:
    RUN_ID = f"p1-{uuid.uuid4().hex[:12]}"
    DB_NAME = f"yanxu_e2e_{RUN_ID.replace('-', '_')}"
    VAR_DIR = APP_ROOT / "var/e2e-phase1" / RUN_ID
    VAR_DIR.mkdir(parents=True, exist_ok=False)
    PG = Path("/opt/homebrew/Cellar/postgresql@14/14.13_2/bin")
    dump = VAR_DIR / "formal-0003.dump"
    with psycopg.connect("postgresql://zhaoxiang@127.0.0.1:5432/postgres", autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DB_NAME)))
    if args.keep_runtime:
        (VAR_DIR / ".keep-runtime").touch()
    else:
        mark_runtime(VAR_DIR)
    subprocess.run([PG / "pg_dump", "--format=custom", "--no-owner", "--dbname=yanxu", f"--file={dump}"], check=True)
    subprocess.run([PG / "pg_restore", "--no-owner", "--exit-on-error", f"--dbname={DB_NAME}", dump], check=True)
os.environ.update({
    "YANXU_DATABASE_URL": f"postgresql+psycopg://zhaoxiang@127.0.0.1:5432/{DB_NAME}",
    "YANXU_VAR_DIR": str(VAR_DIR), "YANXU_ENV": "test",
    "YANXU_INVESTMENT_ROOT": str(APP_ROOT.parent),
    "YANXU_AGENT_HOME": str(SHARED_AGENT_HOME),
    "YANXU_ALLOWED_ORIGINS": f"http://127.0.0.1:{args.port}",
})
subprocess.run([APP_ROOT / ".venv/bin/python", "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"],
               cwd=APP_ROOT / "backend", env=dict(os.environ), check=True)
if not args.reuse:
    shutil.copytree(APP_ROOT / "var/versions", VAR_DIR / "versions", dirs_exist_ok=True)
runtime = {"run_id": RUN_ID, "database": DB_NAME, "var_dir": str(VAR_DIR),
           "base_url": f"http://127.0.0.1:{args.port}", "agent_mode": "REAL_SKILL_NO_AI_NO_FIXTURE",
           "formal_write": False, "reused": bool(args.reuse), "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
(VAR_DIR / "runtime.json").write_text(json.dumps(runtime, ensure_ascii=False, indent=2), encoding="utf-8")
with (VAR_DIR / "runtime-history.jsonl").open("a", encoding="utf-8") as stream:
    stream.write(json.dumps(runtime, ensure_ascii=False) + "\n")

from app.worker import run_once
stop = threading.Event()
def workers():
    while not stop.is_set():
        try:
            if not run_once():
                stop.wait(0.5)
        except Exception as exc:
            (VAR_DIR / "worker-loop-error.log").write_text(str(exc), encoding="utf-8")
            stop.wait(0.5)
worker_thread = threading.Thread(target=workers, daemon=True)
worker_thread.start()

import uvicorn
from app.main import app
try:
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")
finally:
    stop.set()
    worker_thread.join(timeout=3)
    from app.db import engine
    engine.dispose()
