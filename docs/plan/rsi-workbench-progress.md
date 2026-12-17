# RSI 工作台功能补齐计划

状态：3.1–3.3、3.6 已实现；3.4 为接口设计。

本计划记录工作台观测入口、证据展示与实验比较的需求，供实现与验收人员核对。执行前需熟悉 [评估机制](../mechanism/evaluation.md) 与现有插件；只使用工作台时不必阅读。信息架构在实现后调整为四个一级入口，当前实现状态与未完成事项见 [重组实施清单](rsi-workbench-reorg.md)。远端部分只定义接口，不编写远端实现。

## 1 目标与完成判据

保持探索实验、归因分析、提案管理、验证实验、资源管理五个顶层 Tab。在验证实验下提供实验记录、详情和对比，兼容探索与验证记录；关键结论先显示，证据和过程按需展开。

| 工作目标 | 完成判据 |
|---|---|
| 恢复后端已有观测能力 | 页面调用 `rsi-detail`、`rsi-compare`；阶段、历史、可信信息、统计与指标说明可以查看 |
| 补齐实验审查材料 | 可查看样本内容及版本、Trace 版本、评分定义及打分器版本、判定文件信息、提案预期与风险等语义字段 |
| 串联已有记录 | 能从提案进入对应验证事件，返回固定补丁与来源候选，并从证据进入样本或 Trace 上下文 |
| 引导归因后的下一步 | 每条归因建议可进入探索实验，带入来源、目标和修改范围；Trace 选择每页 5 条，翻页保留勾选 |
| 提供跨实验帕累托分析 | 指标方向和可比条件均经过检查；搜索评分与正式验证不混排；前沿不改变原判定 |
| 设计远端扩展接口 | 明确方法、输入输出、版本和答案访问边界；没有远端连接、同步、认证或存储实现 |

设计依据为 [设计原则](../spec/design-principles.md) 的可观测先于改进、决策可追溯、建议与决定分离、诚实退化、显式预算。缺少证据时显示缺失，不以界面推测补齐。

## 2 现状

### 2.1 同步基线与已具备能力

2026-12-17 的同步采用 owner `main` 的 `53ba29f3` 和工作台原基线 `7e6b522a`，合并提交为 `f3fc3b50`，交付分支为 `rsi/workbench-ia`。没有文本冲突；工作台插件、`rsi_observatory.py`、`rsi_prep.py` 和 `scripts/evolve/` 在本次合并中未变化。私有知识、诊断记录与部署配置未变化。

现有五 Tab、探索与验证执行包、候选转提案、派生提案、固定补丁、提案交付及平台能力检测均已落地。2026-12-12 的人工页面验收是历史证据，不作为本次所有功能已通过的证明。合并检查不替代后续分批功能验收。

本次同步验证通过：相关 Python 测试 184 项、Trace 基础测试 127 项、工作台宿主与客户端 70 项、工作台端到端 76 项。Async Trace 宿主 16 组、Python helper 9 项、固定样例验收和统一设置页 13 项也通过。Async Trace 测试需在本机子进程设置 UTF-8 标准输出；未执行 DSH 真机或付费模型实验。

新增上游能力主要位于 `dsh-sleuth-trace-offload` 与统一设置页：主 Agent 用 `trace_note` 记录判断，后台收集事实、生成报告；支持 `report: full/off`、跨会话续接，以及仅在显式诊断信号下启用提示词。Trace 仍由现有源读取，工作台不接管采集器。

### 2.2 当前调用链与可复用实现

| 入口 | 调用链 | 复用点 |
|---|---|---|
| 首屏索引 | `Page → rsi-prep.mount → build_list/build_proposals → RSIStore.read` | 已有探索、验证和提案索引，不增加首屏全量详情读取 |
| 实验详情 | `rsi-detail → detail → build_detail → RSIStore.history` | 已返回 `record/search/conclusion/stages/history/trust/metricGuide/sourceRefs` |
| 双实验对比 | `rsi-compare → compare → build_compare` | 已返回 `snapshots/conditions/resultMetrics/perSample/statistics/comparability/metricGuide` |
| 样本详情 | `rsi-prep.read(kind=sample) → SampleStore` | 已有 input、expected、rubric 和答案访问说明 |
| Trace 上下文 | `rsi-prep.trace-step → workbench_attribution.trace_step → TraceSource` | 按 ID、摘要和位置读取相邻事件，不接受任意路径 |
| 关联提案 | `rsi-proposal → build_proposal_detail` | 已有版本、验证记录、来源、父子关系、交付信息 |

