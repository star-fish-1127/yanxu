#!/usr/bin/env python3
"""Generate the phase-one execution CSV and evidence manifest from real receipts."""
import csv
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUN = "phase1-20261213-r1"
EVIDENCE = ROOT / "evidence" / RUN


def text(name):
    return (EVIDENCE / name).read_text(encoding="utf-8", errors="replace")


def passed_log(name, count=None):
    value = text(name)
    matches = [int(value) for value in re.findall(r"(\d+) passed", value)]
    failures = re.search(r"[1-9]\d* (?:failed|errors?)\b", value)
    return bool(matches and (count is None or count in matches) and not failures)


def json_file(relative):
    return json.loads((EVIDENCE / relative).read_text(encoding="utf-8"))


asset_expected = json.loads((ROOT / "evidence/baseline/original-assets.sha256.json").read_text(encoding="utf-8"))
asset_errors = []
for relative, expected_hash in asset_expected.items():
    actual_hash = hashlib.sha256((ROOT.parent / relative).read_bytes()).hexdigest()
    if actual_hash != expected_hash:
        asset_errors.append({"path": relative, "expected": expected_hash, "actual": actual_hash})
asset_result = {"checked": len(asset_expected), "errors": asset_errors, "passed": not asset_errors}
(EVIDENCE / "original-assets.log").write_text(json.dumps(asset_result, ensure_ascii=False, indent=2), encoding="utf-8")


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


required = {
    "A01": (EVIDENCE / "a01-migration.json").exists() and json_file("a01-migration.json")["passed"],
    "controls": passed_log("phase1-controls.log", 19),
    "target_xirr": passed_log("a06-target-xirr.log", 2),
    "matrix": passed_log("a06-three-model-matrix.log", 3),
    "backend": passed_log("backend-regression.log"),
    "frontend_unit": passed_log("frontend-unit.log", 3),
    "frontend_build": "✓ built" in text("frontend-build.log") and "error TS" not in text("frontend-build.log"),
    "browser": passed_log("a08-browser.log", 1),
    "restart": (EVIDENCE / "e2e/restart-post.json").exists() and json_file("e2e/restart-post.json").get("restart_preserved") is True,
    "legacy": (EVIDENCE / "e2e/legacy-browser-results.json").exists() and json_file("e2e/legacy-browser-results.json").get("risk_visible") is True,
    "assets": json_file("original-assets.log").get("passed") is True,
    "formal_unchanged": re.search(r"20261213_0003\s+\|\s+18\s+\|\s+8\s+\|\s+8\s+\|\s+51\s+\|\s+52\s+\|\s+8\s+\|\s+11", text("baseline-after.log")) is not None,
}
missing = [name for name, ok in required.items() if not ok]
if missing:
    raise SystemExit(f"required phase-one evidence is incomplete: {', '.join(missing)}")

