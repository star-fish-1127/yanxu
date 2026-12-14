# 研序项目上下文

更新：2026-12-14。本文只保留新会话需要的当前事实；详细契约以链接文档和代码为准。

## 定位与架构

研序是单人本地使用的港股研究、估值、信号与投后复盘系统，不执行自动交易。后端为 Python、FastAPI、SQLAlchemy、PostgreSQL、Alembic；前端为 Vue 3、TypeScript、Vite；后台研究由 Worker 执行，AI 通过豆包工作/CLI 调用，估值与研究工作簿复用上级工作区 `hk-stock-tracker`、`hk-deep-research` 两个 Skill。

生产形态由 FastAPI 同时提供 `/api/v1` 和前端静态页面，统一端口 30170。`backend/app/main.py` 注册路由、本地会话/CSRF 与静态托管；`api` 负责请求契约，`services` 负责业务规则，`models.py` 定义持久化，`worker.py` 和 `job_service.py` 管理研究任务。Vue 页面经 `frontend/src/api.ts` 调用接口。正常开发默认 `scripts/app.sh` 隔离模式，正式模式会连接并迁移正式库，不能作为测试入口。

## 核心数据流

1. 证券目录建立 `security`、`security_alias`；报价、汇率和外部材料记录 `source`、`quote`。
2. 新建研究形成 `job`、`job_event`，Worker 准备隔离任务目录并调用 Agent/Skill；生成结果经校验后归档为不可变 `research_version`、`artifact`、`validation`、`review`。
3. 财务指标由 `metric_definition` 定义，原始值进入 `fact`，规范值、来源和修订关联进入 `research_fact`；研究版本只引用其截止日可见的事实，旧版本不可被后续修订覆盖。
4. 三情景假设、估值与持仓分别保存为 `forecast`、`valuation`、`holding`；逐笔现金流保存为 `holding_cashflow`，试算使用 `simulation`。
5. 报价与已发布研究生成 `valuation_snapshot` 和 `signal`；实际披露通过 `actual_record` 与同期间、同单位、同币种、同情景预测匹配复盘。
6. 页面、API 和数据库必须显示同一版本、同一单位及同一现金流口径。历史研究截止日之后披露的信息不得反向进入旧版。

## 数据表与迁移

核心表为 `security`、`security_alias`、`source`、`quote`、`fact`、`agent_profile`、`job`、`job_event`、`research_version`、`metric_definition`、`research_fact`、`forecast`、`valuation`、`holding`、`holding_cashflow`、`valuation_snapshot`、`signal`、`validation`、`artifact`、`review`、`simulation`、`actual_record`、`legacy_repair_run`。

迁移文件当前头为 `20261213_0007_actual_record_units`；正式库只读实测仍为 `20261213_0003`，0004—0007 已在隔离验收环境验证但尚未正式上线。新迁移只能顺序追加，空库、历史副本和恢复演练使用独立数据库。

## 已完成与当前进度

- V0.4 前后端、研究任务、版本归档、模型工作台、Skill 计算和本地 Agent 配置已建立。
- 第一期快照、信号、报价去重、研究截止日、任务控制和恢复已整改；第二期财务字典、事实标准化、来源追溯、修订、版本关联、预测实际复盘及逐笔现金流已完成。
- 两期联合 L4 已有 144 个后端用例及真实浏览器联动通过证据。测试体系已有 L1—L4、文件映射、指纹复用、断点续跑、失败文件精准重试、重复启动拦截和临时资源自动回收。
- 当前为第零阶段 E01—E10 工程治理：统一 AI 规范、模块索引、Git 基线、开发入口和任务续作。第三期数据接入、第四期自动跟踪不在本轮范围。

## 未关闭事项与下一阶段

后续独立复核仍保留 P0-03 存量财务混合补录为“部分通过”、P0-04 复盘金额单位为“阻塞”；0007 对非空历史复盘数据的币种/单位迁移存在待专项验证风险。早期 L4 通过记录不覆盖上述结论，正式库升级和上线继续暂缓。真实 Token 消耗暂无客户端计量数据，长期效率目标需后续同任务对比。下一阶段按 `docs/27-integrated-iteration-plan.md` 先核对数据源授权、字段覆盖率、费用和隐私边界，再决定 C01—C04；未获授权时沿用手工导入和冻结样本，不猜填金融数据。

## 关键约束

- 正式库、原始研究成果、公司目录和两个 Skill 只读；开发、迁移、恢复和浏览器测试均隔离。
- 财务事实必须能追溯到来源、披露日、期间、单位、币种和修订；不同币种不自动混算，缺失单位不猜测，零基数不计算增长率。
- 研究版本和现金流历史不可变；复盘显式关联预测情景，重复补录保持幂等。
- 默认增量开发与 L2 定向测试；不删用例、不降断言、不用缓存替代必要真实模型计算。
- `var`、登录状态、个人研究输入和验收大文件不进入 Git。其他环境需另行提供上级 `.skills`、三只冻结样本及 `var/versions/157b23f4-4a55-46bf-ab24-dfc426372003` 的本地测试输入，不得上传私人资料。

## 文档与定位入口

- AI 开发规则：`AGENTS.md`；日常命令：`README.md`、`docs/09-operations.md`。
- 模块定位：`docs/module-index.md`，由 `scripts/module_index.py` 结合 `scripts/modules.json` 和 `scripts/test-map.json` 生成。
- 后续计划：`docs/27-integrated-iteration-plan.md`；财务与版本详细规则：`docs/21-data-architecture-roadmap.md`。
- 接口契约：`docs/04-design.md`、`docs/research-result.schema.json`；测试：`backend/tests`、`frontend/e2e`。