五 Tab 重构提交为 `6effa72f`。其父提交中的 `client.js` 可查到 `RecordList/RecordsPanel`、`SearchDetail`、`CandidateScoreMatrix`、`StageTrack`、`HistoryList`、`TrustPanel`、`ProvenancePanel`、`ComparePanel/CompareView`、`ConditionTable`、`ResultMetricTable`、`CompareStats`。`RunDetail` 只用于尚未归档的运行，不能代替完整实验详情。

实现人员先提取所需组件及直接依赖，再适配当前回调和样式。不要整文件替换、恢复旧 `Page` 或旧创建流程。历史图表和演进图仅在验收需要时引入；不设整批迁回历史代码的目标。

### 2.3 同步时核对的数据缺口

本节记录 `7e6b522a` 基线的问题定位。后续实现提交 `3512d511` 已进入交付分支，不能再将本表逐项视为当前仍未修复的缺陷。本次增补的归因入口与 Trace 分页按该提交源码核对，实施要求见 3.6；对既有补齐实现的独立验收另行记录。

| 定位 | 事实 | 处理边界 |
|---|---|---|
| `flow.py::run_proposal`、`rsi_observatory.py::_snapshot_for` | 流程已记 `experiment.validation.sample_digests`，验证快照却把 `dataset.digests` 置空 | 补读侧映射；`trust_summary` 同步读取已有摘要，不改写历史事件 |
| `rsi_prep.py::action_read` | 样本版本写死为未记录；`sample_digest()` 已存在 | 返回当前内容摘要，与实验时摘要分开，不能回填历史 |
| `proposal_version/build_proposals/ProposalDetail` | 原提案有 `expected/risk/rollback`，投影和页面未完整展示 | 补只读投影；预期与实际验证结果分开 |
| `_build_result_metrics` | 通用 `score` 方向固定为 `high` | 展示和新前沿读取 `scoring.direction`，不改评分或统计公式 |
| `build_compare` | `selection.supported=false`，没有跨实验前沿 | 新增读侧计算；搜索内 `ParetoSelector` 不适用于跨实验质量与成本比较 |
| `_scoring_compatible` | 以评分定义和判定文件摘要检查可比性 | 不为绘图放宽现有差值或统计检查，缺失条件仍拒绝排名 |

### 2.4 上游更新对证据展示的影响

同一 Trace 可以由新会话续接，文件及报告会继续修订。顶层 `session_id/harness_session` 可保留旧值，续接事件带当前会话标识。因此不能把顶层会话号当作每个事件的执行会话，也不能只按 Trace ID 判断版本相同。

展示历史引用的 `sha256/snapshotId` 与当前版本是否匹配。失配时保留历史引用，提示文件已变化，不把当前内容称为历史原文。沿用 `trace-step` 的摘要检查，不放宽读取规则。

上游已有 `trace_producer/trace_schema`、事件级 `harness_session`、`report_mode/report_status/report_basis_seq/report_basis_version`、`revisions` 和 `facts_file/facts_count`。这些字段按有无展示：`report: off` 表示轻量模式，不当作报告失败；`stale/failed` 与实验判定分开。事实旁路文件不默认加载或复制，`revisions` 不视为完整历史文件存档。

## 3 工作项

### 3.1 接入记录、详情与双实验对比

状态：已实现。依赖：现有索引、详情和对比接口。

验证实验下保留「新建验证」「执行包」，增加「实验记录」「实验对比」。详情由记录下钻进入，不新增顶层 Tab。记录可筛选探索和验证，以 `eventId` 选择一次结果；运行中记录单独标识，不进入结果比较。

