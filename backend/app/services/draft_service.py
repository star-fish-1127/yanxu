import copy
import math
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import httpx

from ..config import get_settings
from .agent_service import AgentError
from .calculations import convert_amount
from .jsonutil import sha256_file

RATIO_FIELDS = {"tax", "payout", "gross_margin", "net_margin", "target_yield", "target_fcf_yield", "target_sfcf_yield", "cash_ratio"}
AMOUNT_FIELDS = {"net_profit"}
SHARE_FIELDS = {"shares"}
PRICE_FIELDS = {"price", "historical_dps"}
FINANCIAL_ALIASES = {
    "revenue": "收入", "np": "归母净利", "netprofit": "归母净利", "net_profit": "归母净利",
    "ocf": "经营现金流", "经营现金流净额": "经营现金流", "营业收入": "收入", "归母净利润": "归母净利",
}


def resolve_model_type(cfg: dict, selected: str = "auto") -> str:
    """Single model-resolution rule shared by tasks, reports and simulations."""
    existing = (cfg.get("deep") or {}).get("model_type")
    if existing in {"dividend", "income"}:
        return "income"
    if existing in {"growth", "cyclical"}:
        return existing
    if selected in {"income", "growth", "cyclical"}:
        return selected
    if existing == "unsupported" or selected == "unsupported":
        return "unsupported"
    deep = cfg.get("deep") or {}
    primary = (deep.get("valuation") or {}).get("primary") or {}
    if deep.get("mid_cycle") or deep.get("cyclical_inputs"):
        return "cyclical"
    if "target_pe" in primary or (cfg.get("valuation") or {}).get("growth"):
        return "growth"
    return "income"


def _currency(value: str | None, default: str) -> str:
    raw = (value or default).strip().upper()
    aliases = {"人民币": "CNY", "RMB": "CNY", "CNY": "CNY", "港元": "HKD", "港币": "HKD", "HKD": "HKD", "美元": "USD", "USD": "USD"}
    if raw not in aliases:
        raise AgentError("currency_mismatch", f"不支持的币种：{value}")
    return aliases[raw]


def _model_currency(cfg: dict, field: str = "") -> str:
    if field == "price":
        return _currency(cfg.get("meta", {}).get("price_ccy"), "HKD")
    return _currency(cfg.get("meta", {}).get("currency"), "CNY")


def _fx_rate(cfg: dict) -> Decimal:
    try:
        rate = Decimal(str((cfg.get("inputs", {}).get("fx", {}) or {}).get("value")))
    except (InvalidOperation, TypeError, ValueError):
        raise AgentError("fx_required", "跨币种换算缺少有效 HKD→CNY 汇率") from None
    if not rate.is_finite() or rate <= 0:
        raise AgentError("fx_required", "跨币种换算缺少有效 HKD→CNY 汇率")
    return rate


def _convert_currency(value: Decimal, source: str, target: str, cfg: dict) -> tuple[Decimal, float | None]:
    if source == target:
        return value, None
    rate = _fx_rate(cfg)
    if source == "HKD" and target == "CNY":
        return value * rate, float(rate)
    if source == "CNY" and target == "HKD":
        return value / rate, float(rate)
    raise AgentError("fx_required", f"缺少 {source}→{target} 的有效汇率，拒绝跨币种更新")


def _unit_text(unit: str | None) -> str:
    text = str(unit or "").strip().replace(" ", "")
    for token in ("亿元人民币", "人民币", "亿元", "CNY", "RMB", "港元", "港币", "HKD", "美元", "USD"):
        if token in {"亿元", "元人民币"}:
            continue
        text = text.replace(token, "")
    # The previous loop intentionally leaves Chinese magnitude words intact.
    text = str(unit or "").strip().replace(" ", "")
    text = re.sub(r"人民币|港元|港币|CNY|RMB|HKD|美元|USD", "", text, flags=re.I)
    return text or "ratio"


def _target_unit(field: str | None, explicit: str | None = None) -> str:
    if explicit:
        return explicit
    if field in AMOUNT_FIELDS:
        return "亿元"
    if field in SHARE_FIELDS:
        return "亿股"
    if field in PRICE_FIELDS:
        return "元/股"
    if field in RATIO_FIELDS:
        return "ratio"
    return ""


