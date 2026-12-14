# 研序运行与恢复手册

更新：2026-12-13。默认平台为 macOS Apple Silicon，服务仅绑定 `127.0.0.1`，不应对局域网或公网开放。

## 1. 目录与隔离边界

项目根为 `/Users/zhaoxiang/Documents/project/投资/investment-app`。以下路径均在项目内：

- `.venv`：Python 3.14 虚拟环境；`backend/requirements.txt` 锁定依赖。
- `frontend/node_modules`、`tools/node_modules`：前端、测试和豆包 CLI 依赖。
- `frontend/.npmrc`、`tools/.npmrc`：npm 缓存指向项目 `var/cache/npm-*`，不使用全局 prefix。
- `var/agent-home`：Agent 的 HOME、XDG 配置/数据/缓存和 CLI 运行时。
- `var/playwright-browsers`：Playwright Chromium 与 FFmpeg。
- `var/jobs`、`var/simulations`、`var/versions`：任务、试算和不可变版本成果。
- `var/backups`、`var/restore-drill`、`var/logs`、`var/run`：备份、恢复演练、日志和 PID。

不使用全局 pip/npm 安装，不修改原 `投资/.venv`，不自动读取其他项目的 Agent 配置。原 `投资/{公司}` 与原 `.skills` 只读；任务先复制输入再重写输出路径。PostgreSQL 使用独立库 `yanxu`、`yanxu_test`，迁移和恢复演练另用专用库。

## 2. 首次安装

要求本机已有 Python 3.14、Node.js 20+、PostgreSQL 14+ 和可用的 `createdb/pg_dump/pg_restore`。PostgreSQL 客户端不在 PATH 时，将其 `bin` 加入命令环境。

```sh
cd "/Users/zhaoxiang/Documents/project/投资/investment-app"
python3.14 -m venv .venv
PIP_CACHE_DIR="$PWD/var/cache/pip" .venv/bin/pip install -r backend/requirements.txt
cd frontend && npm ci && cd ..
cd tools && npm ci && cd ..
./scripts/install_cli_runtime.sh
cd frontend
PLAYWRIGHT_BROWSERS_PATH="$PWD/../var/playwright-browsers" npx playwright install chromium
cd ..
```

数据库初始化与既有成果导入：

```sh
createdb yanxu
createdb yanxu_test
cd backend
YANXU_DATABASE_URL=postgresql+psycopg://zhaoxiang@127.0.0.1:5432/yanxu ../.venv/bin/alembic upgrade head
YANXU_DATABASE_URL=postgresql+psycopg://zhaoxiang@127.0.0.1:5432/yanxu PYTHONPATH=. ../.venv/bin/python -m app.import_legacy
cd ..
```

导入器按输入内容哈希去重；五套正式样本、一套周期演示和一套合成样本分开标识。原始文件保护核验：

```sh
.venv/bin/python scripts/verify_original_assets.py
```

## 3. 启动、停止与诊断

```sh
./scripts/start.sh
# http://127.0.0.1:30170
./scripts/stop.sh
```

`start.sh` 先执行 Alembic 升级，再以项目独立 PID 启动 API 和串行 Worker。日志位于 `var/logs/api.log`、`var/logs/worker.log`。仅当 PID 文件对应进程命令仍属于本项目时，`stop.sh` 才会停止它。

豆包 CLI 诊断和官方登录：

```sh
./scripts/doubao.sh --version
./scripts/doubao.sh login
```

登录需要用户完成官方交互及本机安全存储授权。应用不会收集或代填账号、密码、验证码。未登录时任务以 `auth_required` 失败，不切换 Codex，不生成伪造报告。成功登录后在「Agent 配置」先运行安装诊断，再显式执行最小真实任务。

## 4. 测试

测试框架每次自动创建 `yanxu_test_<运行号>` 独立数据库和 `var/test-runs/<运行号>` 目录，通过真实 Alembic 升级建表，结束后删除临时数据库。不要手工指定正式库，也不要把测试 `YANXU_VAR_DIR` 指向正式成果目录。

```sh
cd backend
PYTHONPATH=. ../.venv/bin/python -m pytest tests -m "not external" -q
cd ../frontend
npm test
npm run build
PLAYWRIGHT_BROWSERS_PATH="$PWD/../var/playwright-browsers" npm run test:e2e
cd ..
.venv/bin/python scripts/specialist_simulations.py
```

真实外部用例必须单独执行；只有真实 CLI 返回有效结构化结果才能通过：

```sh
cd backend
YANXU_DATABASE_URL=postgresql+psycopg://zhaoxiang@127.0.0.1:5432/yanxu_test \
YANXU_VAR_DIR="$PWD/../var/test" YANXU_AGENT_HOME="$PWD/../var/agent-home" \
PYTHONPATH=. ../.venv/bin/python -m pytest tests/test_external_cli.py -q
```

浏览器报告在 `evidence/e2e`，后端 JUnit 和文本日志在 `evidence/tests`，截图在 `evidence/screenshots`。

## 5. 备份与恢复

备份包含 PostgreSQL custom dump、版本成果包和 SHA-256，不包含 Agent 认证、cookies、缓存或浏览器：

```sh
./scripts/backup.sh
```

恢复到**新的空数据库和新目录**，脚本拒绝覆盖既有成果目录：

```sh
createdb yanxu_restore_test
./scripts/restore.sh \
  "var/backups/备份时间戳" \
  "postgresql+psycopg://zhaoxiang@127.0.0.1:5432/yanxu_restore_test" \
  "var/restore-drill/新目录"
```