详情首屏显示实验类型、已有判定或停止原因、关键指标、重要缺失项。探索详情展开候选矩阵、评分反馈、消耗与停止过程；验证详情展开逐样本结果、`stages/history/trust` 和来源。阶段数量、状态和实现信息来自记录，不硬编码为已经完成的固定七步。

对比首屏先给可比性结论、主要指标及缺口，完整条件、统计方法和过程图折叠。复用 `CompareStats` 消费 `statistics`，不重算检验或把探索性配对统计当作采纳决定。指标说明来自 `metricGuide`。

完成判据：两类归档记录均能打开和对比；同一实验重跑不跳错事件；双方都缺的条件不显示为一致；bootstrap 加载失败不挡历史；切页和返回保留选中事件及筛选。

### 3.2 补齐版本、语义字段与追溯

状态：已实现。依赖：3.1 的事件导航。

| 证据 | 展示要求 |
|---|---|
| 样本 | ID、用途、来源、输入、允许查看的 expected/rubric、当前内容摘要、实验时摘要和匹配状态；文件字节摘要与评测内容摘要分别标注 |
| 评分 | `scoring.id/version/scale/direction`、已有 judge agent 与校准信息、样本 rubric；已声明的评分能力不自动显示为可执行 |
| 判定文件 | `judge_sha256/judge_meta`、已记录位置及读取状态；结果文件摘要不能称为打分器版本 |
| Trace | 历史摘要、当前匹配状态、知识库版本与 dirty、已记录生产者和报告状态；续接会话显示在对应事件上 |
| Proposal | summary、expected、risk、rollback、evidence、parent、固定基线与补丁；假设等字段只有原记录包含时才展示 |

样本读取继续遵守答案保护，不能通过实验详情、原始 JSON 或错误信息绕过限制。判定文件预览只按事件及既有执行包定位；校验身份、摘要、大小和目录范围，不接受任意路径或执行命令。无法定位时只展示已有摘要，不按文件名扫描猜测来源。

| 导航 | 已有依据 |
|---|---|
| 提案 → 验证事件 | `records[].eventId/experimentId` |
| 验证 → 固定提案 | `proposal_ref.id/base_rev/patch_sha256` |
| 提案 → 原搜索候选 | source 中实验、run、arm、candidate、文本摘要 |
| 实验 → 样本 | 样本 ID 与实验时摘要 |
| 提案/实验 → 归因 → Trace | 归因 ID、snapshot ID、Trace ID、摘要和事件位置 |
| 提案 → 交付 | 已有 delivery 与 PR/MR 链接 |

完成判据：正反跳转定位准确，不跨提案混用判定；缺关联、文件清理、摘要变化和条目越界均明确降级。关系由读取现有字段产生，不建立关系库或重复保存正文。原记录没有可靠定位时显示缺失；增加写侧引用需单独说明必要性，不在界面修复时顺手扩展。

### 3.3 增加跨实验帕累托分析

状态：已实现。依赖：3.1 的对比入口、3.2 的摘要映射与版本展示。

在实验对比内增加帕累托模式。首版比较两个数值指标，默认质量与诊断 Token，最多选择 20 条记录；只在一组可比的正式验证结果中计算。搜索与 `exploratory=true` 记录不进入该前沿，仍可独立并列查看。不得以搜索总 Token、worker 调用或搜索内评分替代诊断成本和正式验证结果。

在 `rsi_observatory.py` 内增加无持久化的读侧函数，复用快照、指标取值、方向与可比性函数。不能调用搜索内 `ParetoSelector`，也不能把 N 条记录直接传给仍包含 A/B 假设的 `build_compare()`。

准入检查覆盖评估协议及评分定义、样本用途与集合及内容摘要、目标与约束、固定基线、模型及执行条件、指标单位与聚合范围。候选补丁和被研究的管线可以不同。关键条件缺失或不一致时拒绝进入同组前沿，不能仅凭现有检查没有报错就认定条件齐全，也不能从当前配置补历史条件。