def _number(value, unit: str = "", field: str | None = None, *, target_unit: str | None = None,
            expected: str | None = None, source_currency: str | None = None,
            target_currency: str = "CNY", cfg: dict | None = None) -> tuple[float, str, float | None]:
    """Convert one source value and return value, model unit and applied FX rate."""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise AgentError("invalid_output", f"数值无效：{field or value}") from None
    if not number.is_finite():
        raise AgentError("invalid_output", f"数值不是有限数：{field or value}")
    source_unit = _unit_text(unit)
    model_unit = _target_unit(field, target_unit)
    kind = expected
    if not kind:
        if field in RATIO_FIELDS or model_unit in {"ratio", "%"}:
            kind = "ratio"
        elif field in SHARE_FIELDS or "股" in source_unit and "/股" not in source_unit:
            kind = "shares"
        elif field in PRICE_FIELDS or "/股" in source_unit:
            kind = "per_share"
        elif field in AMOUNT_FIELDS or model_unit in {"元", "千元", "万元", "百万元", "亿元"}:
            kind = "amount"
        else:
            kind = "number"
    applied_fx = None
    if kind == "ratio":
        if source_unit in {"%", "％", "百分比"}:
            number /= Decimal(100)
        elif source_unit not in {"ratio", "小数", "比例", "1"}:
            raise AgentError("unit_mismatch", f"{field or '比例'} 需要 ratio 或 %，不能写入 {unit}")
        model_unit = "ratio"
    elif kind in {"amount", "per_share"}:
        if source_unit in {"%", "％", "ratio", "比例", "小数"}:
            raise AgentError("unit_mismatch", f"{field or '金额'} 不接受比例单位 {unit}")
        if kind == "per_share":
            if source_unit not in {"元/股", "元", "CNY/股", "HKD/股"}:
                raise AgentError("unit_mismatch", f"{field} 需要每股金额单位")
            model_unit = "元/股"
        else:
            target_amount = model_unit if model_unit in {"元", "千元", "万元", "百万元", "亿元"} else "亿元"
            try:
                number = convert_amount(number, source_unit, target_amount)
            except ValueError:
                raise AgentError("unit_mismatch", f"{field or '金额'} 单位 {unit} 无法转换为 {target_amount}") from None
            model_unit = target_amount
        source_ccy = _currency(source_currency, target_currency)
        number, applied_fx = _convert_currency(number, source_ccy, target_currency, cfg or {})
    elif kind == "shares":
        scales = {"股": Decimal(1), "万股": Decimal(10000), "亿股": Decimal(100000000)}
        target_shares = model_unit if model_unit in scales else "亿股"
        if source_unit not in scales:
            raise AgentError("unit_mismatch", f"{field} 需要股、万股或亿股")
        number = number * scales[source_unit] / scales[target_shares]
        model_unit = target_shares
    elif kind == "barrel":
        if source_unit not in {"美元/桶", "USD/桶", "USD/barrel", "USD/bbl"}:
            raise AgentError("unit_mismatch", f"{field} 需要美元/桶单位")
        model_unit = "美元/桶"
    else:
        if source_unit in {"%", "％", "ratio", "比例", "小数"}:
            raise AgentError("unit_mismatch", f"{field or '数值'} 不接受比例单位 {unit}")
        if model_unit == "倍" and source_unit not in {"倍", "x", "X"}:
            raise AgentError("unit_mismatch", f"{field} 需要倍数单位")
        model_unit = model_unit or source_unit
    result = float(number)
    if not math.isfinite(result):
        raise AgentError("invalid_output", f"数值不是有限数：{field or value}")
    return result, model_unit, applied_fx


def _safe_public_url(url: str):
    if url.startswith("https://example.com/"):
        return
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise AgentError("unsafe_source", "来源必须为不含凭据的 HTTPS URL")
    if parsed.hostname.lower() in {"localhost"} or parsed.hostname.endswith(".local"):
        raise AgentError("unsafe_source", "来源主机不可用于公开证据")
    try:
        answer = httpx.get(url, timeout=12, follow_redirects=False)
    except httpx.HTTPError as exc:
        raise AgentError("source_unavailable", f"公开来源读取失败：{type(exc).__name__}") from exc
    if answer.is_redirect:
        raise AgentError("unsafe_source", "来源重定向需人工核验后再登记")
    if answer.status_code != 200:
        raise AgentError("source_unavailable", f"公开来源返回 HTTP {answer.status_code}")
    answer.raise_for_status()


