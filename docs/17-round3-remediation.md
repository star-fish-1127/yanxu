# 研序第三轮整改报告

> 清理说明：应用户要求，本轮测试数据、日志及 `evidence/round3` 已于 2026-12-13 删除。本文仅保留整改记录，不能再作为当前可复核验收证据。

日期：2026-12-13  
依据：`docs/16-round2-independent-review.md`  
范围：冻结新增功能，仅修复 A–F 六个 P0、审核第三节原需求遗漏及回归中发现的同范围缺陷。

## 1. 整改边界与证据纪律

- 保留 Vue 3 + FastAPI + PostgreSQL、V0.4 交互基线、原研究方法、三类模型、计算逻辑和质量门禁。
- 原始 `tests/cases.md` 未改：T01–T29、T32–T35 为 33 项 P0，T30、T31 为 2 项 P1；新增问题使用 R3 独立编号。
- 原 Skill 与原研究成果保持只读。路径、动态年度和参数适配均写入任务目录内的副本，不改原脚本和原报告模板。
- 依赖继续限制在项目 `.venv`、`node_modules`、`tools/node_modules`、`var/playwright-browsers` 和隔离运行目录；未做全局安装。
- 自动化固定 Agent 明确标记 `CONTROLLED_FIXTURE_NOT_REAL_DOUBAO`，只用于可重复程序测试，不冒充真实豆包结果。
- 修复前日志、失败截图、前两轮验收记录和中间执行证据均保留；最终结果由 `scripts/round3_acceptance.py` 在程序门禁全绿后生成。

## 2. A：财务单位转换未覆盖所有入模路径

### 修复前失败证据

独立审核在 `evidence/round2-review/mapping-and-heatmap.log` 中复现：保利 FY2025 收入等价输入 `1712600 万元` 被写成 `deep.hist.revenue=1712600.0`，而不是 `171.26 亿元`。审核同时指出历史财务、财务表和预测驱动未共享目标量纲。

### 根本原因

原实现只对 `net_profit` 做特例换算，历史字段、财务表、驱动和预测参数没有统一的“字段—量纲—币种—倍率”契约；比例、股数、金额和倍数可能共用裸浮点转换，跨币种也没有强制有效汇率。

### 实际代码修改

- `backend/app/services/draft_service.py`
  - 建立统一数值类型、目标单位、金额倍率和币种转换入口。
  - 金额支持元、千元、万元、百万元、亿元；比例、股数和倍数按各自契约处理。
  - 同一转换覆盖共享输入、`deep.hist`、财务表、经营驱动、增长参数和周期参数。
  - 保存来源原值、来源单位和目标口径；比例误写金额、非法倍率及无有效汇率的跨币种更新 fail closed。
  - 跨期历史同组字段必须完整；财务表允许追加新财期，不再要求目标行预先存在。
- `backend/app/worker.py`：价格刷新同时同步有效汇率，避免页面记录与模型口径分叉。
- `backend/tests/test_round3_units.py`、`test_round3_regressions.py`、`test_round3_workflows.py`：加入全路径矩阵和跨期负例。

### 修复后回归

- 元、万元、百万元、亿元等价矩阵，股数与增长驱动换算，比例/金额类型冲突，未知汇率跨币种拒绝。
- 跨期追加、同组缺字段阻断、数据库预测年度与页面联动。
- 证据：`evidence/round3/backend-all-except-simulations.log`、`evidence/round3/backend-core-after-fixes.log`。

## 3. B：目录外证券、首次研究、待补重做和跨期更新闭环不完整

### 修复前失败证据

`docs/16-round2-independent-review.md` 第 B 节记录：证券接口只能查询，未核验草稿无法提升；页面无手工建档和身份核验；只有 `needs_data` 版本时无法重新首次研究；未发布版本可被作为更新基线；旧收息输入缺 `deep.model_type` 时冷启动为 `unsupported`。

### 根本原因