方向采用现有 `high/low` 和 `higher_is_better/lower_is_better` 的明确映射。`pass` 只能作为约束，未知方向不能推断；null、布尔值、NaN 和无穷值不能作为坐标。A 在所有轴不差于 B 且至少一轴更好才支配 B；相同的点均保留，不按 ID 选冠军。

硬约束未通过或无法确认的记录保留在证据列表，不作为推荐候选。证据不足与原判定分别显示；前沿只说明当前观测值的非支配关系，不表示显著、accept 或可以交付。不新增加权总分，不修改 `decision/statistics`。

扩展 `rsi-compare`，建议请求为 `{mode:'pareto', experimentIds:[...], metrics:[...,...]}`；旧 `experimentA/B` 兼容。CLI 增加显式模式，宿主校验 ID、去重、数量及指标白名单。缓存键包括模式、记录集合、指标与工作区。响应包括指标方向、参与点、前沿事件 ID、排除项及原因；原双实验响应不变。

前端采用 SVG 散点图和可访问表格，点选打开原详情，无须图表包。完成判据：方向、平局、缺值与不可比处理正确；全部排除原因可查看；原判定和搜索行为不变。

### 3.4 设计远端接口，不实现

状态：接口设计，不实现。依赖：现有本地契约；交付物仅为本文设计。

浏览器仍只调用现有宿主，来源实现由部署侧选择。引用使用 `sourceId/id/revision`，revision 必须绑定不可变内容。这些是建议接口形状，不是本次新增运行时字段。远端引用不使用本机 Path，也不允许请求携带任意主机或凭据。

| 接口设计 | 输入 | 输出与边界 |
|---|---|---|
| 样本列表 `list_samples` | 用途/对象类型筛选、游标、上限、可选冻结集合 revision | 引用与摘要、集合 revision、下一游标；列表不含答案 |
| 样本读取 `fetch_sample` | 样本引用、输入视图或评分视图 | Sample 契约、内容摘要、访问结果；用途和调用角色由可信服务检查，请求评分视图不等于授权 |
| Trace 列表与读取 | 沿用 `TraceSource.list_traces/fetch_trace` 的职责，补不透明引用 | `TraceDoc` 的 header/events 与 revision；本地实现保留 Path，未来远端在来源边界转换 |
| 证据窗口 `fetch_evidence` | 引用、绑定 revision 的事件位置、前后窗口上限 | 有界事件与来源信息；失配不自动转最新版，事件位置不能跨版本复用 |

错误设计为来源不可用、无访问权限、对象不存在、版本不匹配、内容不合法，并映射到明确的页面提示。列表单条错误不阻断其余；分页绑定同一集合版本。超时与返回大小设部署上限，凭据留在宿主或来源实现，不进记录、URL 查询参数、日志或复制指令。

现有 RSI `Backend` 只有 append/read，并非远端样本池接口；IssueSource 也只负责 issue 获取。不要将它们扩成通用远端平台。在线评估只确认 Trace、反馈与成本的接入边界，不实现采集、趋势计算或用现场信号直接判 accept。

完成判据：实现人员能据此判断如何保留本地契约、隔离答案及验证版本；本批不新增 Protocol、远端 adapter、网络请求、设置页或占位按钮。

### 3.5 文件、代码量与验证范围

状态：提议。依赖：对应批次的字段和接口选择；以下为估算，不是新增行数目标。

| 文件 | 计划修改 | 预计增量 |
|---|---|---|
| 插件 `lib/client.js` | 复用必要详情/对比组件，接子导航、跳转、折叠与散点图 | 净增约 450–700 行，其中新写约 150–250 行；提取后再核算依赖 |
| `scripts/rsi_observatory.py` | 摘要与语义投影、版本呈现、前沿派生和 CLI 分派 | 新增约 150–230 行，修改约 40–80 行 |
| `scripts/rsi_prep.py` | 样本摘要和受限证据预览，按需读取既有包 | 新增约 50–90 行，修改约 15–30 行 |
| `scripts/evolve/workbench_attribution.py::trace_material` | 只读投影已有生产者、报告状态与续接信息；不修改采集和归因算法 | 新增约 15–30 行 |
| 插件 `host/index.js` | 新模式校验、缓存键及固定参数调用 | 新增约 20–35 行 |
| `tests/self_evolution/test_rsi_observatory.py`、`test_workbench_views.py`、`test_rsi_prep.py` | 映射、前沿、证据读取及兼容 | 新增约 180–280 行 |
| 插件 `test/client.test.mjs`、`test/host.test.mjs`、`test/workbench-smoke.mjs` | 导航、异步状态、接口和端到端交互 | 新增或复用约 180–300 行 |
| 插件 `README.md/package.json` | 入口说明和版本 | 约 40–70 行 |

