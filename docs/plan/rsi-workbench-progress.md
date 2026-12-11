# RSI 工作台重构进度

状态：已批准

本文件供实现与验收人员续接任务，记录原始需求的完成程度和下一步入口。只需使用工作台时不必阅读。设计依据为 pillumina/ascend-sleuth 的 #506、#667、#670、#680；最终交付到 stfdtj 的 `rsi/workbench-ia`，不合入 main。

## 目标与完成判据

完成面向实验人员的本地工作台：Trace 归因、材料选择、直接创建实验、执行、Proposal 版本比较与派生、指标解释、独立评估和实验比较均有可用入口。真实 DSH 界面完成两条端到端验收；模拟执行只能证明连接正确，不能证明算法收益。

## 现状

工作区为 `D:/working/ascend-sleuth-wt-rsi-migrate`，分支为 `rsi/workbench-ia`。主检出目录有其他未提交文件，不修改。此前提交 `7c1e207a` 修复 Trace 读取版本变化，`05101143` 增加独立归因页面、历史结果与实验包来源绑定，均已推送。

已读四份 RFC 和本地归因、Region、准备桥、DSH 界面。上游 `origin/main` 已 fetch，但完整算法与 RSI Plan 差异检查尚未完成。归因目前只抽取已有 attribution 事件，不是 Agent 推断；未知环境和历史版本没有补造。

现有验证：准备/归因 Python 测试 55 项通过，DSH host/client 测试 53 项通过，测试跨平台检查通过。未完成真实 DSH 界面验收，不能将静态渲染测试当作交互验收。

## 工作项

| 工作 | 状态 | 完成判据与依赖 |
|---|---|---|
| Trace 版本校验 | 已落地 | `test_trace_attribution.py` 验证读取期间变化被拒绝 |
| 独立规则归因与历史 | 已落地 | `test_workbench_attribution.py` 验证历史保留、区域绑定；界面仍待验收 |
| 归因体验补齐 | 蓝图 | 结构化证据、文件与 Region、刷新、Agent/RSI Plan 复用；处理 localStorage 失败和草稿覆盖 |
| 数据契约与来源 | 蓝图 | 检查 Trace/Sample/Proposal/Run/Evaluation 的身份、版本、隐私与远端替换接口 |
| Proposal 摘要 | 蓝图 | 真实 Diff 摘要，区分预期与评估；缺失明确显示 |
| Proposal 版本管理 | 蓝图 | 历史、真实 parent、版本 Diff、从旧候选派生且保留来源；不伪造恢复能力 |
| 算法指标与过程 | 蓝图 | 检查 GEPA/SkillOpt/ReAPO/LOO/AlphaEvolve 实际机制；展示选择依据、成本、停止原因 |
| 实验比较 | 蓝图 | 复用现有统计与 Decision，条件不一致或样本不足时不判优 |
| 持久化与界面重构 | 蓝图 | 明确导航、核心信息优先、保留准备包与配置功能，真实交互验收 |
| 交付 | 蓝图 | Code Review、相关 CI 检查、两条完整流程验收、启动说明、推送分支 |

## 顺序与理由

最新要求：继续实现，暂不做界面或端到端验收；代码级测试仍执行。当前补上 `proposal-compare` 准备接口和版本面板操作：通过 RSIStore 精确事件 ID 读同一 Proposal 的两个快照，优先比较同一文件的完整 candidate.new_text，否则明确降为补丁文本比较；提供内容摘要、空缺和大小上限处理。`test_proposal_compare.py` 两项通过；准备及过程字段测试 49 项、client 35 项通过。

已将上一轮未提交的算法过程改动纳入本轮：`_arm_round.search_details` 保留 GEPA Pareto/选择器、SkillOpt 接受次数/批次、ReAPO 活动候选及补评字段；SearchMechanism 分开显示搜索均分与额外评估分。validation 与 hint 保存来源 Arm。额外评估不自动宣称独立。真实 DSH 中曾确认新算法说明可显示，但用户按 Esc 停止，此后不继续 UI 操作，且最新指令要求暂不验收。

