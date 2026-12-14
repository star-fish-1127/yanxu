"""Start an isolated R3 browser environment with a clearly labelled CLI fixture."""
import json
import os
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
RUN_ID = uuid.uuid4().hex[:12]
DB_NAME = f"yanxu_e2e_{RUN_ID}"
VAR_DIR = APP_ROOT / "var" / "e2e-round3" / RUN_ID
VAR_DIR.mkdir(parents=True, exist_ok=False)
with psycopg.connect("postgresql://zhaoxiang@127.0.0.1:5432/postgres", autocommit=True) as conn:
    conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DB_NAME)))

mark_runtime(VAR_DIR)

os.environ.update({
    "YANXU_DATABASE_URL": f"postgresql+psycopg://zhaoxiang@127.0.0.1:5432/{DB_NAME}",
    "YANXU_VAR_DIR": str(VAR_DIR),
    "YANXU_ENV": "test",
    "YANXU_INVESTMENT_ROOT": str(APP_ROOT.parent),
    "YANXU_DOUBAO_EXECUTABLE": str(APP_ROOT / "backend/tests/fixtures/doubao_fixture.py"),
    "YANXU_FIXTURE_STATE": str(VAR_DIR / "controlled-cli-state.json"),
    "YANXU_AGENT_HOME": str(SHARED_AGENT_HOME),
    "YANXU_ALLOWED_ORIGINS": "http://127.0.0.1:8001",
})

from app.db import Base, engine
from app.import_legacy import ensure_catalog, import_all
from app.worker import run_once

Base.metadata.create_all(bind=engine)
with engine.begin() as conn:
    from app.db import SessionLocal
    with SessionLocal(bind=conn) as db:
        ensure_catalog(db)
import_all()

runtime = {"run_id": RUN_ID, "database": DB_NAME, "var_dir": str(VAR_DIR), "base_url": "http://127.0.0.1:8001",
           "agent_mode": "CONTROLLED_FIXTURE_NOT_REAL_DOUBAO", "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
(VAR_DIR / "runtime.json").write_text(json.dumps(runtime, ensure_ascii=False, indent=2), encoding="utf-8")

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
    uvicorn.run(app, host="127.0.0.1", port=8001, log_level="info")
finally:
    stop.set()
    worker_thread.join(timeout=3)
    from app.db import engine
    engine.dispose()
