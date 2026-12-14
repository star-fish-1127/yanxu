# 研序第二轮独立复核

2026-12-13　复核范围为现有后端、Vue 页面、API、运行库返回的版本、原交接用例及第二轮证据。结论为部分整改有效，暂缓程序验收及正式发布。以下项目均来自已有需求，不扩充产品范围。

## 一、验收结论与证据

| 检查 | 本轮独立结果 |
|---|---|
| 后端 | [非外部回归](../evidence/round2-review/backend.log) 59 通过，1 外部用例排除，4 警告。项目测试框架在一次性 PostgreSQL 库执行 |
| 前端 | Vitest 2 项通过，vue-tsc --noEmit 无报错，Vite 临时目录生产构建成功。单测只覆盖格式化 |
| 前后端 | [9 项浏览器测试](../evidence/round2-review/browser.log)通过。覆盖股票池、详情、下载、估值实验室、检索、筛选 CSV、信号、档案及版本比较。未对正式库执行新建研究、发布和试算写入 |
| 追加测试 | 下述单位、试算、信号渲染及双会话取消问题均可复现。追加负例不在原 59 项内 |
| 资产与外部链路 | 38 份原件 SHA-256 与基线一致。未重新调用真实豆包。原团队报告的登录阻塞保留，不把夹具当实际产出 |

上轮第 2 项的日期和准入校验、第 4 项专属报告策略、第 5 项发布必需集合检查有实质改进。第 3 项目标年化在正式生成路径已改，工作台仍有分支遗漏。第 1、6 项仍存在阻断。下列编号仅用于本次问题追踪。

## 二、阻断项与最小复测

### A · P0 后端财务事实可能放大一万倍（T12、T24）

