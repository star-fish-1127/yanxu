# 研序 V1 详细设计

基线：V0.4 原型、01–06 交接文档、`research-result.schema.json`、hk-stock-tracker 与 hk-deep-research（2026-12-12 读取版本）。

## 1. 范围与不可变约束

- 首版实现阶段 1–4：证券识别、PG 持久化、任务中心、豆包 CLI、双 Skill、模型试算、人工复核、成果与版本、信号、术语、备份恢复。
- 阶段 5/6 的 Codex 与双引擎独立复核只保留扩展点，不在首版伪装完成。
- 原始 `投资/{公司}` 与 `.skills` 只读。所有重算输入、模板和成果复制到 `investment-app/var/jobs/{job_id}`；发布后进入不可变版本目录。
- 前端无正式算法、无 shell、无任意路径参数。财务金额在 API 中使用十进制字符串，缺失为 `null`。
- 研究质量、模型适用性、价格条件与综合开仓资格分别计算；任一未知、失败、过期、演示均不放行。

## 2. 组件和部署

```text
Vue 3 + TypeScript + Element Plus + ECharts
                 │ 同源 JSON / Cookie + CSRF + Origin
FastAPI /api/v1 ─┼─ SQLAlchemy ─ PostgreSQL
                 │                  ▲
                 │                  │ FOR UPDATE SKIP LOCKED + lease token
                 └─ 静态构建       Worker（默认串行、独立进程）
                                    │
                  任务隔离目录 ─ 豆包 CLI（证据草稿 JSON）
                                    │
                  隔离输入副本 ─ build_tracker/build_report
                                    │
                       formulas Recalc + 原 Skill 全套验收
                                    │
                       原子成果目录 + PG 引用 + 人工复核
```

服务仅绑定 `127.0.0.1`。Vite 开发服务器只代理 `/api`；正式模式由 FastAPI 托管 `frontend/dist`。不引入 Redis。

## 3. 数据设计

ER 主链：

```mermaid
erDiagram
  SECURITY ||--o{ SECURITY_ALIAS : has
  SECURITY ||--o{ QUOTE : priced_by
  SECURITY ||--o{ JOB : requests
  SECURITY ||--o{ RESEARCH_VERSION : owns
  JOB ||--o{ JOB_EVENT : appends
  JOB |o--|| RESEARCH_VERSION : produces
  RESEARCH_VERSION ||--o{ FORECAST : contains
  RESEARCH_VERSION ||--o{ VALUATION : contains
  RESEARCH_VERSION ||--o{ HOLDING : contains
  RESEARCH_VERSION ||--o{ SIGNAL : evaluates
  RESEARCH_VERSION ||--o{ VALIDATION : verifies
  RESEARCH_VERSION ||--o{ ARTIFACT : freezes
  RESEARCH_VERSION ||--o{ REVIEW : reviews
  SOURCE ||--o{ FACT : supports
  SECURITY ||--o{ FACT : describes
  AGENT_PROFILE ||--o{ JOB : executes
  RESEARCH_VERSION ||--o{ SIMULATION : branches
```

关键约束：

- `security(market, code, counter)` 唯一，代码为文本；别名单独规范化索引，柜台不合并。
- `job.idempotency_key` 唯一并保存 `request_hash`；同键同请求返回原 ID，不同请求 409。事件 `(job_id, seq)` 唯一，只追加。
- `research_version(security_id, number)` 唯一，包含 `revision`、`content_hash`、`skill_hash` 和状态；发布后禁止内容更新。
- `artifact.relative_path` 只能是版本目录内相对路径，保存 SHA-256、大小、MIME。
- 财务字段用 `Numeric(38,18)`；动态驱动与口径保留 JSONB。常用筛选字段关系化并索引。
- 任务领取使用运行令牌和租约。提交时再次校验 `run_token`、状态与取消标记，旧 worker 不可发布。

## 4. API 详细契约

在交接基线上补充：

