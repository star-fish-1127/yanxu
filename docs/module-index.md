# 研序模块索引

<!-- 由 scripts/module_index.py 生成；只修改 scripts/modules.json 与 scripts/test-map.json。 -->

用于按业务定位代码和受影响测试。未直接映射的文件修改按执行器规则扩大范围，不能据此省略测试。

## 股票池
- 页面：`frontend/src/views/PoolView.vue`
- API：`backend/app/api/securities.py`、`backend/app/api/snapshots.py`
- Service/脚本：`backend/app/services/snapshot_service.py`
- 数据模型：`Security`、`SecurityAlias`、`Quote`、`ValuationSnapshot`、`Signal`
- 测试：`test_phase12_remediation.py`、`test_phase1_recheck_fixes.py`、`test_phase1_snapshots.py`、`unit`
- 浏览器：`snapshot`

## 标的研究详情
- 页面：`frontend/src/views/ResearchDetail.vue`
- API：`backend/app/api/versions.py`、`backend/app/api/securities.py`
- Service/脚本：`backend/app/services/research_service.py`
- 数据模型：`ResearchVersion`、`Artifact`、`Validation`、`Review`
- 测试：`test_core.py`、`test_phase12_remediation.py`、`test_phase1_recheck_fixes.py`、`test_review_1214.py`、`test_round2_acceptance.py`、`test_round3_workflows.py`
- 浏览器：`e2e`、`finance`、`research`、`snapshot`

## 研究任务
- 页面：`frontend/src/views/NewResearch.vue`、`frontend/src/views/TasksView.vue`
- API：`backend/app/api/jobs.py`
- Service/脚本：`backend/app/services/job_service.py`、`backend/app/worker.py`
- 数据模型：`Job`、`JobEvent`
- 测试：`test_job_controls.py`、`test_phase12_joint.py`、`test_phase12_remediation.py`、`test_phase1_recheck_fixes.py`、`test_phase1_snapshots.py`、`test_recheck_1214.py`、`test_round3_workflows.py`
- 浏览器：`forms`

## 模型工作台
- 页面：`frontend/src/views/ModelWorkbench.vue`、`frontend/src/views/ValuationLab.vue`、`frontend/src/views/CompareView.vue`
- API：`backend/app/api/simulations.py`、`backend/app/api/calculations.py`
- Service/脚本：`backend/app/services/calculations.py`
- 数据模型：`Simulation`、`Forecast`、`Valuation`、`Holding`、`HoldingCashflow`
- 测试：`test_round3_simulations.py`、`test_round3_units.py`、`test_simulation_drivers.py`
- 浏览器：无直接映射

## 财务数据
- 页面：`frontend/src/views/FinanceView.vue`、`frontend/src/views/GlossaryView.vue`
- API：`backend/app/api/finance.py`
- Service/脚本：`backend/app/services/finance_service.py`、`backend/app/services/glossary.py`
- 数据模型：`MetricDefinition`、`Source`、`Fact`、`ResearchFact`
- 测试：`test_phase12_joint.py`、`test_phase12_remediation.py`、`test_phase2_finance.py`、`test_recheck_1214.py`、`test_review_1214.py`
- 浏览器：`e2e`、`finance`、`forms`

## 估值快照
- 页面：`frontend/src/views/PoolView.vue`、`frontend/src/views/ResearchDetail.vue`
- API：`backend/app/api/snapshots.py`
- Service/脚本：`backend/app/services/snapshot_service.py`、`backend/app/services/thresholds.py`
- 数据模型：`ValuationSnapshot`、`Quote`、`Valuation`
- 测试：`test_phase12_remediation.py`、`test_phase1_recheck_fixes.py`、`test_phase1_snapshots.py`、`test_recheck_1214.py`、`unit`
- 浏览器：`e2e`、`finance`、`research`、`snapshot`

