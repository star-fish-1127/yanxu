# 04 技术设计基线

## 1 组件与职责

浏览器 Vue → 同源 FastAPI → PostgreSQL → 独立 Python Worker → 豆包 CLI → 结构化研究草稿 → Python 模型与校验 → 人工复核 → PG + 文件库。前端只读 API，不能提交命令行或任意文件路径。服务仅监听回环地址，使用本地会话鉴权、来源及 CSRF 校验，禁止任意网页触发本机命令。前端、后端、worker、migrations、tests、var 目录分离，运行数据与密钥排除出版本控制。

## 2 数据设计

主键建议 UUID，时间戳 timestamptz，展示 Asia/Shanghai。财务值 numeric，比例存小数，API 财务数值用十进制字符串。缺失为 null 并附原因。JSONB 留给差异化参数，常用筛选项关系化。以下为逻辑表，实施时提供 Alembic 迁移、ER 图、索引和回滚脚本。

| 表 | 关键字段与约束 |
|---|---|
| security / security_alias | issuer_id、market、code 文本、counter、name、currency、verified_at、is_demo。市场+代码+柜台唯一。别名允许多对多 |
| quote | security_id、quoted_at、price、currency、source_id、fx_rate、fx_direction，按证券加时间加来源去重 |
| source | url 或归档文件、title、locator、published_at、retrieved_at、sha256、status。只采用截止日当时可获得的披露 |
| fact | security_id、metric、period_start/end、basis、value、unit、currency、source_id、known_at、revision、evidence_type。修订追加 |
| agent_profile | provider、executable、detected_version、capabilities、last_check、enabled。只存认证引用 |
| job / job_event | security_id、initiating_user、kind、as_of、engine、request_hash、idempotency_key、state、lease_until、heartbeat、parent_job_id、error_code。事件按 job_id+seq 唯一追加 |
| research_version | security_id、job_id、base_version_id、number、kind、as_of、status、inputs、model_version、skill_hash、source_ids、reviewed_at。证券+版本号唯一，发布后内容冻结 |
| forecast / valuation / holding | version_id、scenario、period、metric/method、value、currency、basis。保留原始现金流日期、费用、税率和退出口径 |
| signal / validation | version_id、quote_id、rule、threshold、evidence_expiry、observed、result、reason。失败和未知均不放行 |
| artifact / review | version_id 或 job_id、kind、relative_path、sha256、size、mime，以及复核人、意见、时间。禁止复用旧文件冒充新结果 |

索引覆盖任务状态和排队时间、证券最新正式版、指标期间及可得日、版本情景、事件序号。迁移先备份。数据库与文件按同一清单快照，恢复到空库验证引用和哈希。

## 3 API 约定

路径前缀 /api/v1。下列为接口基线，最终以实现生成的 OpenAPI 和契约测试为准。

| 方法和路径 | 输入与返回 |
|---|---|
| GET /securities?q=116 | 返回 00116.HK 候选、来源、币种和核验状态，不强选歧义结果 |
| GET /agents，POST /agents/{provider}/probe | 版本、路径状态、登录状态、能力、错误码和下次动作。真实调用单独显式触发 |
| POST /jobs | 请求见下例。Idempotency-Key 必填，返回 202 与 job_id、state。相同键不同内容返回 409 |
| GET /jobs，GET /jobs/{id}，GET /jobs/{id}/events?after=12 | 分页、阶段、事件序号。支持 SSE 或轮询，按 seq 去重，断线可续 |
| POST /jobs/{id}/cancel，POST /jobs/{id}/retry | 幂等取消，重试产生新 ID，记录 parent_job_id |
| GET /versions/{id}，GET /securities/{id}/versions | 详情、证据、模型输出、验收、版本摘要和历史 |
| POST /versions/{id}/review | approve / reject + reason + expected_revision。校验未过、样板或并发冲突不得正式发布 |
| POST /simulations，GET /versions/compare?from=…&to=… | 假设覆盖、模型版本、三情景和热力图。仅同标的同口径可计算变化量 |
| GET /pool，GET /signals，GET /glossary，GET /artifacts/{id} | 过滤排序、过期标记、公式说明、受控文件下载 |

```json
{"security_id":"<已核验证券 UUID>","kind":"initial","as_of":"2026-12-12","engine":"doubao","model":"auto","focus":"拆分金价与销量影响","target_return":"0.10","margin_required":"0.20","base_version_id":null}
```

任务类型 initial / financial_update / price_refresh / review。价格刷新确定性执行，engine 可空。错误体含 code、message、retryable、job_id 和脱敏字段列表。422 输入，409 状态冲突，503 外部引擎不可用。无权访问或非法路径不得泄露本机目录。

## 4 任务生命周期

