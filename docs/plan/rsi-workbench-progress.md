# RSI 工作台重构进度

状态：已批准

本文件供实现与验收人员续接任务，记录原始需求的完成程度和下一步入口。只需使用工作台时不必阅读。设计依据为 pillumina/ascend-sleuth 的 #506、#667、#670、#680；最终交付到 stfdtj 的 `rsi/workbench-ia`，不合入 main。

## 目标与完成判据

完成面向实验人员的本地工作台：Trace 归因、材料选择、直接创建实验、执行、Proposal 版本比较与派生、指标解释、独立评估和实验比较均有可用入口。浏览器里跑真实 host 与桥脚本完成两条端到端流程；合成评分的执行只能证明连线正确，不能证明算法收益。

## 现状

归因说明改为日常中文：新 Agent 任务要求说明记录里发生了什么、建议怎么改、改后希望有什么帮助及尚不能确定什么；完整修改限制与逐步引文另存。结果卡先显示中文标题和解释，区域代号、文件、完整建议、引文与核对公式折叠查看。引用找到多少处不再显示为正确概率百分比；引用未找到时直接提示。旧结果保留原文，不自动补写解释，可重新分析生成新记录。代码检查覆盖解释导入与持久化、首屏与折叠内容、历史记录、新建实验回调及缺失引文提示；按当前要求不做界面验收。

单次验证结论直接显示记录的显著性判断及门槛；历史比较显示显著/未显著/证据不足，修复置信区间对象取值。历史比较是探索性分析，二元评分使用双侧精确检验和 0.05 门槛，连续评分至少 30 对才按 95% 近似区间判方向；不覆盖原实验 Decision，也未校正反复比较。

配置进入页面即自动读取 YAML，默认用字段表单编辑，保留原文模式及并发摘要校验；不修改表单直接切换原文会保留注释，修改表单后保存会重排 YAML 且不保留原注释。切换配置标签保留本次未保存编辑。「实验覆盖」改为「仅本次调整」，常用算法参数和预算可逐项勾选与输入；「生效值」改为「本次实际参数」，进入时自动计算。算法用途对照表增加优化对象。

种子页自动列出可用文件；仅一个文件且尚无种子时自动使用全文，选文件后直接使用，再按需调整行范围或编辑文本。已有种子不会被自动替换。AlphaEvolve 支持选择多个 JSON/YAML 场景配置，每个场景独立冻结、运行和保存，不合并分数，不等同于联合多场景优化。多场景任务卡同时列出执行指令，恢复时检查每份副本的摘要。源码多文件联合优化不在此入口中实现。新增测试为 `test_workbench_config_experience.py`，覆盖表单保存、并发冲突、多场景冻结与恢复、坏输入不生成部分包；前端代码测试覆盖自动配置读取、唯一文件读取和显著性显示。按当前要求不做界面与端到端验收。