browser = json_file("e2e/browser-results.json")
restart = json_file("e2e/restart-post.json")
new_cases = {
    "P1-A01": ("通过", "空库/0003副本同构升级、回退、二次升级、恢复和38项原件哈希均通过", "a01-migration.json;a01-migration-result.log;original-assets.log"),
    "P1-A02": ("通过", "保利V2发布价26.40保持，24.00快照约13.50%；正式研究/预测/估值/持有/成果/AI增量为0", "a02-snapshot.log;phase1-controls.log;e2e/browser-results.json"),
    "P1-A03": ("通过", "同键异参409、内容/并发去重、重复确认幂等、反向冲突及新旧数值排序通过", "phase1-controls.log"),
    "P1-A04": ("通过", "真实双PG会话发布/确认互斥；迟到、同时点冲突及跨证券报价均被阻断", "phase1-controls.log"),
    "P1-A05": ("通过", "完整正例及现金流/汇率/规则/主锚/退出日/跨日/证据/来源矩阵通过", "phase1-controls.log"),
    "P1-A06": ("通过", "收息/成长/周期无缓存三情景5×5与中心四角3项通过；12%/15%目标XIRR 2项通过", "a06-three-model-matrix.log;a06-target-xirr.log"),
    "P1-A07": ("通过", "取消/接管/驳回/提交失败回归通过；真实进程重启保留待确认记录且无迟到生效", "phase1-controls.log;e2e/restart-pre.json;e2e/restart-post.json"),
    "P1-A08": ("通过", f"真实浏览器{len(browser['steps'])}个主流程检查点通过，含确认/驳回/CSV/下载/非默认请求/热力图/版本切换；旧版未知门槛另测通过", "a08-browser.log;e2e/browser-results.json;e2e/legacy-browser-results.json;e2e/pool-export.csv"),
    "P1-A09": ("通过", "关闭读写、真实重启、重新开启和记录保留通过；只选择原有效快照", "phase1-controls.log;e2e/restart-pre.json;e2e/restart-post.json"),
}
source_rows = list(csv.DictReader((ROOT / "tests/execution.csv").open(encoding="utf-8-sig")))
now = datetime.now().astimezone().isoformat(timespec="seconds")
environment = "隔离PostgreSQL/Alembic 0004；Vue3+FastAPI；REAL_SKILL_NO_AI_NO_FIXTURE"
backend_evidence = "backend-regression.log;frontend-unit.log;frontend-build.log"
output_rows = []
for row in source_rows:
    case = row["用例"]
    row.update({"环境与版本": environment, "执行时间": now, "复测": RUN, "执行人": "MainAgent"})
    if case in {"T06", "T11", "T23"}:
        row.update({"状态": "外部阻塞", "实际结果": "程序回归通过；真实豆包CLI认证/真实外部研究未通过，不以夹具替代", "证据路径": "docs/20-external-cli-status.md;backend-regression.log", "缺陷号": "EXTERNAL-CLI"})
    elif case in {"T30", "T31"}:
        row.update({"状态": "未执行", "实际结果": "原P1第二引擎事项，不属于本期A0-A3范围；原预期保持不变", "证据路径": "tests/cases.md", "缺陷号": "SECOND-ENGINE-OUT-OF-SCOPE"})
    elif case == "T15":
        row.update({"状态": "部分通过", "实际结果": "后端字段契约回归及旧版缺字段浏览器通过；六份报告完整浏览器矩阵未在本期重跑", "证据路径": f"{backend_evidence};e2e/legacy-browser-results.json", "缺陷号": "LEGACY-E2E-NOT-FULL"})
    else:
        evidence = backend_evidence
        if case in {"T04", "T28", "T29"}: evidence += ";a01-migration.json;original-assets.log;e2e/restart-post.json"
        if case in {"T09", "T10", "T24", "T34"}: evidence += ";phase1-controls.log;e2e/restart-post.json"
        if case in {"T16", "T17", "T18", "T19", "T35"}: evidence += ";a06-three-model-matrix.log;a06-target-xirr.log"
        if case in {"T14", "T26"}: evidence += ";e2e/browser-results.json"
        row.update({"状态": "通过", "实际结果": "本期受影响自动化回归通过，原测试编号和预期未改", "证据路径": evidence, "缺陷号": ""})
    output_rows.append(row)

for case, (status, actual, evidence) in new_cases.items():
    output_rows.append({"用例": case, "需求": "第一期A0-A3", "阶段": "第一期", "优先级": "P0（本期）",
        "操作": "按docs/22-phase1-doubao-prompt.md第三节逐项验收", "预期": "保持22号指令中该编号的原验收门槛",
        "状态": status, "环境与版本": environment, "执行时间": now, "实际结果": actual,
        "证据路径": evidence, "缺陷号": "", "复测": RUN, "执行人": "MainAgent"})
fields = ["用例", "需求", "阶段", "优先级", "操作", "预期", "状态", "环境与版本", "执行时间", "实际结果", "证据路径", "缺陷号", "复测", "执行人"]
output = ROOT / "tests/execution-phase1-2026-12-13.csv"
with output.open("w", encoding="utf-8-sig", newline="") as stream:
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    writer.writerows(output_rows)

manifest_files = [ROOT / "docs/23-phase1-remediation.md", ROOT / "docs/24-phase1-test-report.md",
    ROOT / "docs/25-phase1-acceptance.md", ROOT / "docs/09-operations.md", ROOT / "docs/20-external-cli-status.md", output]
manifest_files.extend(path for path in EVIDENCE.rglob("*") if path.is_file())
manifest = {"run_id": RUN, "generated_at": now, "formal_write": False,
    "files": [{"path": str(path.relative_to(ROOT)), "size": path.stat().st_size, "sha256": sha256(path)}
              for path in sorted(set(manifest_files))]}
(EVIDENCE / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({"execution_csv": str(output), "rows": len(output_rows), "new_cases": new_cases,
                  "manifest_files": len(manifest["files"])}, ensure_ascii=False, indent=2))