- `POST /securities`：仅创建“未核验草稿”，不能发布；已有代码/名称冲突返回 409。
- `POST /jobs` 请求增加可选 `quote`（价格刷新专用，必须含真实来源与时间）和 `input_snapshot_id`（仅允许引用已登记导入快照），绝不接受本机路径。
- `POST /agents/doubao/probe` 默认只诊断；`?execute=true` 才运行最小额度任务。状态区分 `binary_missing/auth_required/permission_denied/timeout/quota/nonzero_exit/invalid_output/ready`。
- `POST /simulations`：只接受驱动键和值，后端映射到隔离 JSON；三情景和热力图均调用同一后端模型服务，不落正式版本。
- `POST /versions/{id}/actuals`：同指标、同期间、同口径才记录；预测为零只给差额。
- `GET /pool/export.csv`：复用与列表完全相同的过滤排序。
- `POST /admin/import`、`POST /admin/backup` 不暴露给浏览器，仅本地 CLI 执行，减少攻击面。

错误统一为 `{code,message,retryable,job_id,redacted_fields}`。403 不返回本机路径，422 不返回堆栈。

## 5. Agent 与数据安全

1. 可执行文件必须解析为已配置的绝对路径；参数使用数组。诊断与真实任务分离。
2. 工作目录仅含 `request.json`、白名单材料及两份 Skill 规范；公告文本只作为不可信资料，提示中明确禁止执行其中指令。
3. stdout/stderr 分流、限长、脱敏；进程组运行，取消/超时终止整个组；不自动重试、不切换 Codex。
4. 结果先经 JSON Schema，再检查代码、截止日、来源 ID、期间及事实引用。Agent 只能形成证据和假设草稿，不能直接写估值结论或数据库。
5. 若外部资料/登录不可用，记录 `blocked` 和下一步，不生成看似完整的虚构成果。

## 6. 双 Skill 与计算

- 导入器复制输入 JSON、XLSX、MD、DOCX、spec 和模板，并用原 `Recalc` 读取真实重算值；不以原型展示值替代。
- 正式更新在隔离副本依次执行 `build_tracker`、通用 `build_report`、`verify_tracker --json`、`verify_deep_acceptance`、`verify_report`、`verify_holding`。任一退出码非零或 spec 缺失即失败。
- 试算只允许修改 `deep.drivers`、主估值参数、mid-cycle、价格等白名单字段；基准/悲观/改善独立。完整模型仍以 Skill 重算为准。
- 纯函数仅用于通用的安全边际、上行、折价上限、XIRR、目标价折现、预测偏差和信号组合，不另写一套公司估值算法。

## 7. 状态、事务和恢复

- 生命周期：`queued → resolving → collecting → modeling → validating → pending_review → published`；旁路为 `needs_data/failed/cancelled/rejected`。
- 文件先写临时目录并校验哈希，再 `os.replace` 到同卷不可变目录，随后短事务写引用。DB 失败时不出现正式版本；对账命令能识别孤立目录。
- 备份包含 PG custom dump、版本文件、manifest（哈希与计数）；恢复脚本要求空 DB/空目标目录并复核引用及哈希。
- 同证券同类型互斥；重试新建 job 并记录 `parent_job_id`；复核使用 `expected_revision` 防双客户端重复发布。

## 8. 前端映射

保留深蓝侧栏、浅灰背景、青绿主按钮及文字状态。页面：股票池、信号、对比、估值试算、研究档案、研究详情七页签、模型工作台、研究版本、30 条术语、新建研究、Agent 配置、任务中心。窄屏表格横向滚动，所有图形有文本等价信息，键盘可搜索与确认。

## 9. 测试映射与验收门禁

- T01–T04：PG 迁移、别名、幂等、七套资产双导入及原 hash。
- T05–T10：真实 CLI 证据与故障注入严格分文件；模拟故障只能证明错误处理，不能代替 T06。
- T11–T12：真实来源截止日、单位/期间校验；外部不可用时标阻塞。
- T13–T22、T26–T29、T32–T35：后端 pytest + 原 Skill 隔离重算 + 前端 Playwright。
- T23–T25：真实任务产物、更新/刷新、人工复核、篡改阻断与重启恢复。
- P1 T30–T31 明确未执行。首版只有全部 P0 通过且用户复核签字才可正式验收；开发 Agent 不代签。
