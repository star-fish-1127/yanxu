# 研序系统第二轮整改报告

日期：2026-12-13  
基线：`docs/13-delivery-review.md`  
范围：冻结新增功能，只修复审核报告 6 个 P0 及直接关联的取消、租约、并发和测试基础设施问题。  
原始约束：保留研究方法、模型公式、原 Skill 质量机制、首轮文档和证据；不使用模拟数据冒充真实 CLI 联调。

## 1. 整改结论

本轮审核指出的 6 个 P0 均已完成实际代码修复和程序回归：

1. 受支持新标的已有从零输入、证据草稿、字段映射、真实工作簿、报告、验收和数据库归档链路。
2. 新财务事实与预测假设通过白名单字段映射进入原模型，不再生成空草稿后结束。
3. 投资准入恢复原工作簿综合结论、critical、有效期、深度条件、红灯、blocker 和绿灯数量。
4. 目标年化、要求折价、安全边际和持有期模型分别联动；折价不会改写目标收益率最高价。
5. 成长、收息、周期报告使用匹配策略，专属报告不再输出固定价格关系和旧目标语境。
6. 发布必须具备同版本、同任务、同基线的完整成果、真实验收记录、日志和人工复核；取消、接管及并发写入具备终态保护。

真实豆包 CLI 的官方认证/安全存储问题单独列于本报告第 10 节，不计为上述程序缺陷的修复证明，也不把固定草稿称为真实 CLI 成功。

## 2. 缺陷 D201：受支持新标的首次研究未贯通

**根本原因**

- 首次研究缺少强制完整 `input_config`，新证券可能沿用旧证券路径或模型。
- Agent 草稿与原 Skill 输入没有映射层，首次研究和更新都可能只落草稿。
- 原通用及专属脚本含固定投资根目录、输出目录或依赖路径，任务隔离副本未准备完整。

**修复方案与实际代码**

- `docs/research-result.schema.json`：升级为 v2，要求受支持首次研究提供完整输入、来源事实和预测假设。
- `backend/app/services/draft_service.py`：新增证券身份、模型、期间、单位、来源 ID 校验和白名单映射；缺口只进入 `needs_data`。
- `backend/app/services/skill_service.py`：任务内生成输入、构建器、工作簿、报告、spec、日志；原 Skill 只读。
- `backend/app/services/report_strategy.py`：通用构建器和深层验收器使用任务内副本，修正相对模块与报告核验路径。
- `backend/app/worker.py`：首次、更新、价格刷新、独立复核分别处理，最终成果和状态一次提交。

**修复前失败用例**

- `docs/13-delivery-review.md` P0-1：固定新标的输入无法形成完整新标的研究。
- 开发中间失败原件保留：`var/test-runs/e65348ea7bde`（报告缩进）、`9d9c0b1c24af`（Recalc 模块路径）、`0a3af424783c`（通用报告字段/外部证据验收）。

**修复后回归与证据**

- `test_p01_supported_initial_controlled_draft_builds_from_zero`：从零生成 input JSON、XLSX、MD、DOCX、spec、机器结果、映射和来源清单，进入 `pending_review`。
- `test_p01_unsupported_new_stock_preserves_sourced_draft_without_model`：不支持行业只保存有来源草稿，不生成 XLSX。
- `test_p01_evidence_gap_stays_draft_and_does_not_upgrade_baseline`：有缺口不覆盖基线。
- 汇总：`evidence/round2/integration.txt`。

## 3. 缺陷 D202：新财务事实和预测假设未实际入模

**根本原因**

旧实现把 Agent 输出当作研究结果保存，但没有将事实/假设写入原 Skill 的 `inputs`、`deep.drivers` 等模型字段；更新还可能用整包配置覆盖基线。

**修复方案与实际代码**

- 更新任务禁止携带整包 `input_config`，只能映射已登记字段。
- 每个事实和假设必须带来源；年度、情景、单位和期间必须匹配。
- `net_profit` 支持元、千元、万元、百万元、亿元到亿元的明确换算，映射记录保存原值、原单位和模型单位。
- 映射清单、来源原文哈希、机器结果与工作簿一并归档。
- 独立复核只写复核结论，不修改估值或研究日期。

**修复前失败用例**

- `docs/13-delivery-review.md` P0-1：有证据草稿但模型未消费，无法证明新假设影响结果。

**修复后回归与证据**

- `test_p01_p03_financial_update_driver_entire_chain_and_complete_publish`：2027E 派息率下调后，每股股息及目标收益率最高价下降，完成全套成果并人工发布。
- `test_t12_fact_amount_conversion_preserves_raw_value`：159190 万元映射为 15.919 亿元，原字符串和单位保留。
- `test_p01_independent_review_only_writes_review_conclusion`：独立复核不改模型。
- 证据：`evidence/round2/integration.txt`、`evidence/round2/acceptance-controls.txt`。