表中的插件指 `dsh-plugins/dsh-rsi-observatory`。`RSIStore.read/history`、`sample_digest`、Trace 源、统计、判定、搜索算法、执行包读写和平台识别直接复用，原则上不修改。远端仅有文档增量。组件依赖导致估算明显上升时，先缩减非必要图表并复核需求，不直接整批迁回旧代码。

### 3.6 增加归因后的实验入口与 Trace 分页

状态：已实现。依赖：已有归因结果、探索草稿和分页组件。

在每条归因建议旁提供「按建议创建探索实验」。点击后进入探索实验的新建表单，带入归因结果的 `id/snapshotId/sourceId`、建议的 `target_kind/region`，以及问题、建议和预期影响。复用 `Page` 的导航回调、`ExplorePanel.initialDraft`、已有 `attribution` 绑定和初始版本读取，不新建后端流程或来源记录。具体字段以现有草稿契约为准。

表单清楚标明来源，自动定位目标与修改范围，读取对应区域的初始版本供确认。用户主要确认样本与预算，不必重新填写修改方案。Trace 只作归因证据，不能自动变成评估样本。来源失效、区域不可用或缺初始版本时展示具体原因，不能套入其他区域的默认值。

探索的产出为 candidate 及搜索评估记录，可能没有有效 candidate；页面应说明搜索得分不能替代独立验证。后续复用已有从 candidate 生成提案的入口，形成「归因建议 → 探索实验 → candidate → 提案 → 独立验证」。用户界面的「算法候选」统一使用小写 `candidate`，不改存储字段、命令或历史数据。

归因分析的 Trace 选择表每页显示 5 条，复用 `usePager/Paginator`，不修改归因历史每页 2 条的现有设置。翻页仅改变可见行，不清空跨页选择；「已选」显示全部页面的总数，生成任务提交全部已选 Trace 的 ID 与摘要，不只提交当前页。列表缩短时回落到有效页码。

刷新列表后应保留仍存在且摘要未变的选择；已删除或内容变化的 Trace 要明确提示并取消其原选择，由用户重新确认版本，不能静默替换为新摘要。当前后端返回完整目录，本项采用前端分页，不增加远端查询或新的持久化状态。

| 修改文件 | 增补内容 |
|---|---|
| 插件 `lib/client.js` | `AttributionResult/AttributionPanel` 的建议操作及 Trace 分页，`Page` 到 `ExplorePanel` 的草稿传递；先核对已有草稿字段 |
| 插件 `test/client.test.mjs`、`test/workbench-smoke.mjs` | 建议跳转与来源保留、正确区域和初始版本、翻页保留选择、跨页任务提交、刷新失配与页码回落 |
| 插件 `README.md/package.json` | 说明后续操作与分页，功能实施时更新版本 |

预计客户端新增或修改约 60–100 行，测试约 80–140 行；代码量以复用现有草稿和分页组件后的实际差异为准。验收至少使用两条不同区域的归因建议及 11 条 Trace：确认建议不会串入其他区域，分页呈现 5/5/1，跨页选择保留且提交完整，刷新后删除和变化的条目不会沿用旧选择。

## 4 顺序与理由

按依赖分批实施，每批单独验收。先让已有证据可见，再决定哪些记录能比较，避免用展示层掩盖数据缺失。

