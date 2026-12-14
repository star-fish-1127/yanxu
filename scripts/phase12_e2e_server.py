#!/usr/bin/env python3
"""Isolated phase-12 browser server with a newly generated real research version."""
import argparse
import copy
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from decimal import Decimal
from pathlib import Path

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))
from agent_home import ensure_shared_agent_home
from test_resources import mark_runtime

SHARED_AGENT_HOME = ensure_shared_agent_home()
parser = argparse.ArgumentParser()
parser.add_argument("--reuse", type=Path)
parser.add_argument("--run-id", type=str)
parser.add_argument("--port", type=int, default=8011)
parser.add_argument("--keep-runtime", action="store_true", help="Preserve for explicit restart tests")
args = parser.parse_args()
if args.reuse:
    VAR_DIR = args.reuse.resolve()
    previous = json.loads((VAR_DIR / "runtime.json").read_text(encoding="utf-8"))
    RUN_ID, DB_NAME = previous["run_id"], previous["database"]
else:
    RUN_ID = args.run_id or f"p12-{uuid.uuid4().hex[:12]}"
    import re
    if not re.fullmatch(r"p12-[0-9a-f]{12}", RUN_ID):
        raise ValueError("Invalid isolated run id")
    DB_NAME = f"yanxu_e2e_{RUN_ID.replace('-', '_')}"
    VAR_DIR = ROOT / "var/e2e-phase12" / RUN_ID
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
os.environ.update({"YANXU_DATABASE_URL": f"postgresql+psycopg://zhaoxiang@127.0.0.1:5432/{DB_NAME}",
    "YANXU_VAR_DIR": str(VAR_DIR), "YANXU_ENV": "test", "YANXU_INVESTMENT_ROOT": str(ROOT.parent),
    "YANXU_AGENT_HOME": str(SHARED_AGENT_HOME), "YANXU_ALLOWED_ORIGINS": f"http://127.0.0.1:{args.port}"})
subprocess.run([ROOT / ".venv/bin/python", "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"],
    cwd=ROOT / "backend", env=dict(os.environ), check=True)
if not args.reuse:
    import shutil
    shutil.copytree(ROOT / "var/versions", VAR_DIR / "versions", dirs_exist_ok=True)