## 4. 缺陷 D203：投资准入被简化

**根本原因**

旧服务主要依赖价格和少量自有信号，没有把原工作簿 `concl` 的“可新开仓”作为综合准入依据，也未完整处理证据有效期、critical、深度条件、未知灯和绿灯数。

**修复方案与实际代码**

- `research_service.py` 以原工作簿综合结论为底座，叠加评估日逐项证据状态。
- 已解决但过期、已解决但无复核日均不放行；“永久有效”、当日、次日和过期分别判断。
- 综合 `qualified` 独立要求目标、折价、模型适用和非演示样本。
- `signal_rows()` 分别记录价格、目标收益、安全边际、基本面、证据、原工作簿、模型和综合条件的真实 observed/threshold。
- `import_legacy.py` 复用同一信号逻辑，不用另一套简化口径。

**修复前失败用例**

- `docs/13-delivery-review.md` P0-2：价格满足但原模型证据条件未清仍可能被误判。

**修复后回归与证据**

- `test_round2_controls.py`：七种日期状态、深度条件、综合资格、工作簿七状态原脚本全部覆盖。
- `test_p02_original_seven_state_workbook_regression` 保留原脚本预期。
- 证据：`evidence/round2/controls.txt`、`evidence/round2/integration.txt`。

## 5. 缺陷 D204：目标年化、安全边际与模型未完整联动

**根本原因**

目标收益率和安全边际仅作为界面字段或同一价格公式处理，未分别进入持有期回报和综合资格；不同目标/折价的版本还可能被直接比较。

**修复方案与实际代码**

- 目标年化进入工作簿 `deep.holding.target_irr`，最高价与 `h_pmax_base` 同源。
- 要求折价独立形成 `discount_cap`，只影响安全边际和综合资格，不改写目标收益率最高价。
- 比较口径包含报告期、模型、退出日、汇率、margin 和 target。
- 通用及网易、青啤报告动态读取本次目标，MD/Word 另有 `verify_report_context` 一致性检查。

**修复前失败用例**

- `docs/13-delivery-review.md` P0-3：不同目标年化可能得到相同最高价，折价与目标没有独立语义。

**修复后回归与证据**

- `test_p03_target_return_recalculates_max_price_in_real_workbook`：同一未来现金流下 15% 目标最高价低于 10%，主锚不变。
- `test_target_yield_and_discount_cap_have_distinct_model_semantics`：两种参数语义独立。
- `test_t33_comparison_rejects_different_target_and_security`：不同目标或跨证券返回 422。
- 证据：`evidence/round2/integration.txt`、`evidence/round2/acceptance-controls.txt`。

## 6. 缺陷 D205：成长、收息、周期报告生成策略错误

**根本原因**

- 通用模板含当前模型不提供的字段，或三类证券共用固定收息措辞。
- 专属报告脚本包含固定工作目录、旧目标收益率和固定“高于/低于”文字。
- 中海油代码 `0883.HK` 与五位规范代码未统一；专属脚本需要显式 `--docx`。

**修复方案与实际代码**

- 新增三类通用模板，按 `model_type` 选择。
- 网易、青啤、中海油专属脚本复制到任务目录，替换写死路径；原文件不修改。
- 网易低价/高价两侧由重算值动态生成；青啤同样动态比较。
- 目标变化不复用旧 spec；MD/DOCX 同步本次目标。
- 周期工作簿区分“退出收益率缺数据”和“正常化 DPS 模型暂不适用”，不放宽原测试。

**修复前失败用例**

- `docs/13-delivery-review.md` P0-4：网易实际报告任务失败，周期/收息策略不可靠。
- 第二轮中间日志保留网易字段名、青啤 Markdown 锚点、中海油路径和 `--docx` 失败记录于 `var/test-runs/dbea5393f305`、`e25cf0327550`、`469a7032f76c`。

**修复后回归与证据**

- `test_p04_special_report_strategies_and_price_wording` 四组：网易基准、网易高价、青啤、中海油。
- 所有组均真实重建 XLSX/MD/DOCX/spec，并执行原 tracker/deep/report/holding；中海油另执行 cyclical。
- 证据：`evidence/round2/integration.txt` 及各任务 `logs/`。

## 7. 缺陷 D206：成果发布验收不完整，任务终态存在竞态

**根本原因**