定位 [draft_service.py](../backend/app/services/draft_service.py#L35) 的 _number、_apply_fact 第 77–94 行。单位换算仅针对 net_profit 特例，历史和财务表调用没有目标单位参数。保利物业 FY2025 收入原为 171.26 亿元。将等价披露 metric=revenue、period=2025A、value=1712600、unit=万元送入 _apply_fact，得到 deep.hist.revenue=1712600.0。详见[复现输出](../evidence/round2-review/mapping-and-heatmap.log)。历史利润和趋势表也应逐字段检查。

修复验收：模型字段声明币种、量纲和倍率，全路径复用转换；来源单位和原值另存。测试元、万元、百万元、亿元等价输入，拒绝比例误写金额和没有有效汇率的跨币种更新。比对预测表、摘要、归档和页面数值。

### B · P0 首次研究、财报更新及待补重试没有完整闭环（T01、T02、T11、T23、T24、T32）

- [证券接口](../backend/app/api/securities.py#L18)只查本地目录，创建草稿后 verified_at 为空，未找到核验提升接口。[任务创建](../backend/app/services/job_service.py#L49)拒绝未核验标的。[新建页](../frontend/src/views/NewResearch.vue#L8)没有手工建档与核验入口。目录外真实标的无法走通。首次研究集成用例直接构造已核验证券并改写保利配置作为测试夹具。
- [worker.py 281–283](../backend/app/worker.py#L281)对未显式写 model_type 的旧收息基线发送 unsupported。实测保利物业原输入即如此。已有基线时忽略页面模型选择。不能据此断言所有 CLI 必然失败，但该请求与后续模型推断矛盾。
- [映射逻辑](../backend/app/services/draft_service.py#L69)要求原 period 匹配、历史年份相等、财务表行已存在。更新又不许提交新 input_config。对新增财报期没有追加或滚动机制。现有财报更新测试只调旧年度派息假设，不能证明跨期更新。
- 页面根据 versions.length 禁用首次研究。若仅有 needs_data 版本，既无已发布基线，又不能重做首次研究。任务创建还接受 rejected、pending_review 基线，可能让未认可输入进入后续版本。

修复验收：用目录外真实标的从名称或代码开始，完成建档、来源核验、待补、补齐后重做、发布、下一财期追加和版本比较。前端、任务请求、Skill 使用同一模型解析逻辑。正式更新仅允许已发布可用基线，另行保留草稿重做操作。要求真实 CLI 与可重复固定测试各有证据。

### C · P0 工作台冷启动失败，试算与热力图、目标参数不一致（T16、T20、T35）

定位 [simulations.py 88–149](../backend/app/api/simulations.py#L88)、[SkillService](../backend/app/services/skill_service.py#L53) 和 [ModelWorkbench.vue](../frontend/src/views/ModelWorkbench.vue#L13)。

1. 本机 API 返回的八个已发布版本有六个缺少显式 deep.model_type。用保利原输入跑 _run_config，[复现 KeyError](../evidence/round2-review/legacy-simulation.log)。prepare_input 已推断模型，但第 93 行随即用原始 cfg 覆盖规范化文件。已有试算命中缓存会跳过重算。
2. 临时副本补上 dividend，按页面参数将派息率 50% 改为 40%，收益率 5.5%。分别执行基准及中心格对应的两次真实重算。基准为 22.1961，中心仍为 27.7451 港元。原因是中心取自 version.inputs，覆盖了用户参数。原 E2E 只测默认 50%。该复现没有执行全部 25 格。
3. 同次试算输入 holding.target_irr=0.15，返回 target_return=0.10。第 95 行没有传入目标、要求折价及评估日期，摘要使用默认值。[两次重算记录](../evidence/round2-review/mapping-and-heatmap.log)
4. 价格刷新若提交 fx_rate，worker.py 251 行会记录新汇率，318–326 行只将价格写进模型，未同步 inputs.fx。页面可填写但计算和记录口径不同。此项为代码审查发现。

修复验收：先规范化再覆盖，基准和中心共用同一有效输入。使用无缓存旧版及新版各测试一次。设 15% 目标、30% 折价及非默认汇率，核对数据库、工作簿、摘要和页面。三类模型各改双轴，检查中心和角点。缓存键加入模型及计算版本。

### D · P0 取消后旧会话可越过最终提交检查（T09、T10）

[db.py](../backend/app/db.py#L14) 使用 expire_on_commit=False。[worker.py 193](../backend/app/worker.py#L193) 在原 Session 内 SELECT FOR UPDATE 锁行，未强制刷新已载入对象，令牌和状态判断可能基于旧值。

在临时 PostgreSQL 测试库，先 claim_next，Session A 取 Job 并保持引用，客户端 B 调用 cancel，第三会话确认 cancelled。再让 A 调用 _save_calculated 并传空 built 作为哨兵。预期抛出 AgentError(cancelled)，实际越过检查，触发 KeyError('config')。这证明了检查失效，本次未实际提交迟到版本。现有 test_round2_controls.py 在取消后才打开新的 Session，未覆盖此时序。

修复验收：在数据库查询条件中同时限定任务、令牌、活跃状态，使用 populate_existing 或条件更新并检查影响行数。所有阶段更新、needs_data、独立复核、失败收尾均执行相同约束。保留旧会话并用真实构建结果验证取消、接管、过期后均无版本、无孤立成果、终态不被覆盖。

### E · P0 新版数据无法可靠显示准入依据（T13–T15）

[后端摘要](../backend/app/services/research_service.py#L162)产生 state、asof、observed，未传 note。[Vue 详情第 21 行](../frontend/src/views/ResearchDetail.vue#L21)读取 result、as_of、note。运行服务已发布的八份摘要仍是旧字段。用浏览器在本地拦截一条返回，把灯替换为 {name:'测试灯',state:'红',asof:'2026-12-12',observed:0.85,blocker:true,value:0.85}，看到状态空白、时点为横线、备注为空。旧版 E2E 可通过，但新报告红灯不可见。

总览资格拆分还未列 margin_pass、margin_required 和 discount_cap。后端 evidence_pass 直接取综合 entry.passed，价格或基本面不满足也可能被解释为证据不合格。需拆分证据、价格、基本面和综合条件。历史快照不改写，在 API 输出层统一字段和旧数据兼容。

修复验收：同一浏览器测试同时读取旧版和本次新生成版。逐项断言红黄绿中文、复核日期、观测值、阈值、说明、要求折价和阻断原因，不能只检查无 NaN 或 undefined。

### F · P0 独立复核写回已发布版本且无法结束（T02、T09、T34）

[worker.py 172–188](../backend/app/worker.py#L172)直接覆盖 base.summary.independent_review，并把新任务设 pending_review，version_id 指回已发布基线。[发布接口](../backend/app/api/versions.py#L171)只接受 pending_review 的版本，前端也仅对该状态显示按钮。取消端点对 pending_review 直接返回，任务互斥又阻止同类后续复核。当前测试只验证写入成功，未验证之后能完成操作。

修复验收：独立复核作为单独的追加记录，以新任务为对象确认或驳回，公开展示结论与证据。连续复核两次，原版本摘要和哈希不变、两条复核均可追溯且可结束。

## 三、前端与验收范围遗漏

- 唯一交接基线为 [tests/cases.md](../tests/cases.md)，共 33 项 P0、2 项 P1。第二轮引用的 backend/tests/cases.md 在当前交付目录不存在。[第二轮 CSV](../tests/execution-round2-2026-12-13.csv)把 T30/T31 替换为其他测试，原用例为 Codex 和独立交叉审核。T01、T14 等也重新定义。保留新测结果，新增用例用独立编号，原编号逐项映射，不得宣称原 33 P0 已覆盖。
- 股票池只有演示、价格、风险开关，未覆盖第二轮 T14 所称的目标收益率、折价、基本面、证据筛选。详情财务页只遍历 detail.forecasts，未呈现历史同期趋势。版本比较仅显示同标的版本，未发现前端实际值录入调用。按原 R06、R07、R09、T22、T33 补齐并验收。
- worker.py 第 235–239 行仍固定 2026E–2028E，research_service.py 第 197–202 行固定年度。T29 用例检查工作簿含 2029E，未断言 PG 预测行和页面显示。应按实际年度贯通写入、查询及页面。
- 现有 E2E 依赖固定 UUID，部分用例会改变正式状态。后续在一次性库生成基线及新版本，用动态 ID 跑创建、审核、驳回、重做、归档、检索全流程。当前复测的已有浏览器脚本会更新 evidence/screenshots 和 evidence/downloads 中的同名截图与下载副本，单独的第二轮报告目录未替换。

## 四、收敛条件

先处理 A–F，并对第三节逐项恢复原测试口径。在临时库执行现有回归与新增负例，再进行真实豆包任务，最后以原始需求编号归档证据。无需增加新模块。CLI 登录尚未完成的证据来自第二轮报告，认证状态本轮未重新探测。
