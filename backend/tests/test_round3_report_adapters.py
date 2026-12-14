"""Fast regression checks for task-local, non-default model adapters."""
import json
from pathlib import Path

from app.config import get_settings
from app.services.report_strategy import (
    materialize_deep_verifier,
    materialize_model_scripts,
    materialize_special,
)


def test_growth_holding_sensitivity_uses_current_cash_ratio(tmp_path):
    source = get_settings().investment_root / "网易/网易输入.json"
    materialize_model_scripts(tmp_path, source)
    holding = (tmp_path / "input/build_holding.py").read_text(encoding="utf-8")
    assert "C{nc_exit_row}*'估值三档'!$J$13*0.8" in holding
    assert "C{nc_exit_row}*0.8" not in holding
    assert "当前净现金计入比例基础上再按80%折算" in holding


def test_growth_deep_perturbation_strictly_decreases_stressed_input(tmp_path):
    original = get_settings().investment_root / "网易/网易输入.json"
    company = tmp_path / "网易输入.json"
    company.write_text(original.read_text(encoding="utf-8"), encoding="utf-8")
    verifier = materialize_deep_verifier(company).read_text(encoding="utf-8")
    assert 'drv["base"][1] = min(-0.05, float(drv["base"][1]) - 0.05)' in verifier
    assert not (original.parent / "verify_deep_acceptance.py").exists()


def test_cyclical_normalized_dps_precision_matches_spec(tmp_path):
    company = tmp_path / "中海油输入.json"
    company.write_text(json.dumps({"meta": {"output_path": str(tmp_path / "book.xlsx")}}), encoding="utf-8")
    script = materialize_special("00883.HK", tmp_path / "special_report.py", company).read_text(encoding="utf-8")
    assert '正常化每股股息（DPS）**{hkd(rv.get("ndps"), 2)}**' in script
    assert '正常化每股股息（DPS）**{hkd(rv.get("ndps"), 3)}**' not in script