- 旧正例只提供 spec 和任意 passed 记录，未验证成果与版本、任务、基线、输入、工作簿和映射的归属。
- 租约过期自动重排会掩盖进程终态未知；取消或接管后旧执行仍可能覆盖新状态。
- 相同幂等键的并发查询可能错报 `similar_job_active`。

**修复方案与实际代码**

- `api/versions.py`：首次/更新必须具备 input、XLSX、MD、DOCX、spec、机器结果、映射、全部 Validation 和同版本日志；核对任务号、基线、输入哈希、工作簿哈希及 spec 文件名。
- 文件篡改、缺文件、spec-only、伪造通过、演示样本和重复复核均拒绝。
- `worker.py`：最终版本、成果、校验、信号和 `pending_review` 在同一锁定事务中提交并校验 `run_token`。
- 数据库提交失败时回滚，成果移入 `var/orphans` 并写 `failure.json`，不产生半发布。
- 租约过期改为 `failed/lease_expired_external_unknown`，人工确认后重试；旧 token 失效。
- 取消、异常和迟到成功均受终态及令牌保护；同键并发返回同一任务。

**修复前失败用例**

- `test_t25_publish_requires_all_same_version_artifacts_and_validation` 的旧伪正例。
- `docs/13-delivery-review.md` P0-5：仅 spec 加任意 passed 即可发布。
- 并发控制初跑暴露同键竞态，修复后单用例连续三次及完整控制文件重跑。

**修复后回归与证据**

- 完整受控正例、spec-only 负例、篡改、双重发布、取消、接管、迟到写入、租约过期和同键并发均通过。
- 实际单驱动财报更新成果经完整门禁发布。
- `test_t28_database_commit_failure_quarantines_orphan_without_version` 通过。
- 证据：`evidence/round2/backend-regression.txt`、`controls.txt`、`integration.txt`、`acceptance-controls.txt`。

## 8. 直接关联的测试与可迁移性修复

- 测试数据库每次使用独立 `yanxu_test_<run-id>` 和 `var/test-runs/<run-id>`，不再破坏固定测试库或历史证据。
- 前端 Vitest 错收 Playwright 文件的问题已修复，新增真实格式化单元测试；失败原文保存在 `frontend-unit-before.txt`。
- Playwright 使用项目内浏览器和第二轮独立证据目录；环境失败保存在 `e2e-environment-before.txt`。
- 中文空格路径及预测年度 2027E–2029E 全链测试通过；同步主锚年、股息支付日、买卖日和验收扰动年。中间失败保存在 `isolated-year-*.txt`，最终结果为 `isolated-year.txt`。
- 原始输入与 Skill 未修改；最终 38/38 原资产哈希一致。

## 9. 第二轮执行摘要

- 统一非外部后端快照：57 passed，1 个 external 用例排除；见 `all-backend.txt` 和 `backend-junit.xml`。
- 最终研究集成：12/12 通过，见 `integration.txt`。
- 前端：2 个单元测试通过，生产构建通过。
- 浏览器：14/14 通过；JUnit、HTML 和失败环境记录均在 `evidence/round2/`。
- 真实公开报价刷新：通过，见 `price-refresh.txt`。
- 三模型敏感性：全部通过，见 `specialist-simulations.json`。
- 恢复演练：8 个版本、51 个成果全部通过，见 `restore.txt`。
- 交接基线实际 35 项 P0（T01–T35，覆盖本轮要求的 33 项）的逐项状态见 `tests/execution-round2-2026-12-13.csv`，验收结论见 `docs/15-round2-acceptance.md`。

## 10. 独立外部事项：豆包 CLI 官方认证

项目内真实 CLI 版本为 2.40.2，路径和隔离 HOME 均在项目内。T06、T11、T23、T24、T32 的真实入口均已实际执行，返回：

- `auth_unavailable`
- 无法访问保存设备身份的安全存储
- 提示运行 `doubao login`
- 应用分类：`auth_required`

证据：`external-cli.txt`、`external-research.txt`、各入口的 stdout/stderr/execution JSON。

固定草稿只用于程序映射、故障和完整业务链测试，明确标记 controlled fixture；不代替真实 CLI 成功，不把首次研究、入模、准入、报告、发布或并发缺陷归类为外部登录阻塞。

## 11. 保留与未覆盖声明

首轮 `docs/10-test-report.md`、`12-acceptance.md`、`tests/execution-2026-12-13.csv`、首轮 E2E、备份和原始研究成果均未覆盖。本轮只新增文档和 `evidence/round2/` 证据。

真实 CLI 登录未完成前，T06/T11/T23/T24/T32 不能标为真实外部联调通过；这不影响本轮六项程序 P0 已修复的事实，但整体验收仍保留外部复核条件。