runtime = {"run_id": RUN_ID, "database": DB_NAME, "var_dir": str(VAR_DIR),
    "base_url": f"http://127.0.0.1:{args.port}", "agent_mode": "REAL_SKILL_FROZEN_INPUT_NO_EXTERNAL_AI",
    "formal_write": False, "reused": bool(args.reuse), "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
(VAR_DIR / "runtime.json").write_text(json.dumps(runtime, ensure_ascii=False, indent=2), encoding="utf-8")
with (VAR_DIR / "runtime-history.jsonl").open("a", encoding="utf-8") as stream:
    stream.write(json.dumps(runtime, ensure_ascii=False) + "\n")

from fastapi.testclient import TestClient
from sqlalchemy import select
from app.db import SessionLocal
from app.main import app
from app.models import Forecast, Job, ResearchVersion
from app.services.agent_service import DoubaoAgent
from app.worker import claim_next, process_job, run_once


def seed_phase12():
    frozen_path = ROOT / "var/versions/157b23f4-4a55-46bf-ab24-dfc426372003/保利物业输入.json"
    frozen = json.loads(frozen_path.read_text(encoding="utf-8"))
    def frozen_agent(self, job_dir, request, run_id, cancelled_file):
        draft = {"ticker": "06049.HK", "as_of": "2026-12-13", "model": "income",
            "analysis": "浏览器隔离冻结输入；不冒充外部 CLI", "sources": [], "facts": [], "assumptions": [], "gaps": []}
        if request["kind"] == "initial":
            draft["input_config"] = copy.deepcopy(frozen)
        return {"draft": draft}
    DoubaoAgent.run_research = frozen_agent
    with TestClient(app, base_url="http://127.0.0.1:8011") as client:
        assert client.post("/api/v1/auth/session").status_code == 200
        def post(url, payload, key=None):
            headers = {"X-CSRF-Token": client.cookies.get("yanxu_csrf")}
            if key:
                headers["Idempotency-Key"] = key
            response = client.post(url, json=payload, headers=headers)
            assert response.status_code < 300, (url, response.status_code, response.text)
            return response.json()
        security = client.get("/api/v1/securities", params={"q": "06049"}).json()["candidates"][0]
        hist = frozen["deep"]["hist"]
        hist_period = str(hist.get("year") or "2025A")
        hist_revenue = Decimal(str(hist["revenue"]))
        source = post("/api/v1/finance/sources", {"security_id": security["id"], "url": "https://example.com/annual-report-2025.pdf",
            "title": "隔离 2025 年报事实", "locator": "第 18 页合并利润表", "raw_excerpt": "用于隔离字段与界面联动的历史收入事实", "published_at": "2026-03-31"})
        fact = post("/api/v1/finance/facts", {"security_id": security["id"], "metric_code": "revenue", "definition_version": 1,
            "period_start": "2025-01-01", "period_end": "2025-12-31", "period_label": hist_period, "basis": "disclosed",
            "value": str(hist_revenue), "unit": "亿元", "currency": "CNY", "original_currency": "CNY", "source_id": source["id"],
            "disclosed_at": "2026-03-31T10:00:00+08:00", "known_at": "2026-03-31T10:05:00+08:00"})
        created = post("/api/v1/jobs", {"security_id": security["id"], "kind": "initial", "as_of": "2026-12-13",
            "engine": "doubao", "model": "income", "focus": "第二期浏览器新研究版本", "target_return": "0.10", "margin_required": "0.20",
            "fact_bindings": [{"fact_id": fact["id"], "field_path": "deep.hist.revenue"}]}, "phase12-browser-initial")
        process_job(*claim_next())
        with SessionLocal() as db:
            job = db.get(Job, created["job_id"])
            assert job.state == "pending_review", job.error_message
            version = db.get(ResearchVersion, job.version_id)
            version_id = version.id
        post(f"/api/v1/versions/{version_id}/review", {"action": "approve", "expected_revision": 1, "reason": "浏览器联合验收人工发布"})
        post(f"/api/v1/securities/{security['id']}/snapshot-mode", {"read_enabled": True, "write_enabled": True})
        with SessionLocal() as db:
            forecast = db.scalar(select(Forecast).where(Forecast.version_id == version_id, Forecast.metric == "rev", Forecast.scenario == "base").order_by(Forecast.period))
            forecast_id, forecast_period = forecast.id, forecast.period
            actual_value = forecast.value * Decimal("1.05") * Decimal("100000000")
        actual_year = int(forecast_period[:4])
        # Annual actuals cannot be disclosed before their period ends. Keep the synthetic
        # fact temporally legal; a post-cutoff actual is exactly what retrospective review needs.
        actual_disclosure_day = f"{actual_year + 1}-03-31"
        actual_source = post("/api/v1/finance/sources", {"security_id": security["id"], "url": "https://example.com/browser-synthetic-actual",
            "title": "浏览器隔离合成实际值（非真实披露）", "locator": "自动化合成事实", "raw_excerpt": "仅为前后端复盘联动；预测值增加 5%", "published_at": actual_disclosure_day})
        actual_fact = post("/api/v1/finance/facts", {"security_id": security["id"], "metric_code": "revenue", "definition_version": 1,
            "period_start": f"{forecast_period[:4]}-01-01", "period_end": f"{forecast_period[:4]}-12-31",
            "period_label": forecast_period.replace("E", "A"), "basis": "disclosed", "value": str(actual_value), "unit": "元",
            "currency": "CNY", "original_currency": "CNY", "source_id": actual_source["id"],
            "disclosed_at": f"{actual_disclosure_day}T10:00:00+08:00", "known_at": f"{actual_disclosure_day}T10:05:00+08:00"})
        seed = {"run_id": RUN_ID, "version_id": str(version_id), "security_id": security["id"], "hist_fact_id": fact["id"],
            "forecast_id": str(forecast_id), "actual_fact_id": actual_fact["id"], "forecast_period": forecast_period,
            "base_price": 26.40, "snapshot_price": 24.00}
        (VAR_DIR / "phase12-seed.json").write_text(json.dumps(seed, ensure_ascii=False, indent=2), encoding="utf-8")
        print("PHASE12_SEED=" + json.dumps(seed, ensure_ascii=False), flush=True)


if not args.reuse:
    seed_phase12()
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
try:
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")
finally:
    stop.set()
    worker_thread.join(timeout=3)
    from app.db import engine
    engine.dispose()
