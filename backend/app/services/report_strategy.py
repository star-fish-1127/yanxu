"""Isolated adapters for the original company-specific report generators.

Original Skills remain read-only.  A task-local copy replaces only path constants and
hard-coded target/price-comparison wording.  Missing anchors fail closed rather than
silently running a script that might write into the original research directories.
"""
import os
import json
import re
from pathlib import Path

from ..config import get_settings


SPECIAL = {
    "09999.HK": ("build_report_netease.py", "网易"),
    "00168.HK": ("build_report_tsingtao.py", "青岛啤酒股份"),
    "00883.HK": ("build_report_cnooc.py", "中海油"),
}


def special_for(ticker: str):
    code = str(ticker).upper().split(".")[0]
    canonical = f"{int(code):05d}.HK" if code.isdigit() else str(ticker).upper()
    return SPECIAL.get(canonical)


def _replace_required(source: str, old: str, new: str) -> str:
    if old not in source:
        raise RuntimeError(f"专属报告脚本结构已变化，拒绝静默执行：缺少 {old[:60]}")
    return source.replace(old, new)


def materialize_special(ticker: str, destination: Path, company_json: Path) -> Path | None:
    selected = special_for(ticker)
    if not selected:
        return None
    filename, folder = selected
    code = str(ticker).upper().split(".")[0]
    ticker = f"{int(code):05d}.HK" if code.isdigit() else str(ticker).upper()
    source_path = get_settings().investment_root / ".skills/hk-stock-tracker/scripts" / filename
    source = source_path.read_text(encoding="utf-8")
    source = _replace_required(source, 'BASE = "/Users/zhaoxiang/Documents/project/投资"', 'BASE = os.environ["YANXU_ORIGINAL_ROOT"]')
    source = _replace_required(source, f'ROOT = os.path.join(BASE, "{folder}")', 'ROOT = os.path.dirname(os.environ["YANXU_WORKBOOK"])')
    if ticker == "00883.HK":
        source = _replace_required(source, 'JSON_PATH = os.path.join(ROOT, "中海油输入.json")', 'JSON_PATH = os.environ["YANXU_COMPANY_JSON"]')
        # The field contract formats normalized DPS to two decimals.  Keep the
        # report on that same precision; three decimals only happened to pass
        # when the discarded third digit was zero.
        source = _replace_required(source, '正常化每股股息（DPS）**{hkd(rv.get("ndps"), 3)}**', '正常化每股股息（DPS）**{hkd(rv.get("ndps"), 2)}**')
    else:
        anchor = 'ROOT = os.path.dirname(os.environ["YANXU_WORKBOOK"])'
        injection = anchor + '\nINP = json.load(open(os.environ["YANXU_COMPANY_JSON"], encoding="utf-8"))\nTARGET_IRR = float(INP["deep"]["holding"]["target_irr"])\n\ndef relation(a, b):\n    return "低于" if a < b else "高于" if a > b else "等于"\n'
        source = _replace_required(source, anchor, injection)
        source = source.replace("目标10%", "{pct(TARGET_IRR, 1)}")
        source = source.replace("目标 IRR 10%", "目标 IRR {pct(TARGET_IRR, 1)}")
    if ticker == "09999.HK":
        source = _replace_required(source, 'upside = v["anchor"] / v["price"] - 1', 'upside = v["anchor"] / v["price"] - 1\nprice_review = "进入模型复核区" if v["price"] <= v["anchor"] else "高于主锚，未进入模型复核区"')
        source = _replace_required(source, "现价 {f2(v['price'])} 港元进入模型复核区、暂不开新仓。", "现价 {f2(v['price'])} 港元{price_review}、暂不开新仓。")
        source = _replace_required(source, "现价 {f2(v['price'])} 港元低于基准最高买入价 {f2(v['h_pmax_base'])} 港元", "现价 {f2(v['price'])} 港元{relation(v['price'], v['h_pmax_base'])}基准最高买入价 {f2(v['h_pmax_base'])} 港元")
        source = source.replace("主锚×0.80={f2(ANCHOR*0.8)}，低于现价 {f2(PRICE)} 港元", "主锚×0.8={f2(v['anchor']*0.8)}，{relation(v['anchor']*0.8, v['price'])}现价 {f2(v['price'])} 港元")
    if ticker == "00168.HK":
        source = _replace_required(source, "现价 {f2(v['price'])} 港元**高于基准最高买入价 {f2(v['h_pmax_base'])} 港元**", "现价 {f2(v['price'])} 港元**{relation(v['price'], v['h_pmax_base'])}基准最高买入价 {f2(v['h_pmax_base'])} 港元**")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(source, encoding="utf-8")
    return destination


