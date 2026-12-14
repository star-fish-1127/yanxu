#!/usr/bin/env python3
"""Deterministic CLI fixture for isolated tests only; never a real Doubao response."""
import copy
import json
import os
import sys
from decimal import Decimal
from pathlib import Path

if "--version" in sys.argv:
    print("controlled-doubao-fixture-3.0")
    raise SystemExit(0)
if "--help" in sys.argv:
    print("Controlled test fixture; not a real CLI")
    raise SystemExit(0)

request = json.loads(Path("input/request.json").read_text(encoding="utf-8"))
source = {"id": "S1", "title": "CONTROLLED FIXTURE - not a real CLI response", "reference": "https://example.com/round3/e2e", "locator": "固定测试披露行", "published_at": "2026-12-13"}
draft = {"ticker": request["ticker"], "as_of": request["as_of"], "model": "income", "analysis": "CONTROLLED FIXTURE", "sources": [source], "facts": [], "assumptions": [], "gaps": []}
kind = request["kind"]
if kind == "review":
    draft["analysis"] = "固定独立复核：原模型计算不变，仅追加复核记录"
elif kind == "financial_update":
    baseline = request["baseline"]
    for key, value in baseline["deep"]["hist"].items():
        if key in {"year", "note"} or not isinstance(value, (int, float)):
            continue
        draft["facts"].append({"metric": f"deep.hist.{key}", "period": "2026A", "value": str(Decimal(str(value * 1.01)) * 10000), "unit": "万元", "currency": "CNY", "basis": "固定跨期披露", "source_id": "S1"})
    draft["facts"] += [
        {"metric": "net_profit", "period": "TTM 2026A", "value": "160000", "unit": "万元", "currency": "CNY", "basis": "固定跨期披露", "source_id": "S1"},
        {"metric": "revenue", "period": "2026A", "value": "1730000", "unit": "万元", "currency": "CNY", "basis": "固定跨期披露", "source_id": "S1"},
    ]
    draft["assumptions"] = [{"metric": "payout", "period": "2027E", "scenario": "base", "value": "48", "unit": "%", "reason": "固定跨期假设", "source_id": "S1"}]
    draft["analysis"] = "固定跨期财报更新"
elif kind == "initial":
    state_path = Path(os.environ["YANXU_FIXTURE_STATE"])
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    count = state.get(request["ticker"], 0) + 1
    state[request["ticker"]] = count
    state_path.write_text(json.dumps(state))
    if count == 1:
        draft.update({"model": "unsupported", "analysis": "固定首次待补资料", "gaps": ["固定夹具：首次资料不完整"]})
    else:
        root = Path(os.environ["YANXU_INVESTMENT_ROOT"])
        cfg = copy.deepcopy(json.loads((root / "保利物业/保利物业输入.json").read_text(encoding="utf-8")))
        cfg["meta"].update({"name": request["security_name"], "ticker": request["ticker"], "asof": request["as_of"]})
        cfg["deep"]["model_type"] = "dividend"
        draft["input_config"] = cfg
        draft["analysis"] = "固定首次研究输入，仅验证程序链路"
else:
    raise SystemExit(2)
print(json.dumps(draft, ensure_ascii=False))
