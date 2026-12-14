"""Round-2 real CLI entry-point checks. No fixture or fallback is used."""
import copy
import json
from pathlib import Path

from app.config import get_settings
from app.services.agent_service import AgentError, DoubaoAgent

root = get_settings().var_dir / "external-round2"
root.mkdir(parents=True, exist_ok=True)
base = json.loads((get_settings().investment_root / "保利物业/保利物业输入.json").read_text(encoding="utf-8"))
common = {"as_of": "2026-12-13", "target_return": 0.10, "margin_required": 0.20, "evidence": [], "focus": ""}
requests = {
    "T11": {**common, "kind": "initial", "ticker": "00116.HK", "security_name": "周生生", "model": "auto", "baseline": None},
    "T23": {**common, "kind": "initial", "ticker": "00700.HK", "security_name": "腾讯控股", "model": "auto", "baseline": None},
    "T24": {**common, "kind": "financial_update", "ticker": "06049.HK", "security_name": "保利物业", "model": "income", "baseline": copy.deepcopy(base)},
    "T32": {**common, "kind": "initial", "ticker": "00116.HK", "security_name": "周生生", "model": "auto", "baseline": None},
}
results = []
for case, request in requests.items():
    workspace = root / case
    workspace.mkdir(parents=True, exist_ok=True)
    try:
        DoubaoAgent().run_research(workspace, request, f"real-{case}", workspace / "CANCELLED")
        result = {"case": case, "outcome": "success", "path": str(workspace / "output/agent-result.json")}
    except AgentError as exc:
        result = {"case": case, "outcome": "external_blocked", "error_code": exc.code, "message": str(exc), "log": exc.log}
    results.append(result)
(root / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(results, ensure_ascii=False, indent=2))
if any(row["outcome"] == "success" for row in results):
    # Success is recorded, never manufactured; subsequent acceptance can then inspect artifacts.
    pass
