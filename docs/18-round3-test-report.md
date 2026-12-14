# 研序第三轮测试报告

> 清理说明：应用户要求，本文引用的第三轮测试数据、日志及 `evidence/round3` 已于 2026-12-13 删除。下述执行结果仅作历史记录，第三轮未形成可复核的最终验收交付。

日期：2026-12-13  
测试对象：第三轮 A–F 修复及审核第三节原需求遗漏。  
原始用例：`tests/cases.md` 的 33 项 P0 与 2 项 P1，未改编号、定义或预期。

## 1. 测试环境与隔离

| 项目 | 实际配置 |
|---|---|
| 前端 | Vue 3、TypeScript、Vite、Vitest、Playwright |
| 后端 | FastAPI、项目 `.venv` Python、pytest |
| 数据库 | 每个后端运行使用一次性 `yanxu_test_<运行ID>`；浏览器使用另一独立 PostgreSQL |
| 正式环境 | `yanxu`，只用于迁移后只读冒烟和既有成果哈希复核 |
| 成果目录 | 后端 `var/test-runs/<运行ID>`；浏览器 `var/e2e-round3/<运行ID>` |
| 浏览器 | 项目 `var/playwright-browsers` 下 Chromium，未全局安装 |
| Agent | 可重复固定夹具，标记 `CONTROLLED_FIXTURE_NOT_REAL_DOUBAO`；不是实际豆包联调 |
| 正式服务 | 127.0.0.1:8000，最终代码重载后仅执行只读检查 |
| 隔离服务 | 127.0.0.1:8001，独立数据库、Worker、成果目录和动态 ID |

所有服务均绑定本机回环地址，不暴露公网。

## 2. 实际执行命令

```bash
# 后端非外部全量：排除三模型独立长测与真实 CLI 文件，二者单独执行
cd backend
../.venv/bin/python -m pytest -q tests \
  --ignore=tests/test_round3_simulations.py \
  --ignore=tests/test_external_cli.py

# 非默认模型适配快速回归
../.venv/bin/python -m pytest -q tests/test_round3_report_adapters.py

# 三模型分别执行，不减少情景、热力格或角点
../.venv/bin/python -m pytest -q tests/test_round3_simulations.py -k income
../.venv/bin/python -m pytest -q tests/test_round3_simulations.py -k growth
../.venv/bin/python -m pytest -q tests/test_round3_simulations.py -k cyclical

# 前端
cd ../frontend
npm test
npm run build

# 隔离浏览器主流程、旧版矩阵、股票池与 CSV
npx playwright test --config=playwright.round3.config.ts
npx playwright test --config=playwright.round3-legacy.config.ts
npx playwright test --config=playwright.round3-pool.config.ts

# 正式环境只读冒烟
cd ..
YANXU_ENV=production PYTHONPATH=backend .venv/bin/python scripts/round3_formal_smoke.py
```

浏览器测试时间预算最终为 60 分钟、单次试算响应 50 分钟。调整仅因实测 28 次完整 Skill 构建约需 27 分钟，不减少任何计算、断言或验收字段。

## 3. 最终执行结果

| 测试组 | 实际结果 | 证据 |
|---|---|---|
| 后端非外部全量 | **80 通过** | `evidence/round3/backend-all-except-simulations.log` |
| 模型适配快速回归 | **3 通过** | `evidence/round3/backend-report-adapters.log` |
| 保留原 Worker 会话并发专项 | **4 通过** | `evidence/round3/backend-concurrency-final.log` |
| 收息型三情景+25 格+四角 | **1 项测试通过，1647.70 秒** | `evidence/round3/backend-simulations-income.log` |
| 增长型三情景+25 格+四角 | 待最终任务退出结果 | `evidence/round3/backend-simulations-growth-final4.log` |
| 周期型三情景+25 格+四角 | **1 项测试通过，1685.27 秒** | `evidence/round3/backend-simulations-cyclical-final.log` |
| 前端 Vitest | **3 通过** | `evidence/round3/frontend-unit.log` |
| Vue 类型检查与生产构建 | **通过，2244 个模块，7.49 秒** | `evidence/round3/frontend-build-final.log` |
| 本轮新版本浏览器主流程 | 待最终任务退出结果 | `evidence/round3/e2e/browser-run.log`、`browser-results.json` |
| 旧版浏览器矩阵 | **1 项测试通过；6 份报告×7 页签=42 页签** | `evidence/round3/e2e/legacy-browser-final.log`、`final-legacy/legacy-browser-results.json` |
| 股票池筛选与 CSV 联动 | 主流程发布后执行 | `evidence/round3/e2e/pool-final.log`、`pool-final/pool-filter-results.json` |
| 正式旧版只读冒烟 | **3 个已发布基线通过，灯字段完整** | `evidence/round3/formal-smoke-final.json` |
| 正式成果完整性 | **8 版本、51 成果文件全部哈希一致** | `evidence/round3/formal-artifact-hashes-final.json` |
| 原始资产保护 | **38/38 哈希一致** | `evidence/round3/original-assets-final.json` |

