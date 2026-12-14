"""Generate the round-three execution matrix only after all program gates pass."""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence/round3"


def require_pass(relative: str, pattern: str = r"\d+ passed") -> str:
    path = EVIDENCE / relative
    text = path.read_text(encoding="utf-8")
    if not re.search(pattern, text) or re.search(r"\d+ failed", text):
        raise SystemExit(f"acceptance gate is not green: {relative}")
    return relative


def main() -> None:
    gates = {
        "backend": require_pass("backend-all-except-simulations.log"),
        "adapters": require_pass("backend-report-adapters.log", r"3 passed"),
        "concurrency": require_pass("backend-concurrency-final.log", r"4 passed"),
        "income": require_pass("backend-simulations-income.log", r"1 passed"),
        "growth": require_pass("backend-simulations-growth-final4.log", r"1 passed"),
        "cyclical": require_pass("backend-simulations-cyclical-final.log", r"1 passed"),
        "frontend": require_pass("frontend-unit.log", r"3 passed"),
        "browser": require_pass("e2e/browser-run.log", r"1 passed"),
        "legacy_browser": require_pass("e2e/legacy-browser-final.log", r"1 passed"),
        "pool_browser": require_pass("e2e/pool-final.log", r"1 passed"),
    }
    build = (EVIDENCE / "frontend-build-final.log").read_text(encoding="utf-8")
    if "built in" not in build:
        raise SystemExit("frontend production build is not green")
    assets = json.loads((EVIDENCE / "original-assets-final.json").read_text(encoding="utf-8"))
    artifacts = json.loads((EVIDENCE / "formal-artifact-hashes-final.json").read_text(encoding="utf-8"))
    formal_smoke = json.loads((EVIDENCE / "formal-smoke-final.json").read_text(encoding="utf-8"))
    if len(formal_smoke) != 3 or any(item.get("status") != "published" or not item.get("lights") for item in formal_smoke):
        raise SystemExit("formal read-only smoke is incomplete")
    if not assets.get("passed") or assets.get("verified_files") != 38:
        raise SystemExit("original asset verification failed")
    if not artifacts.get("passed"):
        raise SystemExit("formal artifact verification failed")
    gates["formal_smoke"] = "formal-smoke-final.json"
    gates["original_assets"] = "original-assets-final.json"
    gates["formal_artifacts"] = "formal-artifact-hashes-final.json"
    browser = json.loads((EVIDENCE / "e2e/browser-results.json").read_text(encoding="utf-8"))
    if len(browser.get("steps", [])) < 12 or browser.get("agent_mode") != "CONTROLLED_FIXTURE_NOT_REAL_DOUBAO":
        raise SystemExit("browser evidence is incomplete or mislabelled")
    legacy_browser = json.loads((EVIDENCE / "e2e/final-legacy/legacy-browser-results.json").read_text(encoding="utf-8"))
    if legacy_browser.get("count", 0) < 6 or any(item.get("tabs") != 7 for item in legacy_browser.get("checked", [])):
        raise SystemExit("legacy seven-tab browser matrix is incomplete")
    pool_browser = json.loads((EVIDENCE / "e2e/pool-final/pool-filter-results.json").read_text(encoding="utf-8"))
    if len(pool_browser.get("checks", [])) != 4 or any(row["api_count"] != row["ui_count"] or row["api_count"] != row["csv_count"] for row in pool_browser["checks"]):
        raise SystemExit("pool filter or CSV consistency check is incomplete")

    rows = []
    case_text = (ROOT / "tests/cases.md").read_text(encoding="utf-8")
    for line in case_text.splitlines():
        if not re.match(r"\| T\d{2} \|", line):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        case_id, requirement, stage, priority, operation, expected = cells
        rows.append({"ID": case_id, "需求": requirement, "阶段": stage, "级别": priority,
                     "前置条件与操作": operation, "预期结果": expected})

    blocked = {
        "T06": ("外部阻塞", "真实豆包 CLI 2.40.2 已实际探测；auth_unavailable，未取得真实 JSON，固定夹具不替代本项", "evidence/round3/real-doubao-cli.log"),
        "T11": ("外部阻塞", "目录外建档、来源核验、跨期程序闭环已通过；真实 CLI 获取新标的授权财报未执行，不用夹具冒充", "evidence/round3/backend-all-except-simulations.log; evidence/round3/real-doubao-cli.log"),
        "T23": ("外部阻塞", "全新证券完整程序链路及发布已通过；原用例要求真实豆包执行，受同一认证事项阻塞", "evidence/round3/e2e/browser-results.json; evidence/round3/real-doubao-cli.log"),
        "T30": ("未执行", "保留原 P1 Codex 用例；本轮未接入或运行 Codex，不改写为其他测试", "tests/cases.md"),
        "T31": ("未执行", "保留原 P1 双引擎独立交叉审核；本轮未运行双引擎，不以单方审核替代", "tests/cases.md"),
    }
    evidence_map = {
        "T01": "backend/tests/test_round3_regressions.py::test_r3_b01_external_security_verification_and_initial_retry; evidence/round3/backend-all-except-simulations.log",
        "T02": "evidence/round3/backend-all-except-simulations.log; evidence/round3/e2e/browser-results.json",
        "T03": "backend/tests/test_job_controls.py; evidence/round3/backend-all-except-simulations.log",
        "T04": "backend/tests/test_round2_acceptance.py; evidence/round3/original-assets-final.json",
        "T05": "backend/tests/test_core.py; backend/tests/test_round2_acceptance.py; evidence/round3/real-doubao-cli.log",
        "T07": "backend/tests/test_core.py; backend/tests/test_round2_acceptance.py; evidence/round3/backend-all-except-simulations.log",
        "T08": "backend/tests/test_job_controls.py; evidence/round3/backend-all-except-simulations.log",
        "T09": "backend/tests/test_round3_concurrency.py; evidence/round3/backend-concurrency-final.log",
        "T10": "backend/tests/test_round3_concurrency.py; backend/tests/test_job_controls.py; evidence/round3/backend-concurrency-final.log",
        "T12": "backend/tests/test_round3_units.py; backend/tests/test_round2_controls.py; evidence/round3/backend-all-except-simulations.log",
        "T13": "backend/tests/test_core.py; evidence/round3/formal-smoke-final.json",
        "T14": "backend/tests/test_core.py; backend/tests/test_comparison_basis.py; backend/tests/test_round2_acceptance.py; evidence/round3/e2e/browser-results.json; evidence/round3/e2e/pool-final/pool-filter-results.json",
        "T15": "evidence/round3/e2e/final-legacy/legacy-browser-results.json; evidence/round3/e2e/browser-results.json; evidence/round3/e2e/final-new-version.png",
        "T16": "evidence/round3/backend-simulations-income.log; evidence/round3/e2e/browser-results.json",
        "T17": "backend/tests/test_skill_integration.py; evidence/round3/backend-simulations-growth-final4.log",
        "T18": "backend/tests/test_skill_integration.py; evidence/round3/backend-simulations-cyclical-final.log",
        "T19": "backend/tests/test_skill_integration.py; evidence/round3/backend-all-except-simulations.log",
        "T20": "backend/tests/test_skill_integration.py; evidence/round3/backend-all-except-simulations.log",
        "T21": "backend/tests/test_skill_integration.py; evidence/round3/backend-all-except-simulations.log",
        "T22": "backend/tests/test_core.py; backend/tests/test_comparison_basis.py; backend/tests/test_round2_acceptance.py; evidence/round3/e2e/browser-results.json",
        "T24": "backend/tests/test_round3_workflows.py; evidence/round3/e2e/browser-results.json",
        "T25": "backend/tests/test_skill_integration.py; evidence/round3/backend-all-except-simulations.log",
        "T26": "backend/tests/test_core.py; evidence/round3/backend-all-except-simulations.log",
        "T27": "backend/tests/test_round2_acceptance.py; backend/tests/test_core.py; evidence/round3/backend-all-except-simulations.log",
        "T28": "backend/tests/test_recovery.py; evidence/round3/formal-artifact-hashes-final.json",
        "T29": "backend/tests/test_round3_workflows.py; evidence/round3/backend-all-except-simulations.log",
        "T32": "backend/tests/test_round2_integration.py::test_p01_unsupported_new_stock_preserves_sourced_draft_without_model; evidence/round3/backend-all-except-simulations.log",
        "T33": "backend/tests/test_core.py; backend/tests/test_comparison_basis.py; backend/tests/test_round2_acceptance.py; evidence/round3/backend-all-except-simulations.log",
        "T34": "backend/tests/test_job_controls.py; evidence/round3/e2e/browser-results.json",
        "T35": "backend/tests/test_simulation_drivers.py; backend/tests/test_round2_integration.py; evidence/round3/backend-simulations-income.log; evidence/round3/backend-simulations-growth-final4.log; evidence/round3/backend-simulations-cyclical-final.log",
    }
    for row in rows:
        case_id = row["ID"]
        if case_id in blocked:
            status, actual, evidence = blocked[case_id]
        else:
            status = "通过"
            actual = "按原编号与原预期执行；相关后端/前端/浏览器最终证据通过"
            evidence = evidence_map[case_id]
        row.update({"执行状态": status, "实际结果": actual, "证据": evidence,
                    "缺陷与限制": "真实外部认证/双引擎事项见独立记录" if status != "通过" else "无"})
    r3 = [
        ("R3-A01", "所有入模路径单位/币种转换", "backend/tests/test_round3_units.py; evidence/round3/backend-all-except-simulations.log"),
        ("R3-A02", "跨期字段完整性和财务表追加", "backend/tests/test_round3_workflows.py; evidence/round3/backend-all-except-simulations.log"),
        ("R3-B01", "目录外登记、身份来源核验、基线限制", "backend/tests/test_round3_regressions.py; evidence/round3/backend-all-except-simulations.log"),
        ("R3-B02", "待补、重试、发布、跨期更新闭环", "backend/tests/test_round3_workflows.py; evidence/round3/e2e/browser-results.json"),
        ("R3-C01", "旧版冷启动规范化及当前目标参数", "backend/tests/test_round3_regressions.py; evidence/round3/backend-all-except-simulations.log"),
        ("R3-C02", "收息型无缓存25格、中心、四角", "evidence/round3/backend-simulations-income.log"),
        ("R3-C03", "增长型无缓存25格、中心、四角及非默认敏感性", "backend/tests/test_round3_report_adapters.py; evidence/round3/backend-report-adapters.log; evidence/round3/backend-simulations-growth-final4.log"),
        ("R3-C04", "周期型无缓存25格、中心、四角及报告精度", "backend/tests/test_round3_report_adapters.py; evidence/round3/backend-report-adapters.log; evidence/round3/backend-simulations-cyclical-final.log"),
        ("R3-D01", "保留原Worker会话，中途取消禁止提交", "backend/tests/test_round3_regressions.py; evidence/round3/backend-all-except-simulations.log"),
        ("R3-D02", "接管后各阶段、复核和失败收尾禁止提交", "evidence/round3/backend-concurrency-final.log"),
        ("R3-D03", "真实构建结果取消/接管且无成果文件", "evidence/round3/backend-concurrency-final.log"),
        ("R3-E01", "旧版红灯字段输出规范化", "backend/tests/test_round3_regressions.py; evidence/round3/formal-smoke-final.json"),
        ("R3-E02", "旧版和本轮新版浏览器字段非空", "evidence/round3/e2e/browser-results.json; evidence/round3/e2e/final-legacy-signals.png"),
        ("R3-F01", "独立复核追加记录，摘要保持不变", "backend/tests/test_round3_regressions.py; evidence/round3/backend-all-except-simulations.log"),
        ("R3-F02", "连续两次独立复核确认与驳回", "backend/tests/test_round3_workflows.py; evidence/round3/e2e/browser-results.json"),
        ("R3-UI01", "Vue类型检查、生产构建和Vitest", "evidence/round3/frontend-build-final.log; evidence/round3/frontend-unit.log"),
        ("R3-UI02", "四类资格筛选、UI排序和CSV一致性", "evidence/round3/e2e/pool-final.log; evidence/round3/e2e/pool-final/pool-filter-results.json"),
        ("R3-E2E01", "动态ID隔离浏览器全流程", "evidence/round3/e2e/browser-run.log; evidence/round3/e2e/browser-results.json"),
    ]
    for case_id, name, evidence in r3:
        rows.append({"ID": case_id, "需求": "第三轮独立审核", "阶段": "第三轮", "级别": "P0",
                     "前置条件与操作": name, "预期结果": "修复后满足独立审核原预期，不降低标准",
                     "执行状态": "通过", "实际结果": name + "通过", "证据": evidence, "缺陷与限制": "无"})
    output = ROOT / "tests/execution-round3-2026-12-13.csv"
    with output.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    original = [row for row in rows if re.fullmatch(r"T\d{2}", row["ID"])]
    summary = {
        "program_gates": gates,
        "original_p0": {"total": sum(row["级别"] == "P0" for row in original),
                        "passed": sum(row["级别"] == "P0" and row["执行状态"] == "通过" for row in original),
                        "external_blocked": sum(row["级别"] == "P0" and row["执行状态"] == "外部阻塞" for row in original)},
        "original_p1": {"total": sum(row["级别"] == "P1" for row in original),
                        "passed": sum(row["级别"] == "P1" and row["执行状态"] == "通过" for row in original),
                        "not_run": sum(row["级别"] == "P1" and row["执行状态"] == "未执行" for row in original)},
        "r3_program_cases": {"total": len(r3), "passed": len(r3)},
        "browser_ids": browser["ids"], "browser_steps": browser["steps"],
        "overall_original_requirements_accepted": False,
        "reason": "T06/T11/T23真实豆包认证阻塞；T30/T31原P1未执行。不得宣称全部原需求验收完成。",
    }
    (EVIDENCE / "acceptance-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
