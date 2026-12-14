# 研序第一期整改与详细设计

日期：2026-12-13  
运行 ID：`phase1-20261213-r1`  
范围：22 号复核问题、21 号方案 A0–A3 与 A01–A09。未实施第二期存量财务修复、自动行情、Excel 替换或多 Agent 扩展。

## 1. 基线与保护边界

- 正式库 `yanxu` 全程只读，保持 `20261213_0003`、18 张业务表、8 个已发布版本、51 份正式成果；0004 只在隔离库演练，未直接上线。
- 原 `投资/.skills`、公司目录、`var/versions` 正式成果不改写。Skill 输入先复制到隔离运行目录，再重定向输出路径。
- 每个 pytest 进程创建独立 `yanxu_test_<运行号>` 数据库和 `var/test-runs/<运行号>`，真实执行 Alembic，结束后清理临时数据库。
- 浏览器使用独立数据库、独立成果副本及 `REAL_SKILL_NO_AI_NO_FIXTURE`；没有调用固定 Agent 冒充豆包，也没有在快照链调用 AI。
- 最终复核：`baseline-after.log` 与升级前数量一致；`original-assets.log` 为 38/38 文件哈希通过、无错误。

## 2. 复核问题根因与代码修复

### 2.1 空库迁移重复建列

**根因**：0001 动态导入当前 ORM 并 `create_all`，空库提前得到 0003 的 `review.details`，随后 0003 再次添加同列；测试又用 `Base.metadata.create_all` 绕过迁移链。

**修复**：

- 新增 `app/frozen_0001.py`，冻结 0001 的 18 张历史表，不包含后续字段。
- `20261212_0001_initial.py` 只使用冻结结构；0004 仅追加，不修改历史版本摘要。
- `tests/conftest.py` 改用真实 Alembic `upgrade head`，每个测试进程独立建库。
- `scripts/phase1_migration_acceptance.py` 实际执行空库升级、0003 副本升级、回退、二次升级、备份恢复和结构对账，禁止 stamp 或吞异常。

### 2.2 试算目标年化未进入原模型

**根因**：试算 API 只把 `target_return` 写入摘要和请求配置，没有同步原 Skill 的 `deep.holding.target_irr`；旧缓存还可能命中错误契约结果。

**修复**：`api/simulations.py` 在独立输入副本中同步目标年化，三情景、中心格、25 格和四角共用同一入口；缓存引擎版本升级为 `skill-v1.1+simulation-contract-v4`。测试将 API 结果与另一次原 Skill 独立重算对照，并逐笔反算最高买入价对应 XIRR，绝对误差不超过 0.0001。

### 2.3 旧版门槛读数不一致

**根因**：详情使用兼容默认值，股票池保留原值，CSV 又取另一字段；缺失门槛可能被当成确定失败或空值。

**修复**：`normalize_summary` 统一按“发布摘要 → 可追溯任务 → 冻结输入”解析目标年化和要求安全边际，并返回 `threshold_sources`。无法确认时为 `null`，不伪造通过或失败；详情、股票池、筛选、CSV 和当前状态共用该契约。

### 2.4 模型工作台异步覆盖用户输入

**根因**：详情请求晚于用户编辑或其他版本请求返回时，旧响应直接重置表单；试算响应也可能覆盖新版本。真实浏览器进一步发现：首次版本清单返回前就允许输入，随后 `choose()` 清空字段触摸标记，慢详情因此覆盖早期编辑。

**修复**：`ModelWorkbench.vue` 使用加载序列、版本标识、编辑序列和字段级触摸跟踪。首次加载保留清单返回前的用户编辑，只有主动切换版本才重置触摸状态；乱序详情整体丢弃，慢响应跳过用户已编辑字段，试算期间改参数或切换版本时旧响应不覆盖当前表单。浏览器同时校验点击前表单和实际请求体，验证非默认目标、汇率和派息率确实提交。

### 2.5 价格刷新污染正式研究

**根因**：旧 `price_refresh` 仍走完整构建和 `_save_calculated`，价格变化可能形成新正式版本和报告，无法同时保留“发布时”和“当前评估”。

**修复**：新增 `market_snapshot` 与 `valuation_snapshot`，Worker 使用 `SkillService.calculate` 只重建工作簿和现金流，不调用 AI、不运行报告生成器、不写正式研究表。旧 `price_refresh` 仅保留兼容入口并在界面明确标记。

### 2.6 新旧摘要数值类型导致股票池 500

**修复前证据**：真实浏览器在快照确认后访问股票池，`GET /api/v1/pool` 返回 500，堆栈为 `float` 与 `str` 比较；见 `a08-browser-failure-pool-500.log`、`a08-pool-500-server.log`。

**根因**：历史 JSON 摘要保存数字字符串，新快照保存浮点数，默认按安全边际排序时直接混合比较。

**修复**：`numeric_summary` 在统一读取边界转换约定数值字段，快照当前状态与正式发布摘要共用；股票池排序对数值字段再显式转换为 `float`。新增历史数字字符串与新数值混合排序及 CSV 回归，不使用字符串排序替代数值排序。

## 3. A0–A3 数据与事务设计

### 3.1 表和约束

0004 新增一张业务表 `valuation_snapshot`，并复用 `quote/job/review/signal/job_event`：

