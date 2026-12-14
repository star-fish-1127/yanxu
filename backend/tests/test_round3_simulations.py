"""Uncached, non-default three-model simulation and heatmap regression."""
import copy
import json
import uuid
from datetime import date

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import ResearchVersion, Security, Simulation
from app.services.jsonutil import sha256_file
from tests.test_core import post


@pytest.mark.parametrize("filename,expected_model,payload,center_x,center_y", [
    ("保利物业/保利物业输入.json", "income", {"drivers": {"payout": {"base": 0.40}}, "primary": {"target_yield": 0.05}, "mid_cycle": {}, "target_return": 0.15, "margin_required": 0.30, "fx_rate": 0.90}, 0.40, 0.05),
    ("网易/网易输入.json", "growth", {"drivers": {}, "primary": {"cash_ratio": 0.80, "target_pe": 9}, "mid_cycle": {}, "target_return": 0.12, "margin_required": 0.25, "fx_rate": 0.90}, 0.80, 9),
    ("中海油/中海油输入.json", "cyclical", {"drivers": {}, "primary": {"target_yield": 0.06}, "mid_cycle": {"oil_price": 70}, "target_return": 0.11, "margin_required": 0.22, "fx_rate": 0.90}, 70, 0.06),
])
def test_r3_c02_uncached_current_input_heatmap_center_and_corners(client, tmp_path, filename, expected_model, payload, center_x, center_y):
    from app.config import get_settings
    source = get_settings().investment_root / filename
    original_hash = sha256_file(source)
    cfg = json.loads(source.read_text(encoding="utf-8"))
    if expected_model == "income":
        cfg["deep"].pop("model_type", None)  # legacy cold-start path
    with SessionLocal() as db:
        security = db.scalar(select(Security).where(Security.code == cfg["meta"]["ticker"].split(".")[0].zfill(5)))
        version = ResearchVersion(security_id=security.id, number=95, kind="initial", as_of=date(2026, 12, 13), status="published", inputs=cfg, model_version="r3-legacy-cold", skill_hash="a" * 64, content_hash=uuid.uuid4().hex, summary={"model": expected_model, "target_return": 0.10, "margin_required": 0.20})
        db.add(version)
        db.commit()
        version_id = version.id
    request = {"version_id": str(version_id), "scenario": "base", **payload, "evaluation_date": "2026-12-13", "include_heatmap": True}
    response = post(client, "/api/v1/simulations", request)
    assert response.status_code == 201, response.text
    result = response.json()
    assert result["deduplicated"] is False
    base = result["scenarios"]["base"]
    assert base["model"] == expected_model
    assert base["target_return"] == payload["target_return"]
    assert base["margin_required"] == payload["margin_required"]
    assert base["caliber"]["fx"] == payload["fx_rate"]
    assert base["discount_cap"] == pytest.approx(base["anchor"] * (1 - payload["margin_required"]))
    heatmap = result["heatmap"]
    assert heatmap["x"][2] == pytest.approx(center_x)
    assert heatmap["y"][2] == pytest.approx(center_y)
    assert heatmap["values"][2][2] == pytest.approx(base["anchor"], rel=1e-12, abs=1e-12)
    assert len(heatmap["values"]) == 5 and all(len(row) == 5 for row in heatmap["values"])
    # R3-C03: independently rebuild all four corners from the original version,
    # not from the API's cached heatmap values. The API itself has already run
    # all 25 cells; these four additional runs verify both axes end-to-end.
    from app.api.simulations import _apply, _run_config
    from app.schemas import SimulationCreate
    from app.services.skill_service import SkillService
    for row, col in ((0, 0), (0, 4), (4, 0), (4, 4)):
        corner_payload = copy.deepcopy(payload)
        corner_payload["include_heatmap"] = False
        if expected_model == "growth":
            corner_payload["primary"]["target_pe"] = heatmap["y"][row]
            corner_payload["primary"]["cash_ratio"] = heatmap["x"][col]
        elif expected_model == "cyclical":
            corner_payload["primary"]["target_yield"] = heatmap["y"][row]
            corner_payload["mid_cycle"]["oil_price"] = heatmap["x"][col]
        else:
            corner_payload["primary"]["target_yield"] = heatmap["y"][row]
            corner_payload["drivers"]["payout"] = {"base": heatmap["x"][col]}
        corner_request = {"version_id": str(version_id), "scenario": "base", **corner_payload, "evaluation_date": "2026-12-13"}
        parsed = SimulationCreate(**corner_request)
        corner_cfg = copy.deepcopy(cfg)
        _apply(corner_cfg, parsed, "base")
        corner_root = tmp_path / expected_model / f"{row}-{col}"
        corner_root.mkdir(parents=True)
        independent = _run_config(SkillService(), corner_cfg, corner_root, "corner", target_return=payload["target_return"], margin_required=payload["margin_required"], evaluation_date="2026-12-13")
        assert independent["anchor"] is not None
        assert heatmap["values"][row][col] == pytest.approx(independent["anchor"], rel=1e-12, abs=1e-12)
    repeated = post(client, "/api/v1/simulations", request)
    assert repeated.status_code == 201 and repeated.json()["deduplicated"] is True and repeated.json()["id"] == result["id"]
    with SessionLocal() as db:
        assert len(db.scalars(select(Simulation).where(Simulation.version_id == version_id)).all()) == 1
    assert sha256_file(source) == original_hash
