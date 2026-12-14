import atexit
import sys
import os
import uuid
from pathlib import Path

import psycopg
from psycopg import sql

APP_ROOT = Path(__file__).resolve().parents[2]
TEST_RUN_ID = uuid.uuid4().hex[:12]
TEST_DB_NAME = f"yanxu_test_{TEST_RUN_ID}"
TEST_VAR_DIR = APP_ROOT / "var" / "test-runs" / TEST_RUN_ID
ADMIN_URL = "postgresql://zhaoxiang@127.0.0.1:5432/postgres"


sys.path.insert(0, str(APP_ROOT / "scripts"))
from test_resources import mark_runtime
sys.path.pop(0)

with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
    conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(TEST_DB_NAME)))
mark_runtime(TEST_VAR_DIR)

os.environ["YANXU_DATABASE_URL"] = f"postgresql+psycopg://zhaoxiang@127.0.0.1:5432/{TEST_DB_NAME}"
os.environ["YANXU_VAR_DIR"] = str(TEST_VAR_DIR)
os.environ["YANXU_ENV"] = "test"
os.environ["YANXU_AGENT_HOME"] = str(APP_ROOT / "var/agent-home")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from alembic import command
from alembic.config import Config
from app.db import SessionLocal, engine
atexit.register(engine.dispose)
from app.import_legacy import ensure_catalog
from app.main import app


@pytest.fixture(scope="session", autouse=True)
def schema():
    config = Config(str(APP_ROOT / "backend/alembic.ini"))
    config.set_main_option("script_location", str(APP_ROOT / "backend/alembic"))
    try:
        command.upgrade(config, "head")
        yield
    finally:
        engine.dispose()


@pytest.fixture(autouse=True)
def pinned_evaluation_day(monkeypatch):
    """The suite is written against a fixed research day (2026-12-13).

    Snapshot validity is relative to 'today', so without pinning the same
    assertions would flip after Hong Kong midnight. Tests that exercise
    cross-day behaviour override this explicitly (monkeypatch or `on=`).
    """
    from datetime import date

    from app.services import snapshot_service, time_rules

    day = date(2026, 12, 13)
    monkeypatch.setattr(snapshot_service, "hong_kong_today", lambda: day)
    monkeypatch.setattr(time_rules, "hong_kong_today", lambda: day)


@pytest.fixture(autouse=True)
def clean_db():
    with SessionLocal() as db:
        db.execute(text("TRUNCATE TABLE legacy_repair_run, holding_cashflow, research_fact, actual_record, simulation, review, artifact, validation, signal, valuation_snapshot, holding, valuation, forecast, job_event, job, research_version, fact, quote, source, agent_profile, security_alias, security RESTART IDENTITY CASCADE"))
        ensure_catalog(db)
    yield


@pytest.fixture
def client():
    with TestClient(app, base_url="http://127.0.0.1:8000") as test_client:
        response = test_client.post("/api/v1/auth/session")
        assert response.status_code == 200
        yield test_client


def post(client: TestClient, url: str, json: dict, **kwargs):
    headers = kwargs.pop("headers", {})
    headers["X-CSRF-Token"] = client.cookies.get("yanxu_csrf")
    return client.post(url, json=json, headers=headers, **kwargs)


UNIT_FILES = {"test_acceptance_runner.py", "test_comparison_basis.py", "test_round2_controls.py", "test_round3_units.py", "test_simulation_drivers.py", "test_engineering_governance.py"}
MODEL_FILES = {"test_phase1_snapshots.py", "test_phase12_remediation.py", "test_recheck_1214.py",
               "test_round2_integration.py", "test_round3_simulations.py", "test_round3_workflows.py",
               "test_skill_integration.py", "test_simulation_parity.py"}
SLOW_FILES = {"test_phase1_snapshots.py", "test_round2_integration.py", "test_round3_simulations.py",
              "test_simulation_parity.py"}
EXTERNAL_FILES = {"test_external_cli.py"}


def pytest_collection_modifyitems(items):
    """Keep selectable markers accurate even when a test module adds a new case."""
    for item in items:
        filename = Path(str(item.fspath)).name
        if filename in UNIT_FILES:
            item.add_marker(pytest.mark.unit)
        else:
            item.add_marker(pytest.mark.integration)
            item.add_marker(pytest.mark.database)
        if filename in MODEL_FILES or item.get_closest_marker("model"):
            item.add_marker(pytest.mark.model)
        if filename in SLOW_FILES or item.get_closest_marker("slow"):
            item.add_marker(pytest.mark.slow)
        if filename in EXTERNAL_FILES:
            item.add_marker(pytest.mark.external)
