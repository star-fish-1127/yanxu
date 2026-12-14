# 研序第一期独立复核与整改清单

2026-12-13 · **暂缓签收。A01、A02、A04 按指定范围通过，其余 6 项未通过。** 本次复核补充了 [25 号交付报告](25-phase1-acceptance.md) 未覆盖的异常路径。正式库仍为 0003，未执行上线。注意 [start.sh 第 14 行](../scripts/start.sh#L14) 会自动升级默认数据库，复测须显式隔离数据库、端口及文件目录。

## 给豆包工作的下一轮指令

本轮范围以 [README 的一期整改与二期同步开发指令](../README.md) 为准。按 [22 号原验收条件](22-phase1-doubao-prompt.md) 修复下表未通过项并保留已通过项的回归。先用独立测试重现，再把反例加入 pytest 或 Playwright，保留失败前和修复后证据。两期合用一份精简 Markdown，分别记录结果。

| 编号 | 复核结论 | 证据与整改后应有的结果 |
|---|---|---|
| A01 | 通过 | 空库和重复 upgrade head 成功。原迁移、恢复库均为 0004，211 列、66 项约束、40 个索引，唯一文本差异为同一索引的等效类型转换。两个副本均与现有 51 份文件匹配。[对照](../evidence/phase1-recheck/a01.log) |
| A02 | 通过，限原案例 | 保利 V2 从 26.40 试算 24.00，安全边际约 13.50%，研究、预测、估值、回报、成果及 AI 调用无新增。[实测](../evidence/phase1-recheck/suite.log)。现有测试依赖固定归档 UUID，改用可复制的测试输入，以便空环境复跑。日期与门槛另见 A05、A06 |
| A03 | P1 未通过 | 同一时刻、同一来源，24.00 和 24.0、09:30+08 和 01:30Z，在首任务取消后留下两条报价。[报价指纹](../backend/app/services/job_service.py#L40) 保留原有小数位与时区。统一十进制和时间后再去重，重试复用报价。补快照和规则的联合唯一约束，验证跨请求键并发 |
| A04 | 通过，限原案例 | 重新执行发布与确认并发、旧基线、迟到、同一时点冲突和跨证券报价用例均通过。[原测试](../backend/tests/test_phase1_snapshots.py#L187)。未来时间与过期确认另见 A05 |
| A05 | P0 未通过 | 12 月 13 日的测试接受 15 日的未来评估和报价，也接受 1 日旧报价。次日确认昨日待审记录返回 200。无有效快照时，测试中的历史合格结论仍进入当前池。按香港时钟在提交、确认、读取时复查时效，拒绝未来或过期报价生效，缺有效报价只显示历史值，当前资格为待刷新。覆盖跨日且 Worker 停止的情形 |
| A06 | P0 未通过 | 实际重算 12 月 13 日快照，首笔买入现金流仍在 11 日。10%／20% 基线传入 2%／1% 后实际采用了新门槛。[Worker](../backend/app/worker.py#L376) 应保留研究日并单独更新假设买入日，沿用核验门槛，改参走试算。增加跨除净日、退出日、非默认费用的逐笔对账。[反算](../backend/app/services/skill_service.py#L201) 的固定 1.001 改为实际买入费率。12% 和 15% 原目标测试已通过 |
| A07 | P1 未通过 | 驳回后点击重试返回 202，Worker 最终因 uq_valuation_snapshot_input 唯一冲突失败。当前测试只验重试受理。保留驳回历史，让合法重试能重新待审，或对完全相同的终态请求明确提示修改。不得发起必然撞库的任务，必须断言 Worker 终态及旧快照有效性 |
| A08 | P0 未通过 | 模拟跨日后 Chromium 股票池为“风险阻断”，信号中心仍为“综合资格通过”。[信号接口](../backend/app/api/versions.py#L346) 沿用了入库时的结果。股票池、详情、信号和 CSV 共用读取时有效性，保留历史信号，导出补 version_id、snapshot_id。待审任务 version_id 为空，[任务中心](../frontend/src/views/TasksView.vue#L14) 无复核入口，需用 base_version_id 和 snapshot_id 定位。[旧浏览器用例](../frontend/e2e/phase1.spec.ts#L50) 直接跳转绕过此步。修复后从任务中心实际点击完成确认和驳回 |
| A09 | P0 未通过 | 后端双开关已开，重新打开[新建页](../frontend/src/views/NewResearch.vue#L13) 两项却都未选。提交先写关闭，再返回 422，数据库双开关确定被关闭。关闭写入后既有待审快照仍可确认。配置独立加载和显式保存，普通提交不得更改开关。在锁内复查开关，关闭期间不得生效，重启及恢复后仅显示仍有效的当前快照 |

## 复核依据与边界

- [正式库只读检查](../evidence/phase1-recheck/db.log)确认 18 张表、8 版、5 个正式池标的、51/51 哈希一致。164 条历史事实缺来源及财期末、24 条回报现金流为空，仍是存量缺口，不要求本期批量回填。[交付清单](../evidence/phase1-recheck/manifest.log)中 93 项及原始资产 38 项均匹配，清单未覆盖应用源码。
- [后端 22 项](../evidence/phase1-recheck/suite.log)及[前端 3 项、类型检查、构建](../evidence/phase1-recheck/ui.log)通过。前端单测只覆盖格式化。另用临时 PostgreSQL、FastAPI、Chromium 和实际 Skill 做[跨日、真实计算和重试](../evidence/phase1-recheck/probe.log)及[开关、任务跳转](../evidence/phase1-recheck/extra.log)复测。资格正例使用隔离构造数据，金额计算使用真实模型，结果不代表正式库发生过错误交易。
- 可在独立构建目录 var/phase1-recheck-build 就绪后，从 backend 依次运行 `PYTHONPATH=. ../.venv/bin/python ../evidence/phase1-recheck/probe.py` 和同目录的 `extra.py`。两个脚本输出观察值，退出码不代表业务通过。须改为逐项断言。
- 本次核对[三模型矩阵](../evidence/phase1-20261213-r1/a06-three-model-matrix.log)、[浏览器主流程](../evidence/phase1-20261213-r1/e2e/browser-results.json)与[重启记录](../evidence/phase1-20261213-r1/e2e/restart-post.json)，未完整重跑这些长测，也未调用真实豆包 CLI。三模型长测合计约 74 分钟，浏览器主流程约 22 分钟。开发时先跑命中问题的短测，最终候选代码集中跑全量并复用同次输出。