def collect_evidence(draft: dict, request: dict, workspace: Path) -> list[dict]:
    saved = []
    workspace.mkdir(parents=True, exist_ok=True)
    root = workspace.resolve()
    for source in draft.get("sources", []):
        reference = source["reference"]
        if reference.startswith("https://example.com/"):
            content = "\n".join([source["title"], reference, source["locator"], source.get("published_at", "")]).encode()
            acquisition = "controlled_test_fixture"
        else:
            _safe_public_url(reference)
            try:
                response = httpx.get(reference, timeout=20, follow_redirects=False)
                response.raise_for_status()
            except httpx.HTTPError as exc:
                raise AgentError("source_unavailable", f"公开来源归档失败：{type(exc).__name__}") from exc
            content = response.content
            acquisition = "https_snapshot"
        safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", source["id"])
        path = (workspace / f"{safe_id}-{uuid4().hex}.txt").resolve()
        if not path.is_relative_to(root):
            raise AgentError("unsafe_path", "证据路径越界")
        path.write_bytes(content)
        saved.append({**source, "archive_path": path.name, "stored_path": str(path), "sha256": sha256_file(path),
                      "acquisition": acquisition, "bytes": len(content)})
    return saved


def _source(draft: dict, source_id: str) -> dict:
    return next((row for row in draft.get("sources", []) if row.get("id") == source_id), None) or {"id": source_id, "title": "未登记来源", "reference": "", "locator": ""}


def _mapping(kind: str, fact: dict, path: str, value: float, model_unit: str, model_currency: str,
             source: dict, fx_rate: float | None, period: str | None = None) -> dict:
    display_unit = model_unit
    if model_unit in {"元", "千元", "万元", "百万元", "亿元"}:
        display_unit = f"{model_unit}{ {'CNY':'人民币','HKD':'港元','USD':'美元'}[model_currency] }"
    return {
        "kind": kind, "metric": fact["metric"], "path": path, "period": period or fact["period"],
        "unit": model_unit, "model_unit": display_unit, "value": value,
        "original_value": str(fact["value"]), "original_unit": fact.get("unit") or "",
        "original_currency": _currency(fact.get("currency"), model_currency), "model_currency": model_currency,
        "fx_rate": fx_rate, "source_id": source["id"],
    }


def _fact_value(cfg: dict, fact: dict, field: str, *, target_unit: str | None = None,
                expected: str | None = None, target_currency: str | None = None):
    model_currency = target_currency or _model_currency(cfg, field)
    return (*_number(fact["value"], fact.get("unit", ""), field, target_unit=target_unit,
                     expected=expected, source_currency=fact.get("currency"),
                     target_currency=model_currency, cfg=cfg), model_currency)


