import json
import os
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:30170/api/v1"
client = httpx.Client(base_url=BASE, timeout=180)
client.post("/auth/session").raise_for_status()
headers = {"X-CSRF-Token": client.cookies.get("yanxu_csrf"), "Idempotency-Key": "specialist-simulation"}


def version_detail(version_id):
    response = client.get(f"/versions/{version_id}")
    response.raise_for_status()
    return response.json()


def num(value):
    return float(value) if value is not None else None


def simulate(version_id, **changes):
    payload = {"version_id": version_id, "scenario": "base", "drivers": {}, "primary": {}, "mid_cycle": {}, "include_heatmap": False, **changes}
    response = client.post("/simulations", json=payload, headers=headers)
    response.raise_for_status()
    return response.json()


netease_id = "9ba23355-181d-4830-b62e-fabfd6de25a5"
netease = version_detail(netease_id)
target_pe = netease["inputs"]["deep"]["valuation"]["primary"]["target_pe"]
netease_100 = simulate(netease_id, primary={"cash_ratio": 1, "target_pe": target_pe})
netease_80 = simulate(netease_id, primary={"cash_ratio": 0.8, "target_pe": target_pe})

cnooc_id = "f50e9e0e-579e-446f-b87a-b34641f62f2a"
cnooc = version_detail(cnooc_id)
target_yield = cnooc["inputs"]["deep"]["valuation"]["primary"]["target_yield"]
oil20 = simulate(cnooc_id, drivers={"oil_price": {"base": [70, 20, 70]}}, primary={"target_yield": target_yield}, mid_cycle={"oil_price": 65})
oil15 = simulate(cnooc_id, drivers={"oil_price": {"base": [70, 15, 70]}}, primary={"target_yield": target_yield}, mid_cycle={"oil_price": 65})
nonpositive = simulate(cnooc_id, primary={"target_yield": target_yield}, mid_cycle={"oil_price": -10})

poly_id = "8dd72e55-a49e-4109-becf-a82b1f7b9bce"
poly = version_detail(poly_id)
poly_yield = poly["inputs"]["deep"]["valuation"]["primary"]["target_yield"]
payout50 = simulate(poly_id, drivers={"payout": {"base": 0.5}}, primary={"target_yield": poly_yield})
payout40 = simulate(poly_id, drivers={"payout": {"base": 0.4}}, primary={"target_yield": poly_yield})

result = {
    "netease": {
        "simulation_100": netease_100["id"], "anchor_100": netease_100["scenarios"]["base"]["anchor"],
        "simulation_80": netease_80["id"], "anchor_80": netease_80["scenarios"]["base"]["anchor"],
        "expected_100": 176.40, "expected_80": 163.65,
        "passed": abs(num(netease_100["scenarios"]["base"]["anchor"]) - 176.40) <= 0.01 and abs(num(netease_80["scenarios"]["base"]["anchor"]) - 163.65) <= 0.01,
    },
    "cnooc": {
        "oil20": {"id": oil20["id"], **{key: oil20["scenarios"]["base"].get(key) for key in ("anchor", "exit_value", "max_price")}},
        "oil15": {"id": oil15["id"], **{key: oil15["scenarios"]["base"].get(key) for key in ("anchor", "exit_value", "max_price")}},
        "passed": oil20["scenarios"]["base"]["exit_value"] == oil15["scenarios"]["base"]["exit_value"] and num(oil15["scenarios"]["base"]["max_price"]) <= num(oil20["scenarios"]["base"]["max_price"]),
    },
    "nonpositive_profit": {
        "id": nonpositive["id"], "anchor": nonpositive["scenarios"]["base"]["anchor"], "qualified": nonpositive["scenarios"]["base"]["qualified"],
        "passed": nonpositive["scenarios"]["base"]["anchor"] is None and nonpositive["scenarios"]["base"]["qualified"] is False,
    },
    "poly_payout": {
        "anchor_50": payout50["scenarios"]["base"]["anchor"], "anchor_40": payout40["scenarios"]["base"]["anchor"],
        "passed": num(payout40["scenarios"]["base"]["anchor"]) < num(payout50["scenarios"]["base"]["anchor"]),
    },
}
result["passed"] = all(result[key]["passed"] for key in ("netease", "cnooc", "nonpositive_profit", "poly_payout"))
path = Path(os.environ.get("YANXU_EVIDENCE_OUTPUT", str(ROOT / "evidence/tests/specialist-simulations.json")))
path.parent.mkdir(parents=True, exist_ok=True)
path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps(result, ensure_ascii=False, indent=2))
if not result["passed"]:
    raise SystemExit(1)