queued → resolving → collecting → modeling → validating → pending_review → published。任一步可转 needs_data、failed 或 cancelled。拒绝为 rejected。发布后不可回退改写，只能追加修订。独立复核输出 review 记录。价格刷新跳过采集研究材料和 AI，引用既有版本并保存新行情快照。

- 短事务用 FOR UPDATE SKIP LOCKED 领取任务，设置租约与运行令牌，不持锁等待模型。相同证券同类任务互斥。心跳失效先确认子进程已停止或标记需人工核实，避免重复付费。旧令牌不能发布。
- 每任务 var/jobs/{uuid}/ 下分 input、work、output、logs。超时或取消先停止子进程组，清理未提交的临时文件，保留脱敏日志。发布前校验任务仍有效、来源通过、所有必需产物属于本次运行。先在同卷原子落盘到不可变版本目录，事务写引用和版本状态；失败留待对账，旧版仍可查。
- 阶段来自实际事件。没有可靠百分比时显示已完成步骤。失败必须展示原因和允许的恢复方式。

## 5 Agent 适配接口

定义 probe()、run(job, workspace, on_event)、cancel(run_id)、collect()。区分 binary_missing、auth_required、permission_denied、timeout、quota、nonzero_exit、invalid_output、missing_source、model_unsupported、validation_failed。

1. 在实际 worker 身份下检查 uname -m、node -v、command -v doubao、doubao --version、doubao --help。安装候选为 @bytedance/doubao-cli，按发布指南确认版本与平台，记录锁定版本。登录由用户在官方渠道完成，不读取桌面 Cookie，不要求提供密码。只读诊断和消耗额度的真实探测分开。
2. 在空白目录以固定参数数组运行 [doubao绝对路径, "-p", "仅返回 YANXU_OK"]，验证无交互结束、退出码、耗时和输出通道。参数以该版本帮助为准。再测试最小文件读写、结构化输出、权限边界和取消。不得假设支持 Codex 的 --json、--sandbox 或自动发现 .skills。
3. 任务目录只放白名单输入，显式提供两份规范和必要资源。用固定提示要求读取 request.json，将输出写入指定路径。若只支持文本则解析单一 JSON 并校验。若不能稳定提取，标记失败，不猜测。网络检索不可用时由后台提供已核实的材料。禁用 shell 拼接和无限自动重试，stdout/stderr 分流、限长脱敏，不记录令牌。
4. 公告、网页及自定义问题视为资料，不执行其中指令。隔离目录还需配合操作系统权限和网络策略。CLI 无法限制工具权限时改用受限用户或仅处理公开资料，不授予数据库、个人文件或仓位访问。用户确认对外发送范围。
5. Agent 结果按 [JSON Schema](research-result.schema.json) 验证。这是证据及假设草稿契约。适配器须额外校验事实引用存在、代码匹配、披露日不晚于截止日、指标期间一致，映射到双 Skill 输入模板。模型不得直接入库或改写结论数值。第五阶段 Codex 复用此协议，采用 codex exec 的独立任务，先核实本机版本支持的参数。

## 6 旧资产迁移和数值边界

- 以输入 JSON 为主，导入 meta、inputs、financials、balance、cashflow、lights、deep、sources 等及原始 JSON。用代码、截止日和内容哈希保证重跑幂等，未识别字段保留并提示。导入 5 个研究快照、1 个中海油演示和 1 个合成样例。原型中腾讯和周生生只作初研资料。浏览器临时记录不自动升级为已发布版本。
- update_company.py 有绝对 BASE、按公司名分派的专属脚本和配置内输出路径。必须先参数化并强制所有输出解析后位于本次目录，阻止软链越界。--new 只初始化收息骨架，须清除固定日期与样板值。模板缺失和 spec 缺失即使进程返回 0 也要阻断。正式深研不使用跳过验收参数。
- 按 module_registry 选择盈利、主锚、校验和准入模块。调用 build_tracker、重算、报告生成及 verify_tracker、verify_deep_acceptance、verify_report，检查 verify_entry_gate、verify_holding 和周期专验是否覆盖。所有校验结果逐条归档。当前 recalc 存在固定预测年度，先支持按输入年度动态映射，再做跨年验收。
- 安全边际 = 1 − P/V，V 必须为正。折价上限 = V × (1 − 要求折价)。最高买入价 = 未来逐笔净现金流按目标年化和实际天数/365 折现之和 ÷ (1 + 买入费率)。按除净日判权，按付款日计时，退出价防重复计息。XIRR 无解或无有效正负现金流时显示原因。对照 [Excel XIRR 定义](https://support.microsoft.com/en-us/excel/functions/xirr-function)。
- 对比模型使用未舍入数，展示金额两位小数、比例至少一位。原型用展示值校准，不能作为正式精度依据。收息检查现金覆盖；成长剔除重复的净现金收益和回购稀释；周期将持有期商品价格和退出正常化假设解耦。校验估值与主锚方向相反须解释。敏感性中心点必须等于基准。
