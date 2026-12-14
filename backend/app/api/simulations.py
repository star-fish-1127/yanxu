import copy
import json
import math
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import ResearchVersion, Simulation
from ..schemas import SimulationCreate
from ..services.jsonutil import hash_json, json_ready
from ..services.research_service import research_summary
from ..services.skill_service import SkillError, SkillService
from .helpers import error

router = APIRouter(prefix="/simulations", tags=["simulations"])
ALLOWED_PRIMARY = {"target_yield", "target_pe", "target_fcf_yield", "target_sfcf_yield", "cash_ratio"}
SIMULATION_ENGINE_VERSION = "skill-v1.1+simulation-contract-v4"


def _set_driver(cfg: dict, key: str, value, scenario: str):
    drivers = (cfg.get("deep") or {}).get("drivers") or []
    driver = next((row for row in drivers if row.get("key") == key), None)
    if not driver:
        raise ValueError(f"未登记的盈利驱动：{key}")
    base = driver.get("base")
    if not isinstance(base, list) or len(base) < 2:
        raise ValueError(f"驱动 {key} 缺少基准序列")
    if isinstance(value, list):
        if len(value) != len(base):
            raise ValueError(f"驱动 {key} 序列长度不一致")
        driver["base"] = value
    else:
        base[1] = value
        if scenario != "base":
            if scenario not in driver:
                raise ValueError(f"驱动 {key} 缺少 {scenario} 情景")
            selected = driver.get(scenario)
            base[2] = selected[1] if isinstance(selected, list) and len(selected) >= 2 else value


def _numeric(value):
    if isinstance(value, list):
        return [_numeric(item) for item in value]
    if isinstance(value, bool):
        raise ValueError("试算参数不能是布尔值")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"试算参数不是数值：{value}") from None
    if not math.isfinite(number):
        raise ValueError("试算参数必须是有限数值")
    return number


def _apply(cfg: dict, payload: SimulationCreate, scenario: str):
    if scenario != "base":
        for driver in (cfg.get("deep") or {}).get("drivers") or []:
            selected = driver.get(scenario)
            base = driver.get("base")
            if isinstance(base, list) and len(base) >= 3:
                if isinstance(selected, list) and len(selected) >= 2:
                    base[1], base[2] = selected[0], selected[1]
                elif selected is not None and not isinstance(selected, dict):
                    base[1] = base[2] = selected
    for key, changes in payload.drivers.items():
        value = changes.get(scenario, changes.get("base")) if isinstance(changes, dict) else changes
        if value is not None:
            _set_driver(cfg, key, _numeric(value), scenario)
    primary = (cfg.get("deep") or {}).setdefault("valuation", {}).setdefault("primary", {})
    for key, value in payload.primary.items():
        if key not in ALLOWED_PRIMARY:
            raise ValueError(f"不支持的估值参数：{key}")
        if key == "cash_ratio":
            cfg.setdefault("valuation", {}).setdefault("growth", {})["cash_ratio"] = _numeric(value)
        else:
            primary[key] = _numeric(value)
    if payload.mid_cycle:
        cfg.setdefault("deep", {}).setdefault("mid_cycle", {}).update({key: _numeric(value) for key, value in payload.mid_cycle.items()})
    if payload.price is not None:
        cfg.setdefault("inputs", {}).setdefault("price", {})["value"] = _numeric(payload.price)
    if payload.fx_rate is not None:
        cfg.setdefault("inputs", {}).setdefault("fx", {})["value"] = _numeric(payload.fx_rate)
    if payload.target_return is not None:
        # The original holding worksheet and highest-price inversion read this value.
        # Updating only the response summary would leave the underlying XIRR at 10%.
        cfg.setdefault("deep", {}).setdefault("holding", {})["target_irr"] = _numeric(payload.target_return)


def _effective_inputs(version: ResearchVersion, payload: SimulationCreate) -> dict:
    original = version.summary or {}
    holding = original.get("holding") or {}
    return {
        "target_return": float(payload.target_return if payload.target_return is not None else original.get("target_return", holding.get("target_irr", 0.10))),
        "margin_required": float(payload.margin_required if payload.margin_required is not None else original.get("margin_required", 0.20)),
        "evaluation_date": (payload.evaluation_date or version.as_of).isoformat(),
        "fx_rate": float(payload.fx_rate) if payload.fx_rate is not None else ((version.inputs.get("inputs") or {}).get("fx") or {}).get("value"),
    }


def _run_config(skills: SkillService, cfg: dict, root: Path, name: str, *, target_return=0.10,
                margin_required=0.20, evaluation_date=None) -> dict:
    job_dir = root / name
    source = root / f"{name}-baseline.json"
    source.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    company = skills.prepare_input(source, job_dir)
    # prepare_input owns model normalization and output paths. Never overwrite it
    # with the unnormalized request configuration.
    built = skills.simulate(company, job_dir)
    return json_ready(research_summary(built["config"], built["values"], target_return, margin_required, evaluation_date))