- `signal.snapshot_id`、`review.snapshot_id` 可空；历史正式信号和正式审核显式过滤空快照记录。
- 复合外键保证版本、报价、快照属于同一证券；每个版本至多一条 `effective` 快照。
- 同一标的同时最多一个活动快照任务；报价 `request_hash` 唯一，规范化请求另有内容指纹。
- `Security.snapshot_read_enabled/snapshot_write_enabled` 控制按标的灰度读写。
- 保留报价时间、来源状态、评估日、输入哈希、公式版本、Skill 哈希、失效原因和修订号。

### 3.2 快照生命周期

`queued → running → pending_review → effective / rejected`；另保留 `cancelled / superseded / invalidated`。

1. 创建任务时只接受最高编号已发布版本，检查写开关、报价来源及幂等键。
2. Worker 在事务外复制基线输入，只改本次报价/汇率并调用原 Skill 重算。
3. 提交时按 `job → security → version` 加锁，重查最新基线、运行令牌、报价证券与时序。
4. `make_summary` 保存三情景逐笔现金流、最高买入价目标 XIRR、汇率、退出日和原准入规则；三项现金流未核验时相关数字置空且禁止确认。
5. 人工确认再次加锁并复核基线、任务状态、修订号、计算有效性、迟到报价和同时点冲突。快照、旧快照替代、信号、审核和事件在同一事务提交。
6. 新财报发布按同一锁序使旧有效快照失效；取消或接管后的旧 Worker 无法提交。

同方向重复确认/驳回幂等返回，反向操作返回 409。同键异参返回 409，同内容异键及并发请求返回同一任务，不重复建报价、快照、信号或审核。

### 3.3 读取有效性

当前读取顺序为：最新发布版 → 该版本有效快照 → 标的方法开关 → 读取日有效性 → 股票池/信号/筛选/CSV。

即使 Worker 停止，跨日、来源异常、关键证据过期、现金流或目标 XIRR 未核验、汇率缺失、准入规则缺失、非正主锚、已到/超过退出日都会撤销当前资格。失效只影响当前读数，不修改正式发布摘要。

## 4. 接口和前端字段契约

| 接口/字段 | 语义 |
|---|---|
| `POST /jobs`，`kind=market_snapshot` | 返回 `job_id`、兼容语义 `version_id`（正式新版本，快照任务为空）及任务详情中的 `snapshot_id` |
| `GET /snapshots/{id}` | 快照状态、修订号、报价、研究日/评估日、输入与公式哈希、完整计算摘要 |
| `POST /snapshots/{id}/review` | 人工确认或驳回；使用 `expected_revision`，同方向幂等、反向冲突 |
| `GET /securities/{id}/current` | `published`、`current`、`snapshot`、`read_enabled`；发布与当前数据不拼接 |
| `POST /securities/{id}/snapshot-mode` | 按标的设置 `read_enabled/write_enabled`，记录保留 |
| 股票池/CSV | `research_as_of`、`quote_at`、`evaluation_as_of`、`current_source`、统一门槛及当前指标 |
| 研究详情 | `current_state`、`snapshots`、`snapshot_reviews`；正式 `signals/reviews` 排除快照记录 |

前端在新建研究、任务中心、研究详情、股票池、信号页和 CSV 展示快照任务/ID、研究日、报价时间、评估日、来源和失效原因；研究详情并列“发布时 / 当前评估”。「综合开仓资格失效」与「快照记录已生效」是两个不同状态，不互相替代。

## 5. 回退与运维

- 日常回退关闭标的快照读写即可回退到正式发布数据，快照和审核不删除。
- 数据库回退只允许在已备份隔离副本执行 0004→0003；该操作会删除快照结构，不能替代日常灰度开关。
- `phase1_e2e_server.py --reuse <运行目录>` 复用同一隔离数据库真实重启，用于验证待确认任务、有效快照、开关及正式版本在重启后保持一致。
- 完整操作见 `09-operations.md` 第 7–8 节；真实豆包 CLI 认证仍单列于 `20-external-cli-status.md`。

## 6. 证据索引

- 迁移：`a01-migration.json`、`a01-migration-result.log`
- 真实快照：`a02-snapshot.log`
- 控制/并发/有效性：`phase1-controls.log`
- 目标 XIRR：`a06-target-xirr.log`
- 三模型矩阵：`a06-three-model-matrix.log`
- 后端回归：`backend-regression.log`
- 前端：`frontend-unit.log`、`frontend-build.log`
- 浏览器：`a08-browser.log`、`e2e/browser-results.json`、`e2e/restart-pre.json`、`e2e/restart-post.json`
- 修复前失败：`a08-browser-failure-pool-500.log`、`a08-pool-500-server.log`、`a08-browser-failure-early-edit-race.log`、`a08-early-edit-race-context.md`
- 执行策略证据：`a06-matrix-stalled.log`、`a06-income-30min-timeout.log`、`a06-cyclical-30min-timeout.log`、`a06-growth-30min-timeout.log`、`a08-browser-failure-heatmap-timeout.log`；这些均为未通过记录，最终矩阵改为顺序全量重算，不减少任何验收项
- 数据保护：`baseline-before.log`、`baseline-after.log`、`original-assets.log`

各项最终通过、失败或外部阻塞状态以 `24-phase1-test-report.md` 和 `25-phase1-acceptance.md` 为准。
