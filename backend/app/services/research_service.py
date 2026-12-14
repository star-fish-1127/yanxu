import math
from datetime import date
from decimal import Decimal
from typing import Any

from .calculations import discount_cap, safety_margin, upside
from .draft_service import resolve_model_type
from .identity import normalize_alias
from .jsonutil import hash_json


def _f(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def _light_value(item: dict, values: dict):
    value = item.get("value")
    if isinstance(value, str) and value.startswith("="):
        return _f(values.get(value[1:]))
    return _f(value)


def evaluate_light(item: dict, values: dict | None = None) -> str:
    values = values or {}
    value = _light_value(item, values)
    if value is None:
        return "未知"
    import re
    formula = str(item.get("test") or "")
    conditions = re.findall(r"\$G\{row\}\s*(>=|<=|>|<|=)\s*(-?\d+(?:\.\d+)?)\s*,\s*[\"'](绿|黄|红)[\"']", formula)
    operators = {">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, "<": lambda a, b: a < b, "=": lambda a, b: a == b}
    for operator, threshold, state in conditions:
        if operators[operator](value, float(threshold)):
            return state
    if conditions:
        states = re.findall(r"[\"'](绿|黄|红)[\"']", formula)
        return states[-1] if states else "未知"
    green_text = str(item.get("green") or "")
    match = re.search(r"(>=|<=|≥|≤|>|<)\s*(-?\d+(?:\.\d+)?)", green_text)
    if match:
        operator = {">=": ">=", "≥": ">=", "<=": "<=", "≤": "<="}.get(match.group(1), match.group(1))
        if operators[operator](value, float(match.group(2))):
            return "绿"
        yellow_text = str(item.get("yellow") or "")
        yellow = re.search(r"(>=|<=|≥|≤|>|<)\s*(-?\d+(?:\.\d+)?)", yellow_text)
        if yellow:
            operator = {">=": ">=", "≥": ">=", "<=": "<=", "≤": "<="}.get(yellow.group(1), yellow.group(1))
            if operators[operator](value, float(yellow.group(2))):
                return "黄"
        return "红"
    return "未知"


def _period(value) -> date | None:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _entry_item(raw: Any, kind: str, workbook_open: bool) -> dict:
    """Mirror the Skill's explicit-pass rule, including resolved-but-stale evidence."""
    if isinstance(raw, str):
        item = {"text": raw, "critical": True}
    else:
        item = dict(raw or {})
    explicit_status = item.get("status")
    if explicit_status is not None:
        status = str(explicit_status)
    elif "resolved" in item:
        status = "已核销" if item.get("resolved") else "未清"
    else:
        # Excel may contain reviewer-entered states not present in the JSON.  Only an
        # explicitly open workbook can supply that state; unknown strings never pass.
        status = ("已达标" if kind == "condition" else "已核销") if workbook_open else "未清"
    next_review = item.get("next_review", item.get("review_date"))
    permanent = next_review == "永久有效"
    review_date = None if permanent else _period(next_review)
    return {
        "kind": kind,
        "text": item.get("text") or item.get("name") or str(raw),
        "critical": bool(item.get("critical", True)),
        "status": status,
        "next_review": "永久有效" if permanent else review_date.isoformat() if review_date else None,
        "permanent": permanent,
        "date_configured": permanent or review_date is not None,
        "_review_date": review_date,
    }


def _evaluate_entry(cfg: dict, values: dict, lights: list[dict], evaluation_date: date) -> dict:
    concl = str(values.get("concl") or "")
    workbook_open = "可新开仓" in concl
    raw_items = [row for row in (cfg.get("sources") or {}).get("todos", []) if row.get("critical")]
    raw_items += list((cfg.get("deep") or {}).get("verify_conditions") or [])
    items = []
    for raw in (cfg.get("sources") or {}).get("todos", []):
        if raw.get("critical"):
            items.append(_entry_item(raw, "disclosure", workbook_open))
    for raw in (cfg.get("deep") or {}).get("verify_conditions") or []:
        if isinstance(raw, str) and (cfg.get("deep") or {}).get("verify_next_review") is not None:
            raw = {"text": raw, "next_review": cfg["deep"]["verify_next_review"]}
        items.append(_entry_item(raw, "condition", workbook_open))
    for item in items:
        item["passed"] = (
            item["status"] in {"已核销", "已达标"}
            and item["date_configured"]
            and (item["permanent"] or item["_review_date"] >= evaluation_date)
        )
        item.pop("_review_date", None)
    open_items = [row["text"] for row in items if row["status"] not in {"已核销", "已达标"}]
    missing_dates = [row["text"] for row in items if not row["date_configured"]]
    expired = [row["text"] for row in items if row["status"] in {"已核销", "已达标"} and row["date_configured"] and not row["permanent"] and _period(row["next_review"]) < evaluation_date]
    failed_items = [row["text"] for row in items if not row["passed"]]
    red = [row["name"] for row in lights if row["state"] == "红"]
    non_price = [row for row in lights if not str(row.get("value") or "").startswith("=PRICE_LIGHT")]
    green = sum(row["state"] == "绿" for row in non_price)
    blockers_open = [row["name"] for row in non_price if row.get("blocker") and row["state"] != "绿"]
    unknown = [row["name"] for row in lights if row["state"] in {"未知", "待填"}]
    # The workbook is authoritative for the original seven-state formula.  The
    # additional item checks apply the current evaluation date, not stale asof.
    entry_pass = workbook_open and not failed_items and not red and green >= 3 and not blockers_open and not unknown
    return {
        "evaluation_date": evaluation_date.isoformat(),
        "workbook_conclusion": concl or None,
        "workbook_open": workbook_open,
        "items": items,
        "open_items": open_items,
        "missing_dates": missing_dates,
        "expired": expired,
        "failed_items": failed_items,
        "red": red,
        "green": green,
        "blockers_open": blockers_open,
        "unknown": unknown,
        "passed": entry_pass,
    }


def research_summary(cfg: dict, values: dict, target_return=0.10, margin_required=0.20, evaluation_date=None) -> dict:
    meta = cfg.get("meta") or {}
    deep = cfg.get("deep") or {}
    model = resolve_model_type(cfg)
    price, anchor = _f(values.get("price")), _f(values.get("anchor"))
    margin = _f(safety_margin(Decimal(str(price)), Decimal(str(anchor)))) if price is not None and anchor is not None else None
    irr = _f(values.get("h_irr_base"))
    target = float(target_return)
    required_margin = float(margin_required)
    margin_cap = _f(discount_cap(Decimal(str(anchor)), Decimal(str(required_margin)))) if anchor is not None else None
    max_price = _f(values.get("h_pmax_base"))
    evaluated_on = _period(evaluation_date) or _period(meta.get("asof")) or date.today()
    lights = []
    for item in (cfg.get("lights") or {}).get("items", []):
        lights.append({"name": item.get("name"), "state": evaluate_light(item, values), "observed": _light_value(item, values), "threshold": item.get("green") or item.get("test") or "按原 Skill 信号公式", "note": item.get("note") or item.get("reason") or item.get("green") or "详见来源与质量验收记录", "blocker": bool(item.get("blocker")), "asof": item.get("asof") or meta.get("asof"), "value": item.get("value")})
    price_light = next((row for row in lights if str(row.get("value") or "").startswith("=PRICE_LIGHT")), None)
    non_price = [row for row in lights if row is not price_light]
    red = [row["name"] for row in non_price if row["state"] == "红"]
    green = sum(row["state"] == "绿" for row in non_price)
    blockers = [row["name"] for row in non_price if row.get("blocker") and row["state"] != "绿"]
    fundamental_pass = not red and green >= 3 and not blockers
    entry = _evaluate_entry(cfg, values, lights, evaluated_on)
    evidence_pass = not entry["failed_items"]
    price_pass = price is not None and anchor is not None and anchor > 0 and price <= anchor
    return_pass = irr is not None and irr >= target
    margin_pass = margin is not None and margin >= required_margin
    model_applicable = anchor is not None and anchor > 0
    is_demo = bool(meta.get("is_demo") or "演示" in str(meta.get("name", "")))
    qualified = entry["passed"] and return_pass and margin_pass and model_applicable and not is_demo
    reasons = []
    if not model_applicable:
        reasons.append("模型暂不适用或主锚无效")
    if not price_pass:
        reasons.append("价格未到主锚")
    if not return_pass:
        reasons.append("持有期年化未达目标")
    if not margin_pass:
        reasons.append("安全边际未达到要求折价")
    if not fundamental_pass:
        reasons.append("基本面红灯、硬条件或绿灯数量未通过")
    if not entry["workbook_open"]:
        reasons.append("原工作簿综合入场状态未明确放行")
    if entry["failed_items"]:
        reasons.append(f"关键验证未清或证据失效 {len(entry['failed_items'])} 项")
    if entry["unknown"]:
        reasons.append(f"未知灯 {len(entry['unknown'])} 项")
    if is_demo:
        reasons.append("演示样本不参与正式准入")
    forecast_years = list(deep.get("years") or ["2026E", "2027E", "2028E"])
    middle_year = forecast_years[1] if len(forecast_years) > 1 else forecast_years[0]
    last_year = forecast_years[2] if len(forecast_years) > 2 else forecast_years[-1]
    forecast_keys = {f"rev_{middle_year}": "rev_2027E", f"np_{middle_year}": "np_2027E", f"dps_{middle_year}": "dps_2027E",
                     f"rev_{last_year}": "rev_2028E", f"np_{last_year}": "np_2028E", "np_bear": "np_bear"}
    forecasts = {key: _f(values.get(source_key)) for key, source_key in forecast_keys.items()}
    drivers = [row for row in deep.get("drivers", []) if row.get("base")]
    model_ledger = []
    for row in deep.get("drivers", []):
        model_ledger.append({"name": row.get("name"), "period": middle_year, "scenario": "base", "value": row.get("base", [None, None, None])[1] if isinstance(row.get("base"), list) and len(row.get("base")) > 1 else None, "unit": row.get("unit"), "basis": "assumption", "model_path": f"deep.drivers.{row.get('key')}.{middle_year}"})
    for key, val in forecasts.items():
        model_ledger.append({"name": key, "period": middle_year if middle_year in key else last_year if last_year in key else middle_year, "scenario": "bear" if "bear" in key else "base", "value": val, "unit": "HKD/share" if key.startswith("dps") else "CNY 100m", "basis": "calculated", "model_path": f"recalc.{forecast_keys[key]}"})
    return {
        "security": {"name": meta.get("name"), "ticker": meta.get("ticker"), "counter": "HKD", "is_demo": is_demo},
        "model": model,
        "as_of": meta.get("asof"),
        "report_period": meta.get("report_period"),
        "price": price,
        "anchor": anchor,
        "check": _f(values.get("check")),
        "low": _f(values.get("low")),
        "high": _f(values.get("high")),
        "stress": _f(values.get("stress")),
        "external": _f(values.get("ext")),
        "upside": _f(upside(Decimal(str(price)), Decimal(str(anchor)))) if price is not None and anchor is not None else None,
        "margin": margin,
        "safety_margin": margin,
        "irr": irr,
        "bear_return": _f(values.get("h_ret_bear")),
        "margin_required": required_margin,
        "discount_cap": margin_cap,
        "margin_pass": margin_pass,
        "holding": {"target_irr": target, "irr": irr, "return": _f(values.get("h_ret_base")), "max_price": max_price, "exit_value": _f(values.get("h_exit_base")), "exit_date": (deep.get("holding") or {}).get("exit_date")},
        "max_price": max_price,
        "target_return": target,
        "return_pass": return_pass,
        "price_to_line": price_pass,
        "fundamental_pass": fundamental_pass,
        "evidence_pass": evidence_pass,
        "entry_gate_pass": entry["passed"],
        "entry_gate": entry,
        "model_applicable": model_applicable,
        "qualified": qualified,
        "risk_blocked": not entry["passed"] or bool(red or blockers or entry["failed_items"] or entry["unknown"]),
        "blocking_reasons": reasons,
        "title_verdict": meta.get("title_verdict"),
        "overview": (cfg.get("overview") or {}).get("conclusion"),
        "conclusion": (cfg.get("overview") or {}).get("conclusion") or meta.get("title_verdict"),
        "controversies": (cfg.get("deep") or {}).get("controversies") or [],
        "forecasts": forecasts,
        "holding_scenarios": {scenario: {"irr": _f(values.get(f"h_irr_{scenario}")), "return": _f(values.get(f"h_ret_{scenario}")), "max_price": _f(values.get(f"h_pmax_{scenario}")), "exit_value": _f(values.get(f"h_exit_{scenario}"))} for scenario in ("bear", "base", "bull")},
        "drivers": drivers,
        "model_ledger": model_ledger,
        "workbook_hash": None,
        "input_hash": hash_json(cfg),
        "formula_version": "yanxu-skills-v1.1+entry-v2",
        "lights": lights,
        "caliber": {"currency": meta.get("currency"), "price_currency": meta.get("price_ccy", "港元"), "fx": _f((cfg.get("inputs") or {}).get("fx", {}).get("value")), "consolidation": "归母/TTM见输入"},
        "comparison_basis": f"{meta.get('report_period')}|{model}|exit={(deep.get('holding') or {}).get('exit_date')}|fx={_f((cfg.get('inputs') or {}).get('fx', {}).get('value'))}|margin={required_margin:g}|target={target:g}",
        "comparison_basis_detail": {"model": model, "anchor_year": middle_year, "research_date": meta.get("asof"), "evaluation_date": evaluated_on.isoformat(), "target_return": target, "margin_required": required_margin, "exit_date": (deep.get("holding") or {}).get("exit_date"), "exit_assumption": (deep.get("holding") or {}).get("exit_assumption"), "currency": meta.get("currency"), "fx": _f((cfg.get("inputs") or {}).get("fx", {}).get("value")), "report_period": meta.get("report_period"), "consolidation": "归母/TTM见输入"},
        "original": values,
    }


def comparison_facts(version_a, version_b) -> dict:
    if version_a.security_id != version_b.security_id:
        raise ValueError("只能比较同一证券")
    same = version_a.comparison_basis == version_b.comparison_basis
    return {"comparable": same, "differences": [] if same else ["comparison_basis"], "basis_a": version_a.comparison_basis, "basis_b": version_b.comparison_basis}


NUMERIC_SUMMARY_FIELDS = ("price", "anchor", "safety_margin", "margin", "irr", "bear_return", "max_price",
    "target_return", "margin_required", "discount_cap", "check", "low", "high", "stress", "external")


def numeric_summary(summary: dict) -> dict:
    """Unify legacy JSON numeric strings and new Decimal values at the read boundary."""
    for key in NUMERIC_SUMMARY_FIELDS:
        value = summary.get(key)
        if value is None or isinstance(value, bool):
            continue
        try:
            summary[key] = float(value)
        except (TypeError, ValueError):
            summary[key] = None
    return summary


def signal_rows(summary: dict) -> list[dict]:
    """Stable observed/threshold pairs for API and persistence; never use price for every rule."""
    holding = summary["holding"]
    entry = summary["entry_gate"]
    return [
        {"rule": "price_to_line", "threshold": f"price<=anchor ({summary['anchor']})", "observed": summary["price"], "passed": summary["price_to_line"], "reason": "价格触线仅启动复核"},
        {"rule": "target_return", "threshold": f"irr>={holding['target_irr']}", "observed": holding["irr"], "passed": summary["return_pass"], "reason": "基准持有期年化与本次目标比较"},
        {"rule": "margin", "threshold": f"margin>={summary['margin_required']}", "observed": summary["margin"], "passed": summary["margin_pass"], "reason": f"折价上限={summary['discount_cap']}；与目标收益率最高价分列"},
        {"rule": "fundamental", "threshold": "red=0 and green>=3 and blockers_open=0", "observed": {"red": entry["red"], "green": entry["green"], "blockers_open": entry["blockers_open"]}, "passed": summary["fundamental_pass"], "reason": "沿用原 Skill 六盏灯规则"},
        {"rule": "evidence", "threshold": "critical/conditions explicitly passed and review_date valid", "observed": {"failed": entry["failed_items"], "expired": entry["expired"], "missing_dates": entry["missing_dates"], "evaluation_date": entry["evaluation_date"]}, "passed": summary["evidence_pass"], "reason": "已解决不等于永久有效；空日期与过期均阻断"},
        {"rule": "entry_gate", "threshold": "workbook conclusion explicitly 可新开仓 and original rules pass", "observed": entry["workbook_conclusion"], "passed": summary["entry_gate_pass"], "reason": "原工作簿综合状态与本次评估日联合判断"},
        {"rule": "model", "threshold": "anchor>0", "observed": summary["anchor"], "passed": summary["model_applicable"], "reason": "模型适用边界"},
        {"rule": "qualified", "threshold": "entry_gate and target_return and margin and model and not demo", "observed": {"entry_gate": summary["entry_gate_pass"], "target_return": summary["return_pass"], "margin": summary["margin_pass"], "model": summary["model_applicable"], "demo": summary["security"]["is_demo"]}, "passed": summary["qualified"], "reason": "；".join(summary["blocking_reasons"]) or "全部通过"},
    ]