@router.post("", status_code=201)
def simulate(payload: SimulationCreate, db: Session = Depends(get_db)):
    version = db.get(ResearchVersion, payload.version_id)
    if not version or version.status != "published":
        error(422, "invalid_simulation_base", "只能选择已发布正式版本试算")
    effective = _effective_inputs(version, payload)
    request_hash = hash_json({"engine_version": SIMULATION_ENGINE_VERSION, "version_content": version.content_hash,
                              "request": payload.model_dump(mode="json"), "effective": effective})
    old = db.scalar(select(Simulation).where(Simulation.version_id == version.id, Simulation.request_hash == request_hash))
    if old:
        return {"id": str(old.id), "version_id": str(version.id), "scenarios": old.results, "heatmap": old.heatmap,
                "effective_inputs": old.overrides.get("effective_inputs", effective), "engine_version": SIMULATION_ENGINE_VERSION,
                "deduplicated": True}
    root = get_settings().var_dir / "simulations" / str(uuid.uuid4())
    root.mkdir(parents=True, exist_ok=False)
    skills = SkillService()
    common = {"target_return": effective["target_return"], "margin_required": effective["margin_required"],
              "evaluation_date": effective["evaluation_date"]}
    try:
        scenarios = {}
        for scenario in ("bear", "base", "bull"):
            cfg = copy.deepcopy(version.inputs)
            _apply(cfg, payload, scenario)
            scenarios[scenario] = _run_config(skills, cfg, root, scenario, **common)
        heatmap = {"x": [], "y": [], "values": [], "center": {"row": 2, "column": 2},
                   "note": "逐格真实重建与 formulas 重算；中心使用当前基准输入，不改正式版"}
        if payload.include_heatmap:
            model = scenarios["base"].get("model")
            cfg0 = copy.deepcopy(version.inputs)
            _apply(cfg0, payload, "base")
            primary = cfg0.get("deep", {}).get("valuation", {}).get("primary", {})
            param = "target_pe" if model == "growth" else "target_yield"
            center_y = float(primary.get(param, 8 if model == "growth" else 0.055))
            if model == "growth":
                driver_key, center_x = "cash_ratio", float(cfg0.get("valuation", {}).get("growth", {}).get("cash_ratio", 1.0))
            elif model == "cyclical":
                driver_key, center_x = "mid_cycle", float(cfg0.get("deep", {}).get("mid_cycle", {}).get("oil_price", 65))
            else:
                payout = next(row for row in cfg0["deep"]["drivers"] if row["key"] == "payout")
                driver_key, center_x = "payout", float(payout["base"][1])
            factors = [0.8, 0.9, 1.0, 1.1, 1.2]
            heatmap["x"] = [center_x * factor for factor in factors]
            heatmap["y"] = [center_y * factor for factor in factors]
            heatmap["driver"] = driver_key
            heatmap["parameter"] = param
            for row, y_factor in enumerate(factors):
                values = []
                for col, x_factor in enumerate(factors):
                    cell_payload = payload.model_copy(deep=True, update={"include_heatmap": False, "scenario": "base"})
                    if model == "growth":
                        cell_payload.primary[param] = center_y * y_factor
                        cell_payload.primary["cash_ratio"] = center_x * x_factor
                    elif model == "cyclical":
                        cell_payload.primary[param] = center_y * y_factor
                        cell_payload.mid_cycle["oil_price"] = center_x * x_factor
                    else:
                        cell_payload.primary[param] = center_y * y_factor
                        cell_payload.drivers["payout"] = {"base": center_x * x_factor}
                    if row == 2 and col == 2:
                        # The center is exactly the already calculated base scenario.
                        result = scenarios["base"]
                    else:
                        cfg = copy.deepcopy(version.inputs)
                        _apply(cfg, cell_payload, "base")
                        result = _run_config(skills, cfg, root, f"heat-{row}-{col}", **common)
                    values.append(float(result["anchor"]) if result.get("anchor") is not None else None)
                heatmap["values"].append(values)
            center = heatmap["values"][2][2]
            base_anchor = scenarios["base"].get("anchor")
            if center is None or base_anchor is None or not math.isclose(center, float(base_anchor), rel_tol=1e-12, abs_tol=1e-12):
                raise ValueError(f"热力图中心与当前基准主锚不一致：{center} != {base_anchor}")
        overrides = {**payload.model_dump(mode="json"), "effective_inputs": effective, "engine_version": SIMULATION_ENGINE_VERSION}
        simulation = Simulation(version_id=version.id, scenario=payload.scenario, overrides=overrides,
                                results=scenarios, heatmap=heatmap, request_hash=request_hash)
        db.add(simulation)
        db.commit()
        return {"id": str(simulation.id), "version_id": str(version.id), "scenarios": scenarios, "heatmap": heatmap,
                "effective_inputs": effective, "engine_version": SIMULATION_ENGINE_VERSION, "deduplicated": False}
    except (ValueError, SkillError) as exc:
        db.rollback()
        error(422, "simulation_failed", str(exc))


@router.get("/{simulation_id}")
def get_simulation(simulation_id: uuid.UUID, db: Session = Depends(get_db)):
    row = db.get(Simulation, simulation_id)
    if not row:
        error(404, "simulation_not_found", "试算不存在")
    return {"id": str(row.id), "version_id": str(row.version_id), "scenario": row.scenario, "overrides": row.overrides,
            "effective_inputs": row.overrides.get("effective_inputs"), "scenarios": row.results, "heatmap": row.heatmap,
            "created_at": row.created_at.isoformat()}
