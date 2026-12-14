import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
passed = {"T01","T02","T03","T04","T05","T08","T09","T10","T13","T15","T20","T21","T22","T25","T26","T35"}
blocked = {
    "T06":"项目 CLI 2.40.2 安装诊断通过，但官方认证和安全存储未完成，真实 Agent 退出码 1。",
    "T11":"既有真实来源已归档；新增财报证据获取受 Agent 登录阻塞，未把旧资料冒充新证据。",
    "T23":"安装诊断通过；最小真实 Agent 任务因 auth_unavailable 失败。",
    "T24":"真实价格刷新成功；财报更新任务真实失败并分类 auth_required，无新版本。",
    "T32":"已用独立输入发起真实新标的任务，认证失败，无草稿、版本或报告。",
}
partial = {
    "T07":"已覆盖 schema/异常输入，未完成全部注入、越权和非法路径矩阵。",
    "T12":"金额、小数和日期实现已覆盖部分路径，未完成原表全部单位与币种矩阵。",
    "T14":"演示隔离、信号灯、筛选和 CSV 已通过；过期/持有期/行情状态组合未完整执行。",
    "T16":"保利三情景、5×5 热力图、中心格及非正盈利通过；未穷举全部驱动组。",
    "T17":"网易净现金 100%/80% 的真实锚值通过；增长率和退出方法组合未完整执行。",
    "T18":"油价 20/15 退出值不变和最高买入价不升通过；煤价/销量/成本组合未完整执行。",
    "T19":"非正正常化盈利得到 null 主锚；不适用行业完整新研究链仍受 Agent 阻塞。",
    "T27":"CSRF/Origin 基础测试通过，未执行完整 Prompt/路径注入和跨域矩阵。",
    "T28":"过期租约恢复和独立备份恢复通过，未执行数据库不可用故障注入。",
    "T29":"既有备份恢复通过，未从全新空环境执行安装及独立创建备份。",
    "T30":"Codex 为交接 P1 范围，本轮未启用、未测试。",
    "T31":"双引擎独立复核为交接 P1 范围，本轮未启用、未测试。",
    "T33":"同基准 V1/V2 比较通过；不同目标收益率、不同公司和信号重算整例未完成。",
    "T34":"双重复核仅一次落库通过；驳回后完整重做链未执行。",
}
evidence = {
    "T04":"evidence/tests/original-assets-final.json；migration-test.txt；真实导入 7 版本且幂等",
    "T05":"evidence/tests/backend.txt::test_t05；scripts/doubao.sh --version = 2.40.2",
    "T06":"evidence/tests/external-cli.txt；var/test/external-probe/logs",
    "T09":"evidence/tests/backend.txt::test_job_controls；真实 sleep 取消/超时证据",
    "T13":"evidence/e2e/junit.xml；研究七页签与真实 Word 下载",
    "T15":"evidence/e2e/junit.xml；六份研究七页签检查",
    "T16":"evidence/tests/specialist-simulations.json；evidence/e2e/junit.xml",
    "T17":"evidence/tests/specialist-simulations.json::netease",
    "T18":"evidence/tests/specialist-simulations.json::cnooc",
    "T20":"evidence/tests/backend.txt::test_t20；估值实验室 E2E",
    "T21":"V2 版本 validation_records 与 verify_holding 原始输出",
    "T22":"evidence/tests/backend.txt::test_t11_xirr_and_actuals",
    "T23":"evidence/tests/external-cli.txt；agent.execution.json",
    "T24":"任务 18ca4843 / ced25cbf / c5235a71；V2 157b23f4",
    "T25":"evidence/tests/backend.txt::test_review_controls",
    "T32":"evidence/tests/external-cli.txt；真实失败任务事件",
}
with (ROOT / "tests/execution.csv").open(encoding="utf-8-sig", newline="") as f:
    rows = list(csv.DictReader(f))
    fields = rows[0].keys()
for row in rows:
    case = row["用例"]
    row["环境与版本"] = "macOS arm64；Python 3.14；Node 20；PostgreSQL 14；CLI 2.40.2"
    row["执行时间"] = "2026-12-13"
    row["执行人"] = "豆包（本地实际执行）"
    row["证据路径"] = evidence.get(case, "evidence/tests/backend.txt；evidence/e2e/junit.xml；docs/10-test-report.md")
    if case in passed:
        row["状态"] = "通过"
        row["实际结果"] = "原用例要求已执行，对应断言和证据通过。"
        row["缺陷号"] = ""
        row["复测"] = "通过"
    elif case in blocked:
        row["状态"] = "阻塞"
        row["实际结果"] = blocked[case]
        row["缺陷号"] = "B001"
        row["复测"] = "完成项目内官方豆包登录和安全存储授权后复测。"
    else:
        row["状态"] = "未执行"
        row["实际结果"] = partial.get(case, "本轮未完整执行。")
        row["缺陷号"] = ""
        row["复测"] = "按原用例步骤补齐剩余矩阵；P1 项需明确排期。"
out = ROOT / "tests/execution-2026-12-13.csv"
with out.open("w", encoding="utf-8-sig", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
print(out)
print({status: sum(row["状态"] == status for row in rows) for status in ("通过", "阻塞", "未执行")})
