# 研序 · 个人股票研究与投资决策系统

## 当前入口与精简交付

当前阶段为**第零阶段：AI 研发效率与工程治理**。第一、二期功能及整改已有隔离验收记录，但后续独立复核仍保留 **P0-03 存量财务混合补录“部分通过”**、**P0-04 复盘金额单位“阻塞”**，0007 对非空历史复盘数据的币种/单位迁移仍待专项验证；早期 L4 通过记录不能覆盖这些结论。正式库保持原版本并暂缓上线。不要把下文历史任务当作本轮新需求。后续业务排期只读[统一迭代计划](docs/27-integrated-iteration-plan.md)。

- 新会话标准启动指令：**“先读 investment-app/AGENTS.md 和 docs/project-context.md，再按本次任务用 docs/module-index.md 定位代码；默认增量开发与 L2 定向测试，完成后立即停止。”** 当前客户端是否自动加载 `AGENTS.md` 未确认，因此新任务首句保留此指令。
- [AI 开发规范](AGENTS.md) · [当前项目上下文](docs/project-context.md) · [模块索引](docs/module-index.md)。
- 统一开发入口：`./scripts/dev.sh doctor|status|changes|impact|verify|errors|cleanup|summary`，任务续作见 `./scripts/dev.sh task --help`。
- 默认增量开发、局部分析，按需读取相关函数与测试；不重复设计、不重复执行仍有效的测试、不重复生成文档。测试选择与资源回收规则见下方“四级验收测试”。

## 历史交接规则（保留备查）

### 交付方式

后续每次开发迭代只维护一份人工编写的 Markdown，建议放在 `evidence/<run_id>/review.md`。直接写结论、变更范围、验收表和遗留阻塞，失败项给出复现及修复条件。建议使用下表，缺证据标记未验证。

| 用例 | 结果 | 预期与实测差异 | 证据相对链接 |
|---|---|---|---|
| Axx | 通过 / 未通过 / 未执行 / 外部阻塞 | 一句话 | 对应用例日志或报告 |

- pytest、Playwright、SQL、前端构建输出直接留在同一运行目录，记录源码版本或哈希。日常开发只复测受影响路径，最终签收对同一版代码完整执行要求的用例。报告按用例读结果，禁止用总通过数推定每一项通过。
- 取消重复手写整改报告、测试报告、验收报告、交接提示词、逐项 CSV 和 Word/PDF。仅在接口、迁移或运行方式变化时增量更新对应长期文档。保留历史档案和原始证据。此精简规则仅适用于软件迭代交付，不改变标的研究成果物。

## 第一期数据架构升级

[数据结构与数据流升级方案](docs/21-data-architecture-roadmap.md) · [只读基线核对 SQL](docs/21-data-baseline.sql) · [第一期执行指令](docs/22-phase1-doubao-prompt.md)

第一期已在隔离环境实施 A0–A3。下方是开发方当时的交付记录，后续签收以独立复核问题的修复和复测结果为准。

- [第一期整改与详细设计](docs/23-phase1-remediation.md)
- [第一期测试报告](docs/24-phase1-test-report.md) · [第一期验收报告](docs/25-phase1-acceptance.md)
- [第一期逐项执行表](tests/execution-phase1-2026-12-13.csv) · [第一期证据清单](evidence/phase1-20261213-r1/manifest.json)

## V1.0 本地实施入口

本项目已按 V0.4 交互基线实现 Vue 3 + FastAPI + PostgreSQL，代码、依赖缓存、CLI 运行时、浏览器、测试证据及新生成成果均隔离在本目录。原始 `投资/{公司}` 与两个 Skill 只读。

- 启动：`./scripts/app.sh start`（默认隔离模式与端口 30170），打开 `http://127.0.0.1:30170`；停止：`./scripts/app.sh stop`；查看：`./scripts/app.sh status`。
  - 端口与模式只在一处指定：`YANXU_PORT=30170 YANXU_MODE=isolated ./scripts/app.sh start`，或 `--port/--mode` 参数覆盖；后端 CORS 与前端开发代理都从这个变量派生。
  - `./scripts/start.sh` 是正式库模式的兼容入口（等价 `--mode formal`，会执行迁移，不要用于隔离验收）。
- 官方豆包登录：`./scripts/doubao.sh login`；版本检查：`./scripts/doubao.sh --version`。
- 登录只需做一次：所有启动脚本（`phase1_e2e_server.py`、`phase12_e2e_server.py`、`round3_e2e_server.py`、`start.sh`）统一把 `YANXU_AGENT_HOME` 指向工程级 `var/agent-home`（由 `scripts/agent_home.py` 保证目录骨架与钥匙串软链），新建隔离运行目录不再需要重新扫码。清理 `var/agent-home` 或换机器后需重新登录一次。
- 运行手册：[docs/09-operations.md](docs/09-operations.md)。
- 测试与缺陷证据：[docs/10-test-report.md](docs/10-test-report.md)、[docs/11-defects.md](docs/11-defects.md)。
- 首轮验收：[docs/12-acceptance.md](docs/12-acceptance.md)；第二轮整改与验收：[docs/14-round2-remediation.md](docs/14-round2-remediation.md)、[docs/15-round2-acceptance.md](docs/15-round2-acceptance.md)。真实 Agent 未登录的阻塞不会被记为通过。