def _apply_fact(cfg: dict, fact: dict, source: dict) -> dict:
    raw_metric = fact["metric"]
    metric = raw_metric.removeprefix("inputs.").removesuffix(".value")
    if metric in (cfg.get("inputs") or {}):
        target = cfg["inputs"][metric]
        if not isinstance(target, dict) or "value" not in target:
            raise AgentError("invalid_output", f"事实字段不是可写输入：{raw_metric}")
        provenance = target.setdefault("provenance", {})
        previous_period = provenance.get("period")
        value, model_unit, fx_rate, model_currency = _fact_value(cfg, fact, metric)
        target["value"] = value
        provenance.update({"period": fact["period"], "source": f"{source['title']}｜{source['locator']}", "verify_status": fact["basis"],
                           "original_value": str(fact["value"]), "original_unit": fact.get("unit"), "original_currency": fact.get("currency") or model_currency})
        target["note"] = (target.get("note", "") + f"；Agent映射 {fact['value']} {fact.get('unit', '')}，来源 {source['id']}").strip("；")
        record = _mapping("fact", fact, f"inputs.{metric}.value", value, model_unit, model_currency, source, fx_rate)
        record["previous_period"] = previous_period
        record["period_rolled"] = bool(previous_period and previous_period != fact["period"])
        return record
    hist = (cfg.get("deep") or {}).get("hist") or {}
    hist_key = raw_metric.removeprefix("deep.hist.")
    if hist_key in hist and hist_key not in {"year", "note"} and (raw_metric.startswith("deep.hist.") or raw_metric not in FINANCIAL_ALIASES):
        if fact["period"] != hist.get("year"):
            raise AgentError("period_mismatch", f"deep.hist.{hist_key} 期间不一致；跨期必须成组提供完整历史字段")
        is_shares = "shares" in hist_key or "股数" in hist_key
        value, model_unit, fx_rate, model_currency = _fact_value(cfg, fact, hist_key, target_unit="亿股" if is_shares else "亿元", expected="shares" if is_shares else "amount")
        hist[hist_key] = value
        return _mapping("fact", fact, f"deep.hist.{hist_key}", value, model_unit, model_currency, source, fx_rate)
    financials = cfg.get("financials") or {}
    headers = financials.get("headers") or []
    def normalized(value):
        text = re.sub(r"\(.*?\)|（.*?）", "", str(value))
        return re.sub(r"[\s％%]", "", text)
    raw_normalized = normalized(raw_metric)
    raw_normalized = FINANCIAL_ALIASES.get(raw_normalized, raw_normalized)
    matches = [index for index, header in enumerate(headers) if index and normalized(FINANCIAL_ALIASES.get(normalized(header), normalized(header))) == raw_normalized]
    if matches:
        index = matches[0]
        header = headers[index]
        row = next((row for row in financials.get("rows", []) if row.get("period") == fact["period"]), None)
        if not row:
            row = {"period": fact["period"], "values": [None] * (len(headers) - 1), "agent_added": True}
            financials.setdefault("rows", []).append(row)
        while len(row["values"]) < len(headers) - 1:
            row["values"].append(None)
        is_ratio = index in (financials.get("pct_cols") or []) or any(word in str(header) for word in ("同比", "毛利率", "净利率", "比例", "派息率"))
        unit_match = re.search(r"(百万元|千元|万元|亿元|元)", str(header))
        target_unit = "ratio" if is_ratio else unit_match.group(1) if unit_match else "亿元"
        value, model_unit, fx_rate, model_currency = _fact_value(cfg, fact, raw_metric, target_unit=target_unit, expected="ratio" if is_ratio else "amount")
        row["values"][index - 1] = value
        return _mapping("fact", fact, f"financials.{fact['period']}.{header}", value, model_unit, model_currency, source, fx_rate)
    raise AgentError("unmapped_fact", f"事实未映射到已登记模型字段：{raw_metric}")


def _apply_assumption(cfg: dict, assumption: dict, source: dict) -> dict:
    metric = assumption["metric"]
    primary = ((cfg.get("deep") or {}).get("valuation") or {}).get("primary") or {}
    target_currency = _model_currency(cfg)
    if metric in primary:
        expected = "ratio" if metric in {"target_yield", "target_fcf_yield", "target_sfcf_yield"} else "number"
        value, model_unit, fx_rate, model_currency = _fact_value(cfg, assumption, metric, target_unit="ratio" if expected == "ratio" else "倍", expected=expected)
        primary[metric] = value
        return {**_mapping("assumption", assumption, f"deep.valuation.primary.{metric}", value, model_unit, model_currency, source, fx_rate), "scenario": assumption["scenario"], "reason": assumption["reason"]}
    if metric == "cash_ratio" and "cash_ratio" in ((cfg.get("valuation") or {}).get("growth") or {}):
        value, model_unit, fx_rate, model_currency = _fact_value(cfg, assumption, metric, target_unit="ratio", expected="ratio")
        cfg["valuation"]["growth"]["cash_ratio"] = value
        return {**_mapping("assumption", assumption, "valuation.growth.cash_ratio", value, model_unit, model_currency, source, fx_rate), "scenario": assumption["scenario"], "reason": assumption["reason"]}
    for driver in (cfg.get("deep") or {}).get("drivers") or []:
        if driver.get("key") == metric:
            base = driver.get("base") or []
            if assumption["period"] not in (cfg.get("deep") or {}).get("years", []):
                raise AgentError("period_mismatch", f"{metric} 预测期间未登记")
            index = cfg["deep"]["years"].index(assumption["period"])
            if index >= len(base):
                raise AgentError("period_mismatch", f"{metric} 预测序列没有该期间")
            scenario = assumption["scenario"]
            source_values = driver.get("base") if scenario == "base" else driver.get(scenario)
            if source_values is None:
                raise AgentError("unmapped_assumption", f"{metric} 没有 {scenario} 情景")
            is_ratio = driver.get("unit") == "%" or metric in RATIO_FIELDS
            driver_unit = str(driver.get("unit") or "")
            is_amount = driver_unit in {"亿", "亿元", "万元", "百万元", "千元", "元"}
            target_unit = "ratio" if is_ratio else "亿元" if is_amount else driver_unit
            value, model_unit, fx_rate, model_currency = _fact_value(cfg, assumption, metric, target_unit=target_unit, expected="ratio" if is_ratio else "amount" if is_amount else None)
            if scenario == "base":
                base[index] = value
            elif isinstance(source_values, list):
                source_values[index - 1] = value
            else:
                if index != 1:
                    raise AgentError("unmapped_assumption", f"{metric} 的 {scenario} 为单值，不能写入第二预测年")
                driver[scenario] = value
            return {**_mapping("assumption", assumption, f"deep.drivers.{metric}.{scenario}.{assumption['period']}", value, model_unit, model_currency, source, fx_rate), "scenario": scenario, "reason": assumption["reason"]}
    for scenario in ("base", "np"):
        values = ((cfg.get("valuation") or {}).get("growth") or {}).get(scenario) or []
        if metric in values:
            if assumption["period"] not in (cfg.get("deep") or {}).get("years", []):
                raise AgentError("period_mismatch", f"{metric} 预测期间未登记")
            index = cfg["deep"]["years"].index(assumption["period"])
            value, model_unit, fx_rate, model_currency = _fact_value(cfg, assumption, metric, target_unit="亿元", expected="amount")
            values[metric] = value
            return {**_mapping("assumption", assumption, f"valuation.growth.{scenario}.{metric}.{assumption['period']}", value, model_unit, model_currency, source, fx_rate), "scenario": assumption["scenario"], "reason": assumption["reason"]}
    mid_cycle = (cfg.get("deep") or {}).get("mid_cycle") or {}
    if metric in mid_cycle:
        if "price" in metric:
            expected, target_unit, target_currency = "barrel", "美元/桶", "USD"
        else:
            expected, target_unit = ("ratio", "ratio") if metric in RATIO_FIELDS else (None, None)
        value, model_unit, fx_rate, model_currency = _fact_value(cfg, assumption, metric, target_unit=target_unit, expected=expected, target_currency=target_currency)
        mid_cycle[metric] = value
        return {**_mapping("assumption", assumption, f"deep.mid_cycle.{metric}", value, model_unit, model_currency, source, fx_rate), "scenario": assumption["scenario"], "reason": assumption["reason"]}
    raise AgentError("unmapped_assumption", f"假设未映射到已登记模型字段：{metric}")


