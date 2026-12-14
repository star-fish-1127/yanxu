# 研序系统第一期测试报告

运行 ID：`phase1-20261213-r1`  
架构：Vue 3 + FastAPI + PostgreSQL；迁移目标 `20261213_0004`  
测试边界：独立数据库、独立成果目录、项目内 `.venv` / Node / Playwright；正式库只读。

> 本报告按实际日志更新。测试进程存在、接口仅返回 200、单个测试点输出或截图均不单独构成通过。

## 1. 执行环境与证据规则

- 正式库 `yanxu` 未执行 0004 升级；隔离库从正式 0003 只读导出副本建立。
- 快照和试算浏览器服务标记 `REAL_SKILL_NO_AI_NO_FIXTURE`，调用原港股 Skill 工作簿与现金流计算，不调用 AI、不使用研究结果夹具。
- 旧版缺字段兼容另用明确标记 `CONTROLLED_LEGACY_CONTRACT_FIXTURE_NOT_RESEARCH` 的隔离契约夹具，只验证前端字段，不冒充真实研究。
- 原 `tests/cases.md` 的 T01–T29、T32–T35 共 33 项 P0 与 T30/T31 两项 P1 编号和预期未改；本期新增使用 P1-A01–P1-A09。
- 历史失败、停滞和超时日志均保留。最终执行表由 `scripts/phase1_execution_report.py` 检查必需证据后生成，缺项会拒绝出表。

## 2. 自动化回归汇总

| 测试组 | 实际命令/入口 | 结果 | 证据 |
|---|---|---:|---|
| 迁移、回退与恢复 | `.venv/bin/python scripts/phase1_migration_acceptance.py` | 通过 | `a01-migration.json`、`a01-migration-result.log` |
| 快照控制、并发、有效性和灰度 | `pytest tests/test_phase1_snapshots.py -k 'p1_a02 or p1_a03 or p1_a04 or p1_a05 or p1_a07 or p1_a09 or legacy_gate'` | **19 passed, 3 deselected** | `phase1-controls.log` |
| 其余受影响后端回归 | `.venv/bin/python scripts/phase1_backend_regression.py` | **14 个文件，83 passed，0 失败** | `backend-regression.log`、`backend-test_*.log` |
| 12% / 15% 目标 XIRR 对账 | `test_p1_a06_target_return_reaches_original_xirr_model` | **2 passed** | `a06-target-xirr.log` |
| 三模型无缓存全矩阵 | `.venv/bin/python scripts/phase1_matrix_regression.py` | **3 passed；每模型 32 次真实计算** | `a06-three-model-matrix.log`、`a06-{income,cyclical,growth}.log` |
| 前端单元测试 | `npm run test -- --reporter=verbose` | **3 passed** | `frontend-unit.log` |
| 类型检查与生产构建 | `npm run build` | 通过；既有 chunk 体积警告 | `frontend-build.log` |
| 主真实浏览器 | `playwright.phase1.config.ts` | **1 passed（22.2 分钟），10 个检查点** | `a08-browser.log`、`e2e/browser-results.json` |
| 旧版缺字段浏览器 | `playwright.phase1-legacy.config.ts`，独立 8002 服务 | **1 passed** | `legacy-browser.log`、`e2e/legacy-browser-results.json` |
| 真实停止/重启前后 | `playwright.phase1-restart.config.ts`，独立 8003 服务 | **pre/post 各 1 passed** | `restart-pre.log`、`restart-post.log`、`e2e/restart-*.json` |

后端 83 项与快照控制 19 项使用不同测试进程和数据库；目标 XIRR、三模型矩阵及浏览器另计，不能把原需求编号数量与 pytest 测试函数数量混为一谈。

## 3. A01–A09 逐项结果

| 用例 | 实际结果 | 状态 | 可复核证据 |
|---|---|---|---|
| A01 | 空库与 0003 副本升级后的 19 张业务表及列结构一致；0004→0003 回退、二次升级、备份恢复均通过。副本原有 8 versions、287 forecasts、48 valuations、24 holdings、51 artifacts、52 sources、8 quotes 不变；38 份原始资产哈希通过 | 通过 | `a01-migration.json`、`a01-migration-result.log`、`a01-original-assets.log` |
| A02 | 保利 V2 发布价 26.40、主锚约 27.745116、原安全边际约 4.85% 保留；24.00 新快照确认后约 13.50%。正式研究、预测、估值、持有期、成果和 AI 调用增量均为 0；缺规则不放行 | 通过 | `a02-snapshot.log`、`phase1-controls.log` |
| A03 | 同键异参 409；同内容异键与真实并发重试去重；重复确认/驳回幂等，反向操作 409；历史数字字符串与新浮点数混合排序及 CSV 回归通过 | 通过 | `phase1-controls.log` |
| A04 | 真实双 PostgreSQL 会话执行财报发布与快照确认互斥；迟到报价、同时点冲突报价及跨证券报价均不能错误覆盖 | 通过 | `phase1-controls.log` |
| A05 | 完整正例可获得资格；缺现金流、汇率、规则、非正主锚、退出日、证据过期、来源异常及跨日无任务均有明确失效状态 | 通过 | `phase1-controls.log` |
| A06 | 12% / 15% 两组 API 与另一次原 Skill 重算的最高价一致，三情景最高价对应 XIRR 均在 0.0001 绝对误差内回到目标。收息、成长、周期三模型分别完成 32 次无缓存真实计算，中心与四角独立复算全部通过 | 通过 | `a06-target-xirr.log`、`a06-three-model-matrix.log`、`a06-{income,cyclical,growth}.log` |
| A07 | 取消、接管、驳回、提交异常回滚和重试通过；真实进程重启后待确认记录不自动生效，随后按流程驳回，无半生效或迟到写入 | 通过 | `phase1-controls.log`、`restart-pre.log`、`restart-post.log` |
| A08 | 本轮新快照确认/驳回、正式资产隔离、股票池/信号/CSV、成果下载、非默认无缓存试算、25 格热力图及跨版本切换共 10 个浏览器检查点通过。旧版目标年化与要求安全边际显示“未知”，红灯和研究日可见 | 通过 | `a08-browser.log`、`e2e/browser-results.json`、`legacy-browser.log`、`e2e/legacy-browser-results.json` |
| A09 | 关闭读写后回退发布数据且记录保留；同库真实重启、重新开启后只选择原有效快照，待确认项不替换它 | 通过 | `phase1-controls.log`、`e2e/restart-pre.json`、`e2e/restart-post.json` |