## 四级验收测试

统一入口为 `scripts/test.sh`，默认 L2 增量；每次只生成一个运行目录，内含 `summary.md`、`result.json` 和原始日志。

1. `scripts/test.sh l1`：快速单元测试，目标 1 分钟内。
2. `scripts/test.sh l2 [--changed 路径]`：按 `scripts/test-map.json` 选择受影响用例，目标 3 分钟内；影响不明自动扩大，不直接全量。
3. `scripts/test.sh l3`：整改专项与关键真实浏览器联动，目标 15 分钟内。
4. `scripts/test.sh l4`：完整后端、前端和关键浏览器验收，仅发布前、重大底层变更或测试体系最终验证时执行。

日常只运行一次 `scripts/test.sh`，无需依次执行四级。已有验收运行时拒绝重复启动。无变更时仅普通单测可复用通过证据。新的 L4 始终完整执行。

失败或中断后，当天重复原命令可继续上次同级验收。只保留输入指纹、范围和证据校验通过的步骤。后端断言失败且 JUnit 完整、无错误和跳过时，仅重跑失败文件。需要构建和迁移时始终实跑。摘要列出续跑来源，`--no-reuse` 强制从头执行选定范围。

pytest、浏览器临时服务和迁移演练退出后自动回收本次隔离库和临时文件，保留验收日志。异常中断的资源由下次验收收尾清理。用 `.venv/bin/python scripts/test_resources.py` 预览，附加 `--apply` 执行。历史无标记数据需另加 `--historical`。有连接、其他所有者的数据库及显式 `--keep-runtime` 环境会保留。日常应用通过 `scripts/app.sh` 使用持久隔离环境。

后端 markers 包含 `unit`、`integration`、`database`、`model`、`slow`、`external`。禁止删除测试、降低断言、隐藏失败或以缓存替代必要的真实模型计算。

## 原交接材料

2026-12-12　交接基线 V0.4　目标平台 macOS Apple Silicon，单人本地使用，港股研究。

**授权工作目录选上一级「投资」**，以便读取同级的 .skills、requirements.lock、各标的目录。应用源码、迁移、测试和新数据均放在 investment-app 下。现有跟踪表、个人研究输入和报告只读。当前已有离线原型和两套研究脚本，正式前后端、数据库及 Agent 调用待实现。

## 直接交给豆包工作的任务

> 在当前投资工作区先读 investment-app/README.md 及其链接材料。以原型 V0.4 和双 Skill 为基线，按阶段完成详细设计、编码、数据库迁移、联调、自动化测试及验收。先接豆包 CLI，第三阶段完成真实非交互调用，第四阶段贯通双 Skill，第五阶段再接 Codex。不要只给方案。保留原始研究资产，在独立任务目录工作。优先交付一个真实标的从输入名称或代码、证据采集、计算验收到 PostgreSQL 归档、重启可查的完整流程。逐条执行测试用例，保留脱敏证据与失败记录。遇登录、外部授权或数据源障碍时明确记录，继续其余可完成工作。不得用模拟结果代替真实联调。完成后提供启动命令、迁移与恢复指引、测试结果、已知限制和可复核的验收报告。不要将本说明理解为向外部服务上传整库或个人仓位的授权。

## 阅读顺序

1. [产品需求及范围](docs/01-requirements.md)
2. [可运行原型](prototype/index.html) 与 [页面说明](docs/02-prototype.md)
3. [实施方案与里程碑](docs/03-plan.md)
4. [技术设计与接口约定](docs/04-design.md) 和 [结构化结果契约](docs/research-result.schema.json)
5. [测试用例与需求追踪](tests/cases.md) 及 [可填写执行表](tests/execution.csv)
6. [交接验收结果](docs/05-acceptance.md) 和 [正式验收模板](docs/06-release-template.md)

## 工作区导航

| 相对路径 | 内容 |
|---|---|
| [跟踪规范](../.skills/hk-stock-tracker/SKILL.md) | 数据结构、计算、信号与模型验收 |
| [深研规范](../.skills/hk-deep-research/SKILL.md) | 证据、商业洞察、报告同步 |
| [脚本入口](../.skills/hk-stock-tracker/scripts/update_company.py) | 更新流程，可能覆盖原件，只在隔离副本执行 |
| [重算库](../.skills/hk-deep-research/scripts/recalc.py) | 读取工作簿重算后的字段 |
| [环境锁](../requirements.lock) | 旧模型依赖。新应用单独锁定环境 |
| [保利物业](../保利物业/) / [中国移动](../中国移动/) / [中国食品](../中国食品/) / [青岛啤酒股份](../青岛啤酒股份/) | 收息和消费类参考 |
| [网易](../网易/) / [中海油](../中海油/) / [示例收息公司](../示例收息公司/) | 成长、周期演示、合成测试样例 |

请先在本地打开 prototype/index.html。查看「Agent 配置」「新建研究」「任务中心」。旧截图分别来自不同版本，交互行为以 HTML 为准。正式开发请保留 prototype/ 用于对照。