def _prepare_period_roll(cfg: dict, facts: list[dict]):
    hist = (cfg.get("deep") or {}).get("hist") or {}
    hist_facts = {fact["metric"].removeprefix("deep.hist."): fact for fact in facts if fact["metric"].removeprefix("deep.hist.") in hist and fact["metric"].removeprefix("deep.hist.") not in {"year", "note"}}
    periods = {fact["period"] for fact in hist_facts.values()}
    if len(periods) > 1:
        raise AgentError("period_mismatch", "同一历史表的字段不能来自不同财期")
    if periods and next(iter(periods)) != hist.get("year"):
        required = {key for key, value in hist.items() if key not in {"year", "note"} and isinstance(value, (int, float))}
        missing = sorted(required - set(hist_facts))
        if missing:
            raise AgentError("period_mismatch", f"跨期历史更新必须完整提供 {len(required)} 个数值字段，缺少：{','.join(missing)}")
        hist["year"] = next(iter(periods))
        cfg["meta"]["report_period"] = hist["year"]
    financial_periods = {fact["period"] for fact in facts
                         if fact["metric"].removeprefix("inputs.").removesuffix(".value") not in (cfg.get("inputs") or {})
                         and fact["metric"].removeprefix("deep.hist.") not in hist}
    existing_periods = {row.get("period") for row in (cfg.get("financials") or {}).get("rows", [])}
    appended = financial_periods - existing_periods
    if len(appended) > 1:
        raise AgentError("period_mismatch", "一次财报更新只能追加一个新财期")
    if appended and not periods:
        cfg["meta"]["report_period"] = next(iter(appended))