def materialize_generic(destination: Path) -> Path:
    source_path = get_settings().investment_root / ".skills/hk-deep-research/scripts/build_report.py"
    source = source_path.read_text(encoding="utf-8")
    source = _replace_required(source, 'BASE = "/Users/zhaoxiang/Documents/project/投资"', 'BASE = os.environ["YANXU_ORIGINAL_ROOT"]')
    source = _replace_required(source, "sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))", 'sys.path.insert(0, os.environ["YANXU_DEEP_SCRIPTS"])')
    source = _replace_required(source, 'TEXT_KEYS = {"company", "ticker", "asof"}', 'TEXT_KEYS = {"company", "ticker", "asof", "target_irr", "external_evidence"}')
    source = _replace_required(source, 'keywords = ext.get("evidence_keywords") or ["外部可比估值暂缺数据", "原始链接待补", "外部价不参与结论"]', 'keywords = (ext.get("evidence_keywords") or ["外部可比估值暂缺数据", "原始链接待补", "外部价不参与结论"]) if urls else ["外部可比估值暂缺数据", "原始链接待补", "外部价不参与结论"]')
    source = _replace_required(source, 'TEXT_VALS = {"company": _meta.get("name", ""), "ticker": _meta.get("ticker", ""), "asof": _meta.get("asof", "")}', 'TEXT_VALS = {"company": _meta.get("name", ""), "ticker": _meta.get("ticker", ""), "asof": _meta.get("asof", ""), "target_irr": f"{float(deep.get(\'holding\', {}).get(\'target_irr\', 0.10)):.1%}"}\n    _external = deep.get("valuation", {}).get("external", {})\n    _keywords = (list(_external.get("evidence_keywords", [])) + [str(_external.get("note", "")), str(_external.get("evidence_log", ""))]) if _external.get("urls") else []\n    _status = _external.get("evidence_status", "无可核实来源")\n    _urls = list(_external.get("urls", []))\n    TEXT_VALS["external_evidence"] = "；".join(_keywords + _urls) + "。外部证据状态：" + _status + ("。" if _urls else "。原始链接待补，外部价不参与结论。")')
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(source, encoding="utf-8")
    return destination