## 投资信号
- 页面：`frontend/src/views/SignalsView.vue`
- API：`backend/app/api/snapshots.py`
- Service/脚本：`backend/app/services/thresholds.py`、`backend/app/services/snapshot_service.py`
- 数据模型：`Signal`、`ValuationSnapshot`
- 测试：`test_phase12_remediation.py`、`test_phase1_recheck_fixes.py`、`test_phase1_snapshots.py`、`test_recheck_1214.py`、`unit`
- 浏览器：`snapshot`

## 研究版本
- 页面：`frontend/src/views/ArchivesView.vue`、`frontend/src/views/ResearchDetail.vue`
- API：`backend/app/api/versions.py`
- Service/脚本：`backend/app/services/research_service.py`、`backend/app/services/draft_service.py`
- 数据模型：`ResearchVersion`、`Artifact`、`Validation`、`Review`
- 测试：`test_core.py`、`test_phase12_remediation.py`、`test_phase1_recheck_fixes.py`、`test_review_1214.py`、`test_round2_acceptance.py`、`test_round3_workflows.py`
- 浏览器：`e2e`、`finance`、`research`、`snapshot`

## 预测与实际复盘
- 页面：`frontend/src/views/FinanceView.vue`、`frontend/src/views/ResearchDetail.vue`
- API：`backend/app/api/finance.py`、`backend/app/api/versions.py`
- Service/脚本：`backend/app/services/finance_service.py`
- 数据模型：`Forecast`、`ActualRecord`、`Holding`、`HoldingCashflow`
- 测试：`test_core.py`、`test_phase12_joint.py`、`test_phase12_remediation.py`、`test_phase1_recheck_fixes.py`、`test_phase2_finance.py`、`test_recheck_1214.py`、`test_review_1214.py`、`test_round3_workflows.py`
- 浏览器：`e2e`、`finance`、`forms`、`research`、`snapshot`

## Agent 调用
- 页面：`frontend/src/views/AgentsView.vue`
- API：`backend/app/api/agents.py`
- Service/脚本：`backend/app/services/agent_service.py`、`backend/app/services/job_service.py`
- 数据模型：`AgentProfile`、`Job`、`JobEvent`
- 测试：`test_job_controls.py`、`test_phase1_recheck_fixes.py`、`test_phase1_snapshots.py`、`test_recheck_1214.py`
- 浏览器：无直接映射

## Skill 计算
- 页面：`frontend/src/views/ModelWorkbench.vue`
- API：`backend/app/api/simulations.py`、`backend/app/api/calculations.py`
- Service/脚本：`backend/app/services/skill_service.py`、`backend/app/services/report_strategy.py`
- 数据模型：`Simulation`、`Artifact`、`Validation`
- 测试：`test_round3_simulations.py`、`test_round3_units.py`、`test_simulation_drivers.py`、`test_simulation_parity.py`、`test_skill_integration.py`
- 浏览器：无直接映射

## 系统配置
- 页面：`frontend/src/views/AgentsView.vue`
- API：`backend/app/api/agents.py`、`backend/app/api/helpers.py`
- Service/脚本：`backend/app/config.py`、`backend/app/auth.py`、`backend/app/services/identity.py`
- 数据模型：`AgentProfile`
- 测试：影响不明，扩大范围
- 浏览器：无直接映射

## 数据库迁移
- 页面：无
- API：无
- Service/脚本：`backend/alembic/env.py`、`backend/alembic/versions/20261213_0007_actual_record_units.py`、`scripts/phase12_migration_acceptance.py`
- 数据模型：`backend/app/models.py 中全部 ORM 模型`
- 测试：`test_core.py`、`test_phase12_remediation.py`、`test_phase2_finance.py`、`test_review_1214.py`、`test_round3_workflows.py`
- 浏览器：无直接映射

## 测试执行器
- 页面：无
- API：无
- Service/脚本：`scripts/test.sh`、`scripts/test_runner.py`、`scripts/test_resources.py`、`scripts/test-map.json`
- 数据模型：`独立测试库、运行目录、JUnit、result.json、增量基线`
- 测试：`test_acceptance_runner.py`、`unit`
- 浏览器：无直接映射