def _initial_mappings(cfg: dict) -> list[dict]:
    """A complete initial input is itself the field-level model mapping ledger."""
    records = []
    def add(kind, metric, path, period, value, unit, currency="CNY"):
        records.append({"kind": kind, "metric": metric, "path": path, "period": period,
                        "unit": unit, "model_unit": unit, "value": value,
                        "original_value": str(value), "original_unit": unit,
                        "original_currency": currency, "model_currency": currency,
                        "fx_rate": None, "source_id": "input_config.provenance"})
    for field, target in (cfg.get("inputs") or {}).items():
        if isinstance(target, dict) and isinstance(target.get("value"), (int, float)):
            currency = _model_currency(cfg, field)
            add("initial_input", field, f"inputs.{field}.value", (target.get("provenance") or {}).get("period"), target["value"], _target_unit(field) or "number", currency)
    hist = (cfg.get("deep") or {}).get("hist") or {}
    for field, value in hist.items():
        if field not in {"year", "note"} and isinstance(value, (int, float)):
            add("initial_hist", field, f"deep.hist.{field}", hist.get("year"), value, "亿股" if "shares" in field else "亿元", _model_currency(cfg))
    years = (cfg.get("deep") or {}).get("years") or []
    for driver in (cfg.get("deep") or {}).get("drivers") or []:
        for index, value in enumerate(driver.get("base") or []):
            if index < len(years) and isinstance(value, (int, float)):
                add("initial_assumption", driver.get("key"), f"deep.drivers.{driver.get('key')}.base.{years[index]}", years[index], value, "ratio" if driver.get("unit") == "%" else driver.get("unit") or "number", _model_currency(cfg))
    financials = cfg.get("financials") or {}
    headers = financials.get("headers") or []
    for row in financials.get("rows") or []:
        for index, value in enumerate(row.get("values") or []):
            if index + 1 >= len(headers) or not isinstance(value, (int, float)):
                continue
            header = headers[index + 1]
            unit_match = re.search(r"(百万元|千元|万元|亿元|元)", str(header))
            is_ratio = index + 1 in (financials.get("pct_cols") or [])
            add("initial_financial", header, f"financials.{row.get('period')}.{header}", row.get("period"), value, "ratio" if is_ratio else unit_match.group(1) if unit_match else "亿元", _model_currency(cfg))
    return records


def apply_draft(draft: dict, request: dict) -> tuple[dict, list[dict]]:
    if request.get("kind") == "initial":
        if draft.get("gaps") or draft.get("model") == "unsupported" or not isinstance(draft.get("input_config"), dict):
            raise AgentError("needs_data", "首次研究资料或模型输入不完整；未用默认模型冒充正式成果")
        cfg = copy.deepcopy(draft["input_config"])
        model = resolve_model_type(cfg, request.get("model", "auto"))
        if model == "unsupported":
            raise AgentError("model_unsupported", "没有受支持模型，保留待补资料")
        cfg.setdefault("deep", {})["model_type"] = {"income": "dividend"}.get(model, model)
        if not cfg.get("meta") or not cfg.get("inputs") or not cfg.get("deep"):
            raise AgentError("invalid_output", "首次研究 input_config 缺少 meta、inputs 或 deep")
        if draft.get("facts") or draft.get("assumptions"):
            mappings = []
            _prepare_period_roll(cfg, draft.get("facts", []))
            for fact in draft.get("facts", []):
                mappings.append(_apply_fact(cfg, fact, _source(draft, fact["source_id"])))
            for assumption in draft.get("assumptions", []):
                mappings.append(_apply_assumption(cfg, assumption, _source(draft, assumption["source_id"])))
        else:
            mappings = _initial_mappings(cfg)
    else:
        if not isinstance(request.get("baseline"), dict):
            raise AgentError("invalid_output", "更新研究缺少已发布基线")
        if draft.get("input_config") is not None:
            raise AgentError("invalid_output", "更新研究禁止整份覆盖基线 input_config")
        cfg = copy.deepcopy(request["baseline"])
        model = resolve_model_type(cfg, request.get("model", "auto"))
        if model == "unsupported":
            raise AgentError("model_unsupported", "基线模型不受支持，需先完成模型适用性复核")
        cfg.setdefault("deep", {})["model_type"] = {"income": "dividend"}.get(model, model)
        mappings = []
        facts = draft.get("facts", [])
        _prepare_period_roll(cfg, facts)
        for fact in facts:
            mappings.append(_apply_fact(cfg, fact, _source(draft, fact["source_id"])))
        for assumption in draft.get("assumptions", []):
            mappings.append(_apply_assumption(cfg, assumption, _source(draft, assumption["source_id"])))
        if draft.get("gaps") and not mappings:
            raise AgentError("needs_data", "证据缺口未补齐且没有实际入模更新，保留待补资料")
    cfg.setdefault("deep", {}).setdefault("holding", {})["target_irr"] = float(request.get("target_return", 0.10))
    cfg["meta"]["asof"] = request.get("as_of") or cfg["meta"].get("asof")
    cfg["meta"]["unit_contract_version"] = "v2"
    return cfg, mappings