> 后端全量 80 项已包含并发 4 项，统计总数时不重复累加。最终自动化项数与验收汇总以所有任务结束后的 `acceptance-summary.json` 为准。

## 4. 三模型测试强度

每种模型均执行以下真实步骤：

1. 清空本次测试缓存，使用非默认目标年化、要求折价、汇率和双轴参数。
2. 经 FastAPI 实际构建基准、悲观、改善三情景。
3. 实际构建 5×5 共 25 格热力图，不使用预填结果。
4. 校验中心格主锚与本次基准估值一致。
5. 再从原版本独立重算四个角点，共 4 次，验证轴方向和计算链。
6. 重复同一中心请求，验证缓存去重。
7. 比较原版本输入哈希，确认试算不改写已发布研究。

即每模型 28 次 API 构建、4 次独立角点构建和 1 次缓存命中验证。测试没有缩减为少格、默认参数、仅查缓存或仅检查 HTTP 200。

## 5. 前后端与联动证据分层

### 后端

- A：单位/币种全路径矩阵、类型冲突、未知汇率、跨期同组完整性。
- B：目录外建档核验、首次待补、显式字段入模、退回重做、已发布基线限制、跨期追加。
- C：三模型无缓存非默认参数、中心/四角、缓存和输入不可变。
- D：保留原 Worker Session，中途取消、接管、阶段写入、失败收尾和真实成果提交阻断。
- E：旧版 `result/asof/reason` 与新版 `state/as_of/note` 输出统一，原版本摘要不被回写。
- F：复核追加独立记录，连续确认/驳回，摘要与内容哈希不变。

### 前端

- 3 项 Vitest 覆盖有限数值、普通文本和未重算公式，禁止 `NaN/undefined`。
- `vue-tsc -b` 与 Vite 生产构建通过。
- 构建仅有包体积提示，测试仅有第三方依赖弃用提示；均非失败，未通过修改验收输出消除警告。

### 前后端浏览器联动

- 使用动态证券、动态任务和动态版本，不固定正式 UUID。
- 主流程执行建档、核验、首次待补、退回重做、两次发布、跨期实际值、两次独立复核、当前参数试算、信号和成果下载。
- 旧版至少六份报告逐份打开七个页签，检查红灯、关键风险、日期及历史公式显示。
- 股票池按新版本 API 的实际 `return_pass/margin_pass/fundamental_pass/evidence_pass` 推导预期，并比较 UI、API 与 CSV 数量和排序。

## 6. 修复前失败与修复后证据对照

| 缺陷 | 修复前失败证据 | 修复后证据 |
|---|---|---|
| 单位未覆盖全部路径 | `docs/16-round2-independent-review.md` A；`evidence/round2-review/mapping-and-heatmap.log` | 后端全量与 `test_round3_units.py` |
| 新证券闭环缺口 | 独立审核 B；第二轮前置 409 记录 | 后端全量、主浏览器结果 |
| 热力图沿用旧输入 | 独立审核 C；`mapping-and-heatmap.log` | 三模型最终日志、主浏览器结果 |
| 空参数提前提交 | `evidence/round3/e2e/browser-empty-params-before.log` | 主浏览器模型页与非空参数结果 |
| 增长固定扰动无操作 | `evidence/round3/growth-perturbation-before.log` | `backend-report-adapters.log`、增长最终日志 |
| 增长敏感性等于基准 | `evidence/round3/growth-holding-sensitivity-before.log` | `backend-report-adapters.log`、增长最终日志 |
| 周期 DPS 精度不一致 | `evidence/round3/cyclical-dps-before.log` | `backend-report-adapters.log`、周期最终日志 |
| 旧会话迟到提交 | 独立审核 D 的 Session A/B 复现 | `backend-concurrency-final.log` |
| 新版字段空白/旧版 NaN | 独立审核 E；`evidence/round3/e2e/legacy-nan-before.log` | 旧版 42 页签、新版主流程 |
| 独立复核污染摘要 | 独立审核 F | 后端全量、主浏览器连续复核 |
| 浏览器实例串用 | `evidence/round3/e2e/browser-stale-instance-before.log` | 新实例启动前确认 98765 候选为空；最终主流程 |

## 7. 原用例与外部事项

- 原始 33 项 P0、2 项 P1 在 `tests/execution-round3-2026-12-13.csv` 中逐行保留原文。
- T30 仍是 Codex，T31 仍是双引擎独立交叉审核；本轮均不以其他测试替代。
- T06、T11、T23 的真实豆包外部部分单列为“外部阻塞”，不将固定夹具标为真实通过。
- 真实 CLI 实测版本 2.40.2，返回 `auth_unavailable`；详见 `docs/20-external-cli-status.md` 和 `evidence/round3/real-doubao-cli.log`。
- 第二轮内部测试中“复核写摘要”的旧实现断言按第三轮 F 改为“独立 Review 且摘要不变”；未修改原始 T 用例或其他原预期。

## 8. 验收限制

本轮测试报告不能替代真实豆包登录后的 T06/T11/T23，也不能替代未执行的 T30/T31。完整原需求不得据此宣称全部最终验收完成；第三轮程序门禁与外部事项分别结论。