算法说明复核：ReAPO 明确为失败/低分反馈驱动的改写与复测，区分只提供分数和提供具体失败证据；GEPA 说明多改法与不同样本优势；SkillOpt 补充成功/失败分组及检查样本均分严格提高才接受；LOO 与 Baseline 用具体比较动作说明。算法选择卡片首屏只讲做什么、适合什么情况，材料、例子和实现范围折叠。已核对 `loops/reapo.py:_failures/_tool/_evaluate`、`loops/gepa.py:next_action` 与 `selectors.py`、`loops/skillopt.py:_begin_reflection/_decide_candidate`、`loops/loo.py:AuditUnit.utility`、`alphaevolve.py:elites`。外部依据：[ReAPO 原论文](https://arxiv.org/abs/2611.36061)、[GEPA 官方仓库](https://github.com/gepa-ai/gepa)、[SkillOpt 官方仓库](https://github.com/microsoft/SkillOpt)、[AlphaEvolve 官方说明](https://deepmind.google/blog/alphaevolve-a-gemini-powered-coding-agent-for-designing-advanced-algorithms/)。SkillOpt 快更新与 AlphaEvolve 部分接入的限制显式展示，未将本仓能力写成原版全部能力。

算法用途与评分差异：算法选择处新增六种算法的用途、适用目标、材料和读数说明，完整对照表默认折叠。评分页可展开当前算法说明；LOO 使用单元效用与完整/移除分数表，SkillOpt 显示 dev 分数、接受/拒绝与当时保留版本分数，ReAPO 标明活动版本并保留反馈，Baseline 保留逐样本分数与反馈。SkillOpt 新执行保存被拒候选的 dev 评分与决策，恢复状态仍保留；不改变接受规则。旧记录缺失不补造。AlphaEvolve 已提供场景用途说明，但场景正确性、目标分和特征分箱还需专门的读侧数据接入，不能宣称已完成其评分表。代码测试 48 项及 2 个子测试、client 44 项通过，未做界面验收。

运行详情改为「结果与演进 / 评分明细 / 材料与记录」：默认保留结果摘要和演进树，评分视图新增按实验臂分组的候选×样本矩阵，显示真实分值、已评分数量、均分及记录的最终 Pareto/最优标记。单元格反馈按需展开；表格不截成前十二个候选，横向滚动时固定候选列。新 GEPA 结果记录搜索样本列表，写 Store 时保留候选反馈；旧记录缺失时不重算 Pareto 或生成反馈。代码检查：client 测试 43 项、搜索记录与实验臂 Python 测试 39 项通过。按用户要求暂不做界面或端到端验收。

候选菜单与归因读数改进：候选显示初始种子/演进候选、实验臂类型、搜索均分、记录的最优身份及父候选。归因不再显示未经校准的置信百分比；旧自评分作为历史字段保留，不参与排序。新任务要求提供结构化引文，程序按 `trace-quote-match-v1` 核对 Trace、1 起始步骤位置及连续原文。引文至少八个字符，完全相同的引文去重；核验率为匹配条数除以全部去重条数，无引文时为未知。明细记录方法版本、分子、分母和失败原因。此读数仅代表原文匹配，不能代表因果正确概率；概率校准仍需独立人工标注数据。

上游依据：[PR #515](https://github.com/pillumina/ascend-sleuth/pull/515) 和 [主干 apply_attribution](https://github.com/pillumina/ascend-sleuth/blob/main/scripts/evolve/rsi.py) 只校验 confidence 为 0–1，没有归因置信度计算公式。[#506 §8](https://github.com/pillumina/ascend-sleuth/issues/506) 要求步骤与原文对应，并建议独立标注检查一致性。[PR #341](https://github.com/pillumina/ascend-sleuth/pull/341) 的案例排序评分属于另一对象，不能当作 RSI 归因概率。搜索未发现给 RSI Agent 归因定义校准公式的 issue/PR；此结论限于本次检索及所核实源码。SSH fetch 超时，已通过 GitHub 接口读取当前主干相关代码。

工作区为 `D:/working/ascend-sleuth-wt-rsi-migrate`，分支为 `rsi/workbench-ia`。界面入口改为「开始」页，按实验人员的问题落到归因、新建实验、运行记录、候选验证、对比与资源六个视图。

本地验收用 `dsh-plugins/dsh-rsi-observatory/dev/serve.mjs`：它复用 `host/index.js` 的 `apply()` 与同一组 Python 桥，不装 DSH 也能在浏览器里操作。2026-12-11 在该替身上走通的流程与结果见下表；数据是主检出运行时目录的拷贝加本次生成的记录。

| 流程 | 实际操作 | 结果 |
|---|---|---|
| Trace → 归因 | 选两条真实 trace，规则归因 | 正确报告「没有已记录的归因事件」，给 Agent 入口 |
| Agent 归因 | 生成任务卡；按 veomni trace 第 3 步原文写回 JSON；导入 | 结果标「Agent 推断，需要人复核」，区域、文件、证据、置信度显示正确 |
| 归因 → 实验配置 | 「用这个区域新建实验」，选 GEPA、种子、4 个样本，生成 | 区域预选；manifest 的 `attribution` 带 engine、trust 与两条 trace 材料 |
| 执行 | 用脚本按真实 `experiment arms` 状态机取动作、回写合成评分 | 搜索记录入库；演进视图显示 seed→c1→c2、Pareto、预算 12/12，并提示额外评估样本参与过搜索 |
| 从历史版本继续 | 候选验证里选 c1，「以此候选新建演进实验」 | 新建实验显示来源实验、候选与摘要 |
| 直接创建实验 | 开始页「我已经知道要改什么」，「从空白开始」后可恢复 | 两个按钮行为正确 |
| Proposal 摘要与版本 | 打开真实验证记录 iBMC 修复 | 摘要卡给 3 处改动位置、新增函数、预期与实际判定；两版本 Diff 可比较 |
| 对比与显著性 | 比较两条真实验证记录 | 列出不能判断的五条原因，不给区间；正向路径由单元测试覆盖 |

## 工作项

| 工作 | 状态 | 完成判据与依赖 |
|---|---|---|
| Trace 版本校验 | 已落地 | `test_trace_attribution.py` |
| 独立归因与历史 | 已落地 | 规则与 Agent 两条来源，`test_workbench_attribution.py`；浏览器流程已走通 |
| 数据契约与来源 | 已落地（本地） | `TraceDoc.header` 经 `TraceSource` 提供；trace 材料与记录可信度（`trust_summary`）只报已记录值；远端源仍按 #667 实现同一 Protocol |
| Proposal 摘要 | 已落地 | `proposal_change_summary` 按 hunk 行数解析，预期与已记录评估分开；`test_workbench_views.py` |
| Proposal 版本管理 | 部分 | 版本列表、两版本 Diff、候选派生已有；从 Proposal 版本（非搜索候选）派生新实验与回退实际改动未做，见下 |
| 算法指标与过程 | 已落地 | `METRIC_GUIDE` 与演进视图；ReAPO / SkillOpt 的展示只用记录字段，未在真实记录上验收 |
| 实验比较 | 已落地 | `comparison_statistics` 复用 `evolve.statistics`；条件不足时只列原因 |
| 持久化与界面重构 | 已落地 | 草稿经页面内存交接，存储不可用时提示，被替换的草稿可恢复 |
| 交付 | 进行中 | 推送分支；真实 DSH 桌面版与真实模型执行未验收 |

## 未完成与阻塞

- 真实算法执行与验证实验（`experiment flow`）需要诊断模型、runner 与 judge，本机没有；验收用的是合成评分。
- 从 Proposal 版本派生新实验：`rsi_prep.generate` 只校验与记录 `parentCandidate`，若接受 Proposal 版本作种子，需先在 manifest 增加对应字段与生成时校验，否则派生关系不可追溯，因此本轮没有开放。
- 回退实际改动：工作台只给建议，不改仓库；回退仍走 `candidate rollback` 或 Git。
- 旧记录普遍缺评分定义、模型与样本内容摘要，可信度显示为「关键信息缺失」，这是记录本身的缺口，不补填。
- DSH 插件的 node 测试不在 `kb-checks.yml` 里。

## 明确不做

不自动合入 main，不上传原始 Trace，不伪造未知版本或可信度。不另建搜索引擎和统计判定框架，因为现有底层已经承担这些职责。

## 相关命令

```
python -m unittest discover -s tests/self_evolution -t .
node --test dsh-plugins/dsh-rsi-observatory/test/*.test.mjs
node dsh-plugins/dsh-rsi-observatory/dev/serve.mjs --port 8765
```