def materialize_model_scripts(job_dir: Path, company_json: Path) -> tuple[Path, Path]:
    """Copy the builder/verifier into the job and correct cyclical missing-parameter handling.

    A blank exit yield is missing data; non-numeric normalized DPS remains model-not-applicable.
    The original Skill files are never edited.
    """
    stock = get_settings().investment_root / ".skills/hk-stock-tracker/scripts"
    destination = job_dir / "input"
    destination.mkdir(parents=True, exist_ok=True)
    builder = destination / "build_tracker.py"
    holding = destination / "build_holding.py"
    verifier = destination / "verify_holding.py"
    builder_source = (stock / "build_tracker.py").read_text(encoding="utf-8")
    builder_source = _replace_required(builder_source, "import sys\n", f'import sys\nsys.path.insert(1, r"{stock}")\n')
    builder.write_text(builder_source, encoding="utf-8")
    holding_source = (stock / "build_holding.py").read_text(encoding="utf-8")
    old = '''[f'=IF(NOT({OK}),"缺数据",IF(OR({CC[i]}${param_row}="",NOT(ISNUMBER({CC[i]}{dps_exit_row}))),"{NA}",'
             f'{CC[i]}{dps_exit_row}*(1-{TAX})/{CC[i]}${param_row}))' '''.rstrip()
    new = '''[f'=IF(NOT({OK}),"缺数据",IF({CC[i]}${param_row}="","缺数据",IF(NOT(ISNUMBER({CC[i]}{dps_exit_row})),"{NA}",'
             f'{CC[i]}{dps_exit_row}*(1-{TAX})/{CC[i]}${param_row})))' '''.rstrip()
    holding_source = _replace_required(holding_source, old, new)
    # The downside case is an additional 20% haircut on the *current* net-cash
    # inclusion ratio.  A literal 0.8 becomes a no-op when the user already
    # selected 80%, violating the original sensitivity acceptance assertion.
    holding_source = _replace_required(holding_source, "C{nc_exit_row}*0.8", "C{nc_exit_row}*'估值三档'!$J$13*0.8")
    holding_source = _replace_required(holding_source, "仅退出净现金计入比例100%→80%，其他输入不变", "在当前净现金计入比例基础上再按80%折算，其他输入不变")
    holding.write_text(holding_source, encoding="utf-8")
    verifier_source = (stock / "verify_holding.py").read_text(encoding="utf-8")
    years = (json.loads(company_json.read_text(encoding="utf-8")).get("deep") or {}).get("years") or []
    offset = int(years[1][:4]) - 2027 if len(years) > 1 and re.fullmatch(r"\d{4}E", years[1]) else 0
    if offset:
        verifier_source = re.sub(r"\b(202[6-9]|2030)\b", lambda match: str(int(match.group(1)) + offset), verifier_source)
    verifier.write_text(verifier_source, encoding="utf-8")
    return builder, verifier


def materialize_deep_verifier(company_json: Path) -> Path:
    cfg = json.loads(company_json.read_text(encoding="utf-8"))
    years = (cfg.get("deep") or {}).get("years") or []
    focus_year = years[1] if len(years) > 1 else "2027E"
    source = (get_settings().investment_root / ".skills/hk-stock-tracker/scripts/verify_deep_acceptance.py").read_text(encoding="utf-8")
    source = _replace_required(source, 'BASE = "/Users/zhaoxiang/Documents/project/投资"', 'BASE = os.environ["YANXU_ORIGINAL_ROOT"]\nsys.path.insert(0, os.path.join(BASE, ".skills/hk-stock-tracker/scripts"))')
    source = _replace_required(source, '''        vr = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                          "hk-deep-research", "scripts", "verify_report.py")''', '        vr = os.path.join(BASE, ".skills/hk-deep-research/scripts/verify_report.py")')
    # The original shock assigns -5%, which is a no-op when a bear scenario is
    # already at -5%.  Preserve the original result for ordinary inputs and make
    # an already-stressed input strictly lower, without weakening assertion A.
    source = _replace_required(source, '                drv["base"][1] = -0.05', '                drv["base"][1] = min(-0.05, float(drv["base"][1]) - 0.05)')
    if focus_year != "2027E":
        source = source.replace("2027", focus_year.removesuffix("E"))
    destination = company_json.parent / "verify_deep_acceptance.py"
    destination.write_text(source, encoding="utf-8")
    return destination


def special_environment(company_json: Path) -> dict:
    env = dict(os.environ)
    workbook = json.loads(company_json.read_text(encoding="utf-8"))["meta"]["output_path"]
    env.update({"YANXU_ORIGINAL_ROOT": str(get_settings().investment_root), "YANXU_COMPANY_JSON": str(company_json), "YANXU_WORKBOOK": workbook, "YANXU_DEEP_SCRIPTS": str(get_settings().investment_root / ".skills/hk-deep-research/scripts")})
    return env