下一步直接实现统计比较接口，复用 `evolve.statistics` 和已有 Decision；检查 `_comparability`、`_snapshot_checks` 及样本内容摘要，在条件不足时不输出显著性或优劣结论。之后改进归因证据展示和来源绑定、草稿持久化；不要重新从候选修复开始。还需检查 Proposal 比较的跨文件/缺末尾换行边界、补前端交互测试；当前并未完成整体需求。

最新续接修复多 Arm 候选身份：UI 以 `(arm, candidate_id)` 去重和选择，读取及派生请求带 arm；后端限定已完成 arm_results 或当前 loop，对未限定且正文不同的同名候选拒绝读取。parentCandidate 保留 arm。准备与派生原测试 49 项通过，新增作用域测试后派生测试 2 项、client 35 项通过。尚需对真实多 Arm state 做界面验收，验证提案写入路径也完整携带 arm，检查完成臂是否保留全部候选正文。下一步继续这些验证，再做版本 Diff 和算法指标；整体重构未完成。

最新续接实现 `candidate-fork` 准备桥动作，候选选择页可将已读候选正文作为新实验种子。新 manifest 保存 parentCandidate 的实验、候选、摘要、目标与来源提交；生成时重读候选并验证内容与目标，恢复准备包保留关联。不支持文本候选派生到 policy 场景，明确拒绝。原 state 不修改。测试入口 `test_candidate_fork.py`；原准备测试 48 项、DSH 测试 53 项通过。仍需真实界面验收、多个 arm 同名候选歧义检查，以及完整来源契约审查。下一步先解决候选读取按 arm 定位，再完成真正版本 Diff、算法指标和比较。

2026-12-11 续接：`proposal_versions` 从 RSIStore 已读事件投影同一 Proposal 的历史快照，保留重复内容对应的不同事件，不推断父子关系；详情界面增加两侧版本选择、补丁、实验及判定。当前是补丁并列查看，尚未实现版本间正文 Diff 或历史 Candidate 派生。新增测试覆盖相同/不同产物哈希与不存在的 Proposal。初测缺少 hashlib 引用已改为复用 `sha256_text`，必须以修复后的测试结果为准。

下一步优先实现历史候选派生：复用 `action_candidate_read` 读取完整正文与 digest，选择历史候选后生成新的草稿并在 manifest 保存 source experiment/candidate/digest，禁止覆盖原实验。随后补真正的两版本 Diff 和界面交互测试。版本 UI 在 `ProposalVersions`，记录契约在 `proposal_versions`。

本轮新增 `proposal_change_summary`，在 detail 响应的 Proposal 上附实际 Diff 行数与有界摘录；界面优先显示摘要、预期收益，完整 Diff 仍可展开。该实现还不是完整自然语言解释或版本管理。新增测试为 `test_proposal_change_summary.py`，覆盖缺失、截取和类似文件头的正文；Observatory 原有 36 项测试与 10 个子测试、client 35 项测试通过。下一轮直接接版本接口，候选模块实际路径为 `scripts/evolve/candidate.py`（不是 candidates.py）。

下一步直接继续 Proposal 摘要和版本读侧接口，入口为 `scripts/rsi_observatory.py:build_detail`、`scripts/rsi_prep.py:action_candidate_read` 和 `dsh-plugins/dsh-rsi-observatory/lib/client.js:ProposalPanel`。先读取现有 Candidate/Archive/RSIStore 契约，再接版本 UI；不要仅增加一套独立历史存储。

随后核对算法实现与指标，再改比较和整体导航。最后启动实际 DSH 或可验证的本地界面做交互验收，不能用测试数量替代用户流程。

相关测试命令：`python -m pytest tests/self_evolution/test_rsi_prep.py tests/self_evolution/test_rsi_observatory.py tests/self_evolution/test_workbench_attribution.py tests/self_evolution/test_trace_attribution.py -q`；DSH 测试：`node --test dsh-plugins/dsh-rsi-observatory/test/*.test.mjs`。

## 明确不做

不自动合入 main，不上传原始 Trace，不伪造未知版本或可信度。不另建搜索引擎和统计判定框架，因为现有底层已经承担这些职责。

## 风险与触发条件

没有真实模型或 DSH 运行环境时，记录具体缺少的能力与实际验证范围；不能称真实算法验收通过。预算限制时更新本文件的当前改动、测试结果和下一步，提交已检查的实现后再结束。
