import copy
import uuid

from app.api.simulations import _apply
from app.schemas import SimulationCreate


def test_scalar_bear_bull_driver_applies_to_both_forecast_years():
    cfg = {
        "meta": {"name": "测试"},
        "inputs": {"price": {"value": 10}},
        "deep": {
            "drivers": [{"key": "payout", "base": [0.4, 0.5, 0.6], "bear": 0.45, "bull": 0.55}],
            "valuation": {"primary": {}},
        },
    }
    payload = SimulationCreate(version_id=uuid.uuid4(), drivers={"payout": {"base": "0.5"}}, primary={"target_yield": "0.055"})
    expected = {"bear": [0.4, 0.5, 0.5], "base": [0.4, 0.5, 0.6], "bull": [0.4, 0.5, 0.5]}
    for scenario, values in expected.items():
        candidate = copy.deepcopy(cfg)
        _apply(candidate, payload, scenario)
        assert candidate["deep"]["drivers"][0]["base"] == values
        assert isinstance(candidate["deep"]["valuation"]["primary"]["target_yield"], float)
