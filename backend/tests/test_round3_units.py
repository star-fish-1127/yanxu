import copy
import json
import pytest

from app.config import get_settings
from app.services.agent_service import AgentError
from app.services.draft_service import apply_draft
from tests.test_round2_controls import BASE_CFG

SOURCE={"id":"S1","title":"单位矩阵固定来源","reference":"https://example.com/units","locator":"单位测试行","published_at":"2026-12-01"}

def request(cfg=BASE_CFG):
    return {"kind":"financial_update","ticker":cfg["meta"]["ticker"],"security_name":cfg["meta"]["name"],"as_of":"2026-12-13","target_return":0.1,"baseline":copy.deepcopy(cfg)}

def run(facts=None,assumptions=None,cfg=BASE_CFG):
    return apply_draft({"model":"income","gaps":[],"sources":[SOURCE],"facts":facts or [],"assumptions":assumptions or []},request(cfg))

@pytest.mark.parametrize("unit,raw", [("元","17126000000"),("千元","17126000"),("万元","1712600"),("百万元","17126"),("亿元","171.26")])
def test_r3_a04_hist_and_financial_share_one_amount_matrix(unit,raw):
    facts=[{"metric":"deep.hist.revenue","period":"2025A","value":raw,"unit":unit,"currency":"CNY","basis":"固定单位矩阵","source_id":"S1"},{"metric":"收入(亿元)","period":"FY2025（实际）","value":raw,"unit":unit,"currency":"CNY","basis":"固定单位矩阵","source_id":"S1"}]
    cfg,records=run(facts)
    assert cfg["deep"]["hist"]["revenue"]==pytest.approx(171.26)
    row=next(row for row in cfg["financials"]["rows"] if row["period"]=="FY2025（实际）")
    assert row["values"][0]==pytest.approx(171.26)
    assert all(r["unit"]=="亿元" and r["model_unit"]=="亿元人民币" and r["original_unit"]==unit for r in records)

def test_r3_a05_growth_driver_and_historical_shares_convert():
    cfg=json.loads((get_settings().investment_root/"网易/网易输入.json").read_text())
    facts=[{"metric":"deep.hist.shares_start","period":"2025A","value":"320128","unit":"万股","currency":"CNY","basis":"股数披露","source_id":"S1"}]
    assumptions=[{"metric":"new_game_rev","period":"2027E","scenario":"base","value":"482800","unit":"万元","reason":"增长驱动单位测试","source_id":"S1"}]
    mapped,records=run(facts,assumptions,cfg)
    assert mapped["deep"]["hist"]["shares_start"]==pytest.approx(32.0128)
    assert next(x for x in mapped["deep"]["drivers"] if x["key"]=="new_game_rev")["base"][1]==pytest.approx(48.28)
    assert records[-1]["model_unit"]=="亿元人民币"

def test_r3_a06_unknown_cross_currency_is_rejected():
    period=BASE_CFG["inputs"]["net_profit"]["provenance"]["period"]
    fact={"metric":"net_profit","period":period,"value":"15","unit":"亿元","currency":"USD","basis":"无汇率跨币种","source_id":"S1"}
    with pytest.raises(AgentError) as exc:
        run([fact])
    assert exc.value.code=="fx_required"
