#!/usr/bin/env python3
"""Create an explicitly synthetic legacy-contract row in the isolated DB only."""
import argparse
import json
import os
import sys
import uuid
from datetime import date
from pathlib import Path

from sqlalchemy import func, select

APP_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_ROOT / "backend"))
parser = argparse.ArgumentParser()
parser.add_argument("runtime", type=Path)
parser.add_argument("--output", type=Path)
args = parser.parse_args()
runtime = json.loads(args.runtime.read_text(encoding="utf-8"))
os.environ.update({"YANXU_DATABASE_URL": f"postgresql+psycopg://zhaoxiang@127.0.0.1:5432/{runtime['database']}",
    "YANXU_VAR_DIR": runtime["var_dir"], "YANXU_ENV": "test", "YANXU_INVESTMENT_ROOT": str(APP_ROOT.parent)})
from app.db import SessionLocal
from app.models import ResearchVersion, Security

marker = "CONTROLLED_LEGACY_CONTRACT_FIXTURE_NOT_RESEARCH"
with SessionLocal() as db:
    row = db.scalar(select(ResearchVersion).where(ResearchVersion.comparison_basis == marker))
    if not row:
        base = db.get(ResearchVersion, "157b23f4-4a55-46bf-ab24-dfc426372003")
        number = db.scalar(select(func.max(ResearchVersion.number)).where(ResearchVersion.security_id == base.security_id)) + 1
        row = ResearchVersion(security_id=base.security_id, number=number, kind="initial", as_of=date(2020, 1, 2),
            status="published", inputs={"meta": {"asof": "2020-01-02", "report_period": "legacy", "ticker": "06049.HK"}, "deep": {}},
            model_version=marker, skill_hash="0" * 64, content_hash=uuid.uuid4().hex + uuid.uuid4().hex,
            comparison_basis=marker,
            summary={"as_of": "2020-01-02", "model": "income", "price": 80, "anchor": 100,
                "safety_margin": 0.20, "irr": None, "risk_blocked": True, "qualified": False,
                "blocking_reasons": ["历史版本未记录目标年化和要求安全边际"],
                "lights": [{"name": "旧版阻断信号", "state": "红", "observed": "历史记录"}]})
        db.add(row)
        db.commit()
    db.get(Security, row.security_id).snapshot_read_enabled = True
    db.commit()
    result = {"id": str(row.id), "security_id": str(row.security_id), "marker": marker, "database": runtime["database"]}
output = args.output or APP_ROOT / "evidence/phase1-20261213-r1/e2e/legacy-fixture.json"
output.parent.mkdir(parents=True, exist_ok=True)
output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(result, ensure_ascii=False))