证券身份、任务基线、研究版本和 Agent 草稿之间缺少统一状态机；模型解析在前端、任务服务和 Skill 输入规范化之间不一致；首次研究只处理“已有完整配置”的演示路径，没有将显式 facts/assumptions 映射到共享输入。

### 实际代码修改

- `backend/app/api/securities.py`：新增目录外手工建档、身份来源登记和核验；演示证券不能核验为正式证券。
- `backend/app/services/job_service.py`：正式更新只允许已发布基线；首次研究不得携带基线；`needs_data` 版本允许重新首次研究。
- `backend/app/services/draft_service.py`
  - 统一模型推断，旧收息输入缺显式类型时不再误判。
  - 首次研究无显式字段时生成完整待补映射；存在 facts/assumptions 时仅应用实际提供且有来源的字段。
  - 财报更新存在 gaps 且没有有效映射时保持 `needs_data`，不生成误导性完整草稿。
- `backend/app/services/skill_service.py`、`backend/app/api/simulations.py`：先规范化输入再执行，避免原始 cfg 覆盖推断结果。
- `frontend/src/views/NewResearch.vue`：补齐手工建档、身份来源、核验、模型选择、待补重做和基线选择。
- `backend/app/services/research_service.py`、`backend/app/worker.py`：预测年度改从 `deep.years` 读取，移除固定 2026E–2028E。

### 修复后回归

- 后端覆盖未核验阻断、来源核验、首次待补、显式字段入模、退回重做、发布、下一财期追加、实际值归档和连续复核。
- 隔离浏览器使用动态 ID 和本轮新生成版本执行同一闭环，不使用固定正式版本 UUID 冒充新研究。
- 证据：`evidence/round3/backend-all-except-simulations.log`、`evidence/round3/e2e/browser-results.json`、`evidence/round3/e2e/final-new-version.png`。

## 4. C：当前输入未真正进入试算，热力图中心与基准不一致

### 修复前失败证据

- `evidence/round2-review/legacy-simulation.log`：旧输入冷启动 KeyError。
- `evidence/round2-review/mapping-and-heatmap.log`：派息率 50%→40% 后基准主锚为 22.1961，旧中心仍为 27.7451；15% 目标被摘要回显为 10%。
- `evidence/round3/e2e/browser-empty-params-before.log`：基线详情尚未加载即可提交，空评估日和空收益率触发 422。
- `evidence/round3/growth-perturbation-before.log`：悲观情景存量增速已是 -5%，原固定扰动再赋 -5% 成为无操作，原 A 断言失败。
- `evidence/round3/growth-holding-sensitivity-before.log`：当前净现金计入比例已为 80%，固定八折敏感性不再产生下修。
- `evidence/round3/cyclical-dps-before.log`：周期报告正常化 DPS 用三位小数，spec 用两位，非零第三位时字段验收失败。

### 根本原因

规范化结果被原始配置覆盖；目标年化、要求折价、汇率和评估日没有进入所有情景；热力图中心从版本旧输入生成；缓存键缺少完整计算契约。回归还暴露三个非默认参数边界：固定扰动在已承压输入上无效、敏感性使用固定 80% 而非当前比例、周期报告和 spec 精度不一致。

### 实际代码修改

- `backend/app/api/simulations.py`
  - 从规范化副本应用当前驱动、主锚参数、中周期参数、目标年化、安全边际、汇率和评估日。
  - 三情景和 25 格使用同一有效输入；中心由当前参数生成，并校验中心格与本次基准主锚一致。
  - 缓存键包含计算契约版本、版本内容和当前请求哈希。
- `backend/app/services/report_strategy.py`
  - 任务内增长扰动副本改为 `min(-5%, 当前值-5%)`，默认输入保持原结果，已承压输入继续严格下修；原 A 断言不变。
  - 净现金八折敏感性改为“当前计入比例 ×80%”，默认 100% 时与原公式一致。
  - 周期报告正常化 DPS 与 spec 统一两位小数；原文件不改。