恢复后自动比对版本、任务和成果数量，并逐文件校验 SHA-256。正式恢复前应先停止 Worker，确认无活动任务，再按变更流程替换目标库；本脚本不自动覆盖正式库。

## 6. 日常操作边界

- 价格刷新必须提供真实价格、报价时间、来源标题和 URL；不调用 AI，保留原研究日和财务日期。
- 财报更新依赖真实 Agent 证据与基线，不能把证据草稿直接发布为完整模型。
- 模型工作台只写试算记录，不修改正式版本；中心格与三情景使用同一原 Skill 重建及 formulas 重算。
- 发布必须有人填写理由；系统核验版本修订号、验收状态和成果哈希。双击或双客户端只允许一次状态迁移。
- 演示、合成、缺数据、模型不适用及被阻断版本不能进入正式开仓结论。

## 7. 行情估值快照

「新建研究」选择「行情估值快照（不调用 AI）」，录入真实价格、香港报价时间、来源名称和 HTTPS URL。系统只基于该标的最高编号已发布版本重算原 Skill 工作簿，不生成新研究版本、正式预测、正式估值、持有期或研究报告。

- `pending_review`：计算完成，等待人工核对报价、主锚、逐笔现金流和目标 XIRR。
- `effective`：人工确认完成；股票池、信号、CSV 和研究详情共用这条当前评估。
- `rejected`：人工驳回，保留审核理由，不替换既有有效快照。
- `superseded`：被较新有效快照替代；`invalidated`：新财报版本发布或开关/规则使其失效。
- 跨日、报价来源异常、关键证据过期、现金流/汇率/规则缺失、非正主锚或已到退出日，读取时撤销当前资格；不需要 Worker 在线，也不篡改发布时摘要。

快照确认与驳回在研究详情「发布时 / 当前评估」区域完成。重复同方向操作幂等返回，反向操作、旧修订号、旧基线、迟到报价和同时点冲突报价均返回冲突。模型工作台仍只保存 `simulation`，不会确认快照。

## 8. 灰度、迁移、回退与重启

按标的灰度开关位于快照任务表单：关闭写入后不能新增任务；关闭读取后页面、股票池、信号和 CSV 回退到正式发布数据，快照及审核记录不删除。重新开启后仍只选择当前最高编号已发布版本的有效快照。

0004 迁移只追加快照结构和关联字段，不回填历史财务或现金流。正式升级前必须完成备份、隔离副本升级和回退演练，并经用户明确批准；开发和验收脚本不得直接升级 `yanxu`。隔离演练命令：

```sh
.venv/bin/python scripts/phase1_migration_acceptance.py
```

应用层回退优先关闭快照读写，不需要回退数据库。确需数据库回退时，只能在已备份的隔离副本执行 `alembic downgrade 20261213_0003`；0004 回退会删除快照表及其关联，不得把它当作保留快照的日常开关。恢复后重新执行升级、文件哈希和 SQL 数量对账。

隔离浏览器环境及同目录真实重启：

```sh
.venv/bin/python scripts/phase1_e2e_server.py --keep-runtime
# 停止该隔离进程后，复用同一数据库和运行目录：
.venv/bin/python scripts/phase1_e2e_server.py --reuse "var/e2e-phase1/<运行目录>"
```

重启后核对任务、快照、审核和有效状态；旧 Worker 的 `run_token` 已失效时不得提交。正式服务启停仍只使用 `scripts/start.sh` / `scripts/stop.sh`，不要用隔离脚本替代。

多套隔离验收可用不同端口并行，各自仍有独立数据库和成果目录：

```sh
.venv/bin/python scripts/phase1_e2e_server.py --port 8002
.venv/bin/python scripts/phase1_e2e_server.py --port 8003
# Playwright 对应设置 YANXU_E2E_BASE_URL=http://127.0.0.1:8002 或 8003
```

## 9. 第一期回归与证据再生成

所有命令均在项目根目录执行，Python 只使用项目 `.venv`，前端依赖和 Playwright 浏览器只使用项目目录。后端回归按文件拆成独立进程和数据库，每组有 15 分钟上限；三模型无缓存矩阵每组包含 32 次真实重算，顺序执行且每组有 60 分钟硬上限，避免多组并发造成资源竞争，不能以减少格子或命中缓存缩短验收。

```sh
.venv/bin/python scripts/phase1_backend_regression.py
.venv/bin/python scripts/phase1_matrix_regression.py
cd backend && ../.venv/bin/python -m pytest -q tests/test_phase1_snapshots.py
cd ../frontend && npm run test && npm run build
```

主浏览器、旧版兼容和真实重启分别使用 `playwright.phase1.config.ts`、`playwright.phase1-legacy.config.ts`、`playwright.phase1-restart.config.ts`。重启测试首次启动需加 `--keep-runtime`，以 `YANXU_RESTART_PHASE=pre` 生成有效和待确认快照并关闭读写，停止服务后用 `--reuse` 重启，再以 `YANXU_RESTART_PHASE=post` 验证恢复、开启和驳回。

最终执行表与证据哈希清单只能在 A01–A09 的实际日志和 JSON 全部齐备后生成；缺少任一必需结果时脚本会报错，不会自动签通过：

```sh
.venv/bin/python scripts/phase1_execution_report.py
```

输出为 `tests/execution-phase1-2026-12-13.csv` 和 `evidence/phase1-20261213-r1/manifest.json`。历史失败日志一并纳入清单，不能用最终通过日志覆盖缺陷复现证据。
