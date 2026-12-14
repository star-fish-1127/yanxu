from decimal import Decimal

from app.services.research_service import research_summary


def test_comparison_basis_normalizes_decimal_display():
    cfg = {
        "meta": {"name": "测试", "ticker": "06049.HK", "asof": "2026-12-10", "report_period": "2026H1"},
        "inputs": {"price": {"value": 10}}, "deep": {"model_type": "income", "hist": {}, "holding": {}},
        "sources": {"todos": []}, "lights": {"items": []}, "overview": {},
    }
    summary = research_summary(cfg, {"price": 10, "anchor": 12}, Decimal("0.10000000"))
    assert summary["comparison_basis"].endswith("target=0.1")