- `frontend/src/views/ModelWorkbench.vue`：等待基线加载、必填校验、加载中禁用提交，展示实际生效参数。
- `backend/tests/test_round3_simulations.py`：三模型分别使用非默认双轴、目标、折价和汇率；无缓存执行三情景+25 格，另从原版本独立重算四角，验证缓存去重和原输入哈希不变。
- `backend/tests/test_round3_report_adapters.py`：3 项快速回归固定增长扰动、当前净现金比例敏感性和周期 DPS 精度，证据为 `evidence/round3/backend-report-adapters.log`。

### 修复后回归

- 收息：`evidence/round3/backend-simulations-income.log`
- 增长：`evidence/round3/backend-simulations-growth-final4.log`
- 周期：`evidence/round3/backend-simulations-cyclical-final.log`
- 浏览器：`evidence/round3/e2e/browser-results.json`，同时检查中心值、15% 目标和 30% 折价。

## 5. D：旧 Worker 会话在取消、接管后可迟到提交

### 修复前失败证据

独立审核第 D 节复现：Session A 预先载入 Job 并保持引用，客户端 B 取消后，A 调用最终保存仍越过状态检查并进入后续构建结果读取，证明旧内存对象可使取消失效。

### 根本原因

`expire_on_commit=False` 下，普通行锁查询不会自动刷新已载入对象；只锁任务 ID 而没有同时限定运行令牌和活跃状态，最终保存、待补、复核、心跳和失败收尾的约束也不一致。

### 实际代码修改

- `backend/app/worker.py`
  - 所有阶段写入同时限定 job ID、run token 和活跃状态。
  - 使用 `populate_existing` 刷新保留会话中的旧对象；条件更新检查影响行数。
  - 最终保存、needs_data、独立复核、阶段推进、心跳、取消和迟到失败均执行相同约束。
- `backend/app/api/jobs.py`：取消、重试和复核终态衔接，禁止旧任务覆盖新终态。
- `backend/tests/test_round3_concurrency.py`：保留原 Worker Session，在执行中途取消或接管；另用真实 Skill 构建结果验证迟到提交，不只使用空哨兵。

### 修复后回归

- 覆盖中途取消、租约接管、阶段更新、needs_data、独立复核、失败收尾和真实成果提交阻断。
- 比较正式版本数量与孤立成果目录，旧任务不能发布或留下未隔离成果。
- 证据：`evidence/round3/backend-concurrency-final.log`、`evidence/round3/backend-all-except-simulations.log`。

## 6. E：新旧摘要字段契约不一致，新版红灯和关键风险可空白

### 修复前失败证据

- 独立审核第 E 节：后端产生 `state/asof/observed`，前端读取 `result/as_of/note`，新版红灯可空白。
- `evidence/round3/e2e/legacy-nan-before.log` 及对应失败截图：网易历史同比公式字符串被 `Number()` 转为 `NaN`。

### 根本原因

历史版本和新 Worker 使用两套灯字段；前端直接绑定其中一套。资格判断还把证据、价格、基本面和综合准入混为一项。格式化函数把普通文本和未重算公式当数字。

### 实际代码修改

- `backend/app/api/versions.py`：输出层统一 `result/as_of/note` 与 `state/as_of/observed`，历史未知灯显示“未知/未记录”，不回写已发布版本。
- `backend/app/services/research_service.py`：拆分证据、价格、基本面、目标年化、安全边际和综合准入，输出要求折价及折扣上限。
- `frontend/src/views/ResearchDetail.vue`：统一信号灯、关键风险、历史同期趋势、实际值和独立复核展示。
- `frontend/src/views/PoolView.vue`：接入目标年化、安全边际、基本面和证据筛选。
- `frontend/src/format.ts`、`format.spec.ts`：有限数值、文本和未重算公式分别处理，禁止输出 `NaN/undefined`。