## 4. 本轮新增缺陷的复现与修复证据

### 4.1 新旧数值类型导致股票池 500

- 修复前：新快照确认后，`GET /api/v1/pool` 在排序时混合比较 `float` 和历史 `str`，返回 500。
- 根因：历史 JSON 数字字符串与新快照浮点数没有统一读契约。
- 修改：`research_service.numeric_summary`、`snapshot_service.current_research_state`、`api/versions._pool_data` 统一数值转换和排序。
- 修复后：新增混合类型及 CSV 回归，控制组 19 项通过；真实浏览器股票池和 CSV 均返回 200。
- 证据：`a08-browser-failure-pool-500.log`、`a08-pool-500-server.log`、`phase1-controls.log`。

### 4.2 首次加载早期编辑被慢响应覆盖

- 修复前：目标输入 0.15 的断言曾通过，但实际试算请求仍发送 0.10；随后还确认数字输入框会把 0.90 规范化为 0.9。
- 根因：版本清单返回前的输入已发生，但首次 `choose()` 清空字段触摸标记；慢详情随后覆盖输入。
- 修改：首次 `choose(false)` 保留早期编辑，主动切换版本才重置；模板显式 `choose()` 避免事件对象误传。浏览器改用数值等价比较，目标数值不变。
- 修复后：首个非默认无缓存试算返回 201，实际请求体中的 0.15、0.90、0.40 均正确；最终完整浏览器主链 1 项通过。
- 证据：`a08-browser-failure-early-edit-race.log`、`a08-early-edit-race-context.md`、`a08-browser-failure-fx-format-and-race.log`、`a08-heatmap-timeout-server.log`、最终 `a08-browser.log`。

### 4.3 长测执行策略

并发多组完整重算曾在 30 分钟上限处超时，主浏览器也曾在 20 分钟响应上限处超时；这些日志全部是不通过记录，未计入结果。矩阵改为顺序全量执行，每组 60 分钟硬上限；主浏览器热力图响应上限调整为 30 分钟，仍执行三情景、25 格和四角，不减少格子、不使用缓存替代。

证据：`a06-matrix-stalled.log`、`a06-income-30min-timeout.log`、`a06-cyclical-30min-timeout.log`、`a06-growth-30min-timeout.log`、`a08-browser-failure-heatmap-timeout.log`。

### 4.4 百分比显示格式的测试误报

- 修复前失败：热力图实质断言已通过后，测试把界面实际显示的 `15.00%` 错写为 `15.0%`，因此该次完整浏览器运行仍判失败。
- 根因：测试字符串断言不符合既有两位小数显示契约，不是计算结果或业务预期错误。
- 修改：只把测试期望修正为 `15.00%`，未修改产品显示、模型参数或原需求预期。
- 修复后：重新从干净隔离库执行完整浏览器流程，而非只复跑失败断言语句，最终 1 项、10 个检查点全部通过。
- 证据：`a08-browser-failure-percent-format.log`、`e2e/browser-results-before-percent-fix.json`、最终 `a08-browser.log` 与 `e2e/browser-results.json`。

## 5. 正式数据与原始资产保护

最终只读对账：正式库仍为 `20261213_0003`、18 张业务表、8 个研究版本（全部已发布）、51 份成果、52 条来源、8 条报价、11 条试算。没有部署 0004，也没有新增正式研究或快照。

证据：`baseline-before.log`、`baseline-after.log`。最终执行表生成前重新计算 `evidence/baseline/original-assets.sha256.json` 中全部 38 份资产，结果写入 `original-assets.log`。

## 6. 原编号、外部事项与范围说明

- 受影响后端、前端和本期浏览器回归不修改原测试预期。
- T06、T11、T23 的真实豆包外部部分仍为外部阻塞；历史 CLI 2.40.2 返回 `auth_unavailable`，本阶段没有重新宣称登录成功，详见 `20-external-cli-status.md`。
- T30/T31 为第二引擎事项，不属于第一期 A0–A3，保持未执行。
- 原 T15 的后端字段契约和旧版缺字段浏览器已覆盖；六份历史报告完整浏览器矩阵未在本期重跑，执行表标为部分通过，不冒充原 35 项全部验收完成。
- 第二期事项未提前实施。

## 7. 当前结论

A01–A09 均已取得本轮实际执行的通过证据，第一期隔离测试完成。最终交付范围、外部阻塞和未纳入本期的事项见 `25-phase1-acceptance.md`；逐项状态见 `tests/execution-phase1-2026-12-13.csv`，证据文件及哈希见 `evidence/phase1-20261213-r1/manifest.json`。本结论不表示正式库已部署 0004，也不表示真实豆包 CLI 外部认证已经完成。