| 批次 | 内容 | 验收重点 |
|---|---|---|
| 第一批 | 3.1 记录、详情、双实验对比 | 五 Tab 不变，两类记录可读；bootstrap 失败不挡历史；事件选中和返回正确 |
| 第二批 | 3.2 字段、版本和跳转 | 预期不冒充结果；Trace 续接、报告过期及轻量模式可辨；样本和判定证据访问受限 |
| 归因流程增补 | 3.6 建议进入探索与 Trace 分页 | 每条建议带正确来源和范围；每页 5 条，跨页选择完整提交，刷新不静默更换版本 |
| 第三批 | 3.3 前沿 | 方向正确、条件齐全；不混搜索和探索性验证；不修改 Decision |
| 文档交付 | 3.4 远端接口 | 只审契约，无远端实现；可与本地观测改造并行评审 |

单元测试覆盖新旧记录、孤立关联、重跑、摘要变化、受保护答案、路径越界和异步返回串记录。前沿覆盖相反方向、相等点、缺值、无效数值、协议/样本/模型/约束/基线不一致及旧请求兼容。既有统计特征测试必须继续通过。

端到端沿用开发宿主和固定合成数据，不调用付费模型。准备可比验证记录形成前沿和被支配点，再加入搜索、探索性验证、缺信息和不同版本记录；实际点击列表、详情、对比、证据和返回。补上 Async Trace 续接后旧摘要失配、`report: off`、报告 `stale/failed` 场景。开发宿主通过后再做 DSH 正式宿主验收，两者分开记录。

```powershell
python -m unittest tests.self_evolution.test_workbench_views tests.self_evolution.test_rsi_observatory tests.self_evolution.test_rsi_prep
node dsh-plugins/dsh-rsi-observatory/test/host.test.mjs
node dsh-plugins/dsh-rsi-observatory/test/client.test.mjs
node dsh-plugins/dsh-rsi-observatory/test/workbench-smoke-run.mjs
```

## 5 明确不做

本次不实现补齐功能，同步上游不等于功能完成。后续实施不新建 RSI 框架、记录库或关系库，不修改搜索算法、统计检验、判定阈值和样本准入，不自动采纳或交付提案。

打分器遵循 RFC #506 的对象分派、现有评分定义与 rubric，不增加自定义代码编辑器、动态插件框架或新的评分语义。在线评估和远端样本池只设计接口，不实现连接、认证、上传、同步或远端存储。

整批恢复旧客户端迁移较快，但会带回过时导航、样式和流程，所以只复用必要组件。全部重写可统一形式，但会重复已有缺失处理、统计限制及测试，所以也不采用。两轴图不引入通用可视化框架。

原始讨论见 [RFC #506](https://github.com/pillumina/ascend-sleuth/issues/506)。

界面需求见[实验台设计补充](https://github.com/pillumina/ascend-sleuth/issues/506#issuecomment-7029181819)。

历史组件可由 `git show '6effa72f^:dsh-plugins/dsh-rsi-observatory/lib/client.js'` 核对。

## 6 风险与触发条件

| 风险 | 触发时的处理 |
|---|---|
| 旧记录缺协议、模型或样本版本，前沿没有可用点 | 显示缺失清单；用明确标注的合成数据验收计算，不伪造真实比较结果 |
| judge 文件包含本次结果，摘要不同未必代表评分协议不同 | 保留现有保守检查；区分结果身份与评分协议身份需另行评审，不为绘图放宽 |
| Trace 续接、报告修订导致引用变化 | 按摘要拒绝历史原文读取，显示失配；不以最新文件覆盖历史证据 |
| 缺可靠文件定位，追溯只能展示摘要 | 先提供已有引用；需增加写侧引用时单独确认字段和必要性，不建第二份存档 |
| 信息过密、首屏变慢 | 首屏只读索引与选中记录；证据按需加载、折叠、分页，不展开全部历史或事实旁路文件 |
| 上游或工作台再次前进 | 重新核对基线、组件契约和字段，不把代码量估算当作既定实现 |

本计划不包含真实模型效果验证。合成测试通过只能证明映射、交互和计算符合契约，不能证明提案改善了真实诊断。