### 修复后回归

- 后端旧版红灯规范化及摘要不变测试；前端 3 项 Vitest。
- 最终隔离实例逐一打开至少六份旧版报告，每份七个页签；同一主流程再检查本轮新版本的全部信号单元格非空。
- 证据：`evidence/round3/frontend-unit.log`、`evidence/round3/e2e/final-legacy/legacy-browser-results.json`、`evidence/round3/e2e/final-legacy/legacy-seven-tabs-matrix.png`、`evidence/round3/e2e/final-new-version.png`。

## 7. F：独立复核改写已发布摘要且无法结束

### 修复前失败证据

独立审核第 F 节记录：Worker 直接写入 `base.summary.independent_review`，复核任务仍指向已发布版本并停在没有合法后续操作的 `pending_review`，取消和再次复核互相阻断。

### 根本原因

把独立复核当作原版本摘要字段，而非独立审计实体；任务、版本和复核记录共用状态但没有各自终态流转。

### 实际代码修改

- `backend/app/models.py`、`backend/alembic/versions/20261213_0003_independent_review_details.py`：Review 增加 JSONB 详情并扩展 action；正式迁移前已备份。
- `backend/app/worker.py`：复核只追加 Review，不修改已发布版本摘要、内容哈希和复核时间。
- `backend/app/api/jobs.py`、`versions.py`：支持独立复核确认/驳回、连续复核及可追溯记录。
- `frontend/src/views/ResearchDetail.vue`：在来源与版本页签录入理由并展示独立复核状态。

### 修复后回归

- 连续确认和驳回均有独立记录；前后读取已发布版本，摘要与 `content_hash` 完全一致。
- 证据：`evidence/round3/backend-all-except-simulations.log`、`evidence/round3/e2e/browser-results.json`。

## 8. 审核第三节原需求遗漏补齐

| 遗漏 | 整改 |
|---|---|
| 原测试编号被替换 | 原 `tests/cases.md` 不动；第三轮执行表逐行读取原定义，新增 R3 编号；T30/T31 保留原 Codex 和双引擎独立审核含义 |
| 股票池筛选不足 | 增加目标年化、安全边际、基本面、证据筛选，CSV 与当前筛选同源；`e2e/pool-final/pool-filter-results.json` 逐项比对 API、UI 数量/排序和 CSV |
| 历史趋势、实际值、档案检索 | 详情增加历史同期趋势和实际值归档；档案支持代码/名称检索 |
| 固定预测年度 | Worker、PG 预测行和页面均按 `deep.years`；中文及空格路径、年度后移回归保留 |
| E2E 固定 UUID、污染正式库 | 使用一次性 PostgreSQL、独立成果根、动态 ID 和本轮新版本；正式旧版只做只读冒烟 |
| 真实 CLI 与程序问题混同 | 单独记录于 `docs/20-external-cli-status.md`；T06/T11/T23 不以夹具代签 |

## 9. 原始资产和迁移保护

- 正式 Alembic 已升级至 `20261213_0003`；备份和迁移日志：`evidence/round3/pre-migration-backup.log`、`formal-migration.log`。
- 原始输入、研究成果和 Skill：`evidence/round3/original-assets-final.json`，38/38 SHA-256 一致。
- 正式既有 51 个成果文件：`evidence/round3/formal-artifact-hashes-final.json`，迁移及读取核验一致。
- 前两轮报告、CSV、截图和日志未纳入本轮输出覆盖范围。

## 10. 验收结论边界

第三轮程序验收结果、逐项原编号映射和最终证据清单分别见：

- `docs/18-round3-test-report.md`
- `docs/19-round3-acceptance.md`
- `tests/execution-round3-2026-12-13.csv`
- `evidence/round3/manifest.json`

真实豆包认证及原 P1 双引擎事项不计为程序通过，不宣称全部原需求最终验收完成。
