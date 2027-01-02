# 诊断观测机制：记录、汇总与指标口径

每一次故障诊断都在工程师本机完成，原始轨迹与日志也只留在本机，不会直接进入代码库。真正提交到仓库的，是剥离了现场隐私之后的聚合计数与趋势快照。本文从架构视角说明整套观测数据面的层次划分、文件职责、解耦规则与失败边界。

如果你需要修改轨迹字段、汇总脚本、观测面板或知识整理流程，这篇文档就是你的设计参考。阅读前可以按需对照三份关联文档。诊断六步各自写入哪些轨迹字段见 [diagnosis-trace.md](../../skills/diagnose/references/diagnosis-trace.md)；日常执行命令与报错恢复见 [metrics.md](../guide/metrics.md)；整体演进节奏见 [evolution-mechanism.md](evolution-mechanism.md)。如果只是想拿到一次故障的诊断结论，不必阅读本文。

关于这套方案的取舍背景与被否决的替代设计，请查阅 [ADR-0011](../adr/0011-diagnosis-observability-data-plane.md)；另见 [ADR-0012](../adr/0012-generated-views-main-owned.md)；现场报告规则见 [ADR-0013](../adr/0013-field-metrics-reporting.md)。本文只讨论观测数据面本身，不涉及诊断流程内部规则（`skills/diagnose/`）、通用记录契约（[records.md](records.md)）和评估集构建（[evaluation.md](evaluation.md)）。

## 1 要解决什么问题

整套观测机制围绕五个核心问题设计：一次诊断在本地留下哪些产物；本机多次诊断如何汇总成仓库里可追踪的读数；观测数据如何与案例库和先验库彻底解耦；多人并行提 PR 时同一条案例的计数改动如何避免冲突；以及工程师事后回报「已解决」或「未解决」时，排序读数如何准确同步更新。

在引入这套数据面之前，系统存在五个可以在本机直接复现的缺口：缺少把轨迹汇总成单次成本和触达知识的脚本；汇总口径只落到条目级一处；十个指标虽然已有产出且在白名单内，但连续 8 期快照一次也没写进去；归因比读错了键名导致读数恒为 0；三期现场快照的反馈捕获均为 0，使误诊率与归因比始终没有分母。这些历史证据汇总在 [ADR-0011](../adr/0011-diagnosis-observability-data-plane.md) 的背景表中。

本文同样明确四件事不在解决范围内：诊断执行规则归属 `skills/diagnose/` 正文；知识检索继续保持轻量索引，不引入向量库（[ADR-0002](../adr/0002-retrieval-no-rag-lightweight-index.md)）；所有容量线与告警阈值只由人工修改；逐会话明细只留在本机，跨部署统计统一只交换聚合后的现场读数。

## 2 四层数据模型

观测数据分为四层：除最底层的单次诊断明细因含现场信息只留在本机外，其余三层都会提交到仓库。

| 层级 | 记录内容 | 主键 | 写入方式 | 是否纳入 git |
|---|---|---|---|---|
| 单次诊断明细 | 本次诊断的路由、步骤、成本、结论、触达条目以及逐次工具调用账单 | `session_id` | 诊断结束后由脚本从轨迹与会话日志汇总 | 否，包含客户现场信息 |
| 条目使用记录 | 某条案例或先验在每一周的使用计数，按部署全量重算 | 条目 id 与 ISO 周 | 知识整理时由脚本扫描本机全部 trace 重算覆盖 | 是 |
| 周期快照（期） | 单期内的结构与内容流程读数 | 期号（每期一个文件） | 由快照脚本产出，经维护者复核分母后提交 | 是 |
| 跨部署现场读数 | 一台部署截至当前时刻的诊断效果聚合（仅含比率与分母，不含会话号） | 部署标识与时间戳 | 知识整理结束时由 `scripts/metrics_field.py` 产出 | 是 |

```mermaid
flowchart LR
    TR["轨迹<br/>traces/&lt;session_id&gt;.yaml"] -->|"结束时汇总"| EP["单次诊断明细<br/>metrics/entry-activity.local/"]
    LG["harness 会话日志<br/>token 与工具耗时"] -->|"按会话关联"| EP
    EP -->|"知识整理时从全部 trace 重算"| PF["metrics/entry-activity.d/deploy-&lt;部署&gt;.yaml<br/>覆盖式快照（进 git）"]
    PF -->|"聚合"| EA["metrics/entry-activity/&lt;部署&gt;.yaml<br/>生成物"]
    EP -->|"需要留档时组装"| TD["metrics/timeline.d/&lt;期号&gt;.yaml<br/>源文件（进 git）"]
    TD -->|"合并"| TI["metrics/timeline.yaml<br/>生成物"]
    TR -->|"知识整理结束时累计"| FD["metrics/field.d/&lt;部署&gt;-&lt;时间&gt;.yaml<br/>源文件（进 git）"]
    FD -->|"每台取最新并按周相加"| FI["metrics/field.yaml<br/>生成物"]
    EA -->|"本期增量与排行"| V["观测面板"]
    TI -->|"趋势与体检"| V
    FI -->|"跨部署现场趋势"| V
```

这张数据流图守住了三条边界。首先，单次诊断明细是纯派生视图，永远不会反向写回原始轨迹。其次，条目使用记录与周期快照各管各的粒度：前者以单次全量覆盖保证无重复计数，后者按期追加以沉淀长期趋势。最后，所有提交进仓库的跨部署数据都只携带聚合统计，逐会话的命令摘要与现场路径永远停留在本地。

## 3 核心机制

### 3.1 单次诊断的本地产物与成本切窗

一次完整的本地诊断会产生四份原始产物，观测链路在此基础上派生出第五份汇总明细，供面板与后续汇总脚本消费：

| 产物 | 存放路径 | 主要内容 |
|---|---|---|
| 原始轨迹 | `traces/<session_id>.yaml` | 顶层元信息与按步骤记录的事件列表 |
| 诊断报告 | `traces/<session_id>.report.md` | 面向工程师的人读结论，与轨迹同目录 |
| 证据原件 | `traces/evidence/<session_id>/` | 工程师提供的原始日志与截图 |
| 会话账单 | DSH 会话日志 | 模型提供方返回的 token 用量与工具耗时，按会话关联 |
| 诊断明细 | `metrics/entry-activity.local/<session_id>.yaml` | 综合前四项产出的结构化明细，包含工具调用明细与成本统计 |

轨迹里的 `session_id` 由诊断流程自行命名，而运行器（harness）的会话号是另一套编号；轨迹顶层可通过可选字段 `harness_session` 建立两者的映射。如果两者无法关联，该次会话的成本与工具分布字段会保持留空并在输出里如实说明，绝不用估算值硬填。

即使关联成功，会话日志记录的也是整段对话的累计账单：如果工程师在同一段对话里连续排查了两个故障，两份诊断都会关联到同一份累计用量。为了得到更贴近单次故障的成本，明细会额外按轨迹的 `created_at` 到 `ended_at` 切出一个时间窗口 `cost.window`；若未记录 `ended_at`，则退而采用 `updated_at` 并标记 `bound_to: updated_at`。由于窗口边界取自轨迹中手动记录的时间戳，`cost.window` 属于成本下限，而 `cost.tokens` 仍保留整段会话的累计值作为对照。

如果本机存留的是缺少 `cost.window` 的旧格式明细，面板在展开该诊断时会自动调用 `trace_entry_activity.py --local-only` 重建一次。该命令只更新 `metrics/entry-activity.local/`，绝不触碰入库快照；入库快照统一由知识整理的 `--apply` 负责。

下表列出单次诊断明细的核心字段，以及它们在汇总进仓库时的形态变化：

| 字段 | 本机明细（逐会话） | 进仓库后的聚合形态 | 数据来源 |
|---|---|---|---|
| `session_id` | 诊断会话号 | 仅作本机关联键，不入库 | 轨迹顶层 |
| `window` | 诊断起止时间 | 会话时长分布 | `created_at` 与 `updated_at` |
| `detected` | 框架、平台与故障类别 | 按类别统计的会话数 | 轨迹顶层 |
| `route` | 路由命中的命名空间、候选数、加载条数与命中案例 | 路由准确率与漏检类别；候选上限见 [ADR-0004](../adr/0004-capacity-governance.md) 的 `soft_cap` | `triage`、`load_index`、`load_full`、`hit` |
| `steps` | 步骤序列与各动作执行次数 | 动作分布、步数中位数与 P90 | 轨迹事件计数 |
| `tool_calls` | 逐次工具调用的工具名、耗时、成功标记与命令摘要 | 生成物 `tools` 段：总次数、耗时中位数与 P90、失败与超时数 | 关联的会话日志 |
| `touched` | 触达的案例 id 与先验 id 及其触达方式 | 汇总为条目使用记录 | `hit`、`load_full`、`reference_lookup`、`excluded_cases` |
| `outcome` | 诊断最终状态与是否产出修复建议 | 反馈捕获与误诊率的分母依据 | 顶层 `status`、`resolved_at`、`outcome.fix_emitted` |
| `feedback` | 现场回报的案例 id、结果与确认日期 | 反馈捕获与误诊率分子 | 顶层 `feedback` |
| `sedimented` / `sediment_history` / `sediment_candidates` | 沉淀状态、每次变更记录、结构化沉淀候选与进度 | 面板的沉淀漏斗（诊断数到沉淀数再到转正数）与状态追溯 | 轨迹顶层同名字段 |
| `cost.tokens` | 未缓存输入、缓存读、缓存写与输出的会话累计值 | 会话成本中位数、P90 与按动作占比 | 会话日志按 `(turn, step)` 去重并优先取定稿 |
| `cost.window` | 窗口内调用次数、耗时、四类 token，以及窗外调用数与超 10 分钟长调用 | 单次诊断成本，用于跨会话比较哪类故障更昂贵 | 按轨迹 `created_at` 与 `ended_at` 切窗 |
| `cost.step_cost` | 每个诊断步的调用次数、耗时、token 与按工具拆分项 | 供维护者定位最昂贵的步骤 | 按轨迹事件 `ts` 切窗；缺少 `ts` 时整段为空 |
| `cost.index_read_tok` | 单次诊断读入的 token（四个分项） | 命名空间与类别组合格子的读入成本 | `scripts/index_read_cost.py` 实时计算 |
| `strength` | 结论证据强度等级 | 结论强度分布 | 见下方枚举表 |

以下四个字段的枚举值保留英文原值，确保文档与真实数据文件完全对应：

| 字段 | 合法取值 | 语义说明 |
|---|---|---|
| `strength` | `upstream-fix-merged`、`upstream-official-doc`、`upstream-maintainer-confirmed`、`engineer-report`、`investigation`、`self-report` | 结论的证据来源：命中案例时取其 `verification.source`；源码或现场推理取 `investigation`；来源会话自证取 `self-report` |
| `outcome.status` | `in_progress`、`resolved`、`escalated`、`archived`、`unknown` | `resolved` 只表示本次诊断流程已结束，不代表修复已在现场验证有效；后者只看 `feedback.outcome` |
| `feedback.outcome` 与 `feedback.entries[].outcome` | 前者为 `pending`、`resolved`、`not_resolved`、`partial`；后者为 `resolved`、`not_resolved`、`partial`、`not_applied` | `pending` 表示尚无现场回报；逐条目回报中的 `not_applied` 表示虽读了该条目但未执行其操作 |
| `sedimented.state` 与 `sediment_candidates[].status` | 前者为 `none`、`submitted`、`knowledge`、`archived`；后者为 `proposed`、`drafted`、`produced` | `sedimented.state` 仅标记案例的沉淀去向；`produced` 仅用于先验文档且必须附带 `ref_id` |

条目使用记录里的每一项计数都对应明确的触发事件，彼此职责不重叠：

| 计数键 | 语义 | 触发事件 |
|---|---|---|
| `selected` | 条目进入了候选视野 | 案例出现在 `considered_candidates`、`load_index`、`load_full` 候选列表中；`hit`、`quickly_check` 点名或跨面读取（`purpose: cross_domain`）同样计入 |
| `loaded` | 实际读取了条目正文 | `load_full` 的 `candidates` 包含该条目、`quickly_check` 点名或发生跨面读取 |
| `resolved` | 现场证实靠它解决了问题 | 出现 `{action: feedback, case, outcome: resolved}` 事件，或 `entries` 中对应条目为 `resolved`；顶层 `feedback` 仅作现状展示，不作为结算输入 |
| `misdiagnosed` | 现场证实未解决或仅部分缓解 | 同类 `feedback` 事件中 `outcome` 为 `not_resolved` 或 `partial` |
| `self_resolved` | 来源会话自行回报已解决 | 属于自证信号，与外部复现确认的 `resolved` 分开计数 |
| `lookups` | 检索了一条先验文档 | 每次 `reference_lookup` 事件计一次；`purpose: cross_domain` 除外，它计入对应条目的 `loaded` |
| `hit` / `miss` / `skipped` | 查到、查而未中、跳过未查（附理由） | 对应 `reference_lookup.outcome` 的三种取值 |
| `excluded` | 候选在核验中被排除 | 出现在 `excluded_cases` 或 `miss` 事件的 `excluded_cases` 列表中 |
| `purpose` | 查阅该先验的目的 | 对应 `reference_lookup.purpose`：`collect`、`signature`、`background`、`fix`、`procedure`；`cross_domain` 不计入此项 |

工具调用之所以保留逐次记录而不是只存总耗时，是因为单靠总耗时无法回答「哪个工具该加硬超时」「失败集中在哪一步」或「哪些读取从未被引用」。需要注意的是，生成物 `tools` 段里的 `p50_ms` 与 `p90_ms` 是按调用次数加权的各运行分位均值；跨运行分位数在数学上无法精确合成，因此生成物只提供量级参考，精确分布须查看本机明细，而总次数、失败数与超时数则是确定性精确计数。

此外，轨迹还为面板详情页保留了四类纯本地字段：现场环境与故障时间线、故障过程日志、上游查证记录以及追加式修订记录。它们不参与聚合也不提交仓库；具体定义见 [diagnosis-trace.md](../../skills/diagnose/references/diagnosis-trace.md)，统一由 `scripts/trace_transition.py --field content` 写入。

### 3.2 汇总时机与文件分工

所有需要入库的统计动作都集中在知识整理阶段完成，知识整理以单次运行为触发单位，而非强制的「每周批处理」。每次整理内部的执行顺序固定：处理 inbox、结算现场回报、外部对照结算、汇总本机记录、计算排序分、复审与退休、重建索引，最后按需生成周期快照与现场读数。各步骤的入口与产物见 [operations.md](operations.md) 第 3.5 节的七步表；完整操作命令见 [metrics.md](../guide/metrics.md)。至于收尾评估与深度优化轮，由于判据、失败代价和执行节奏都与日常整理不同，不会混在知识整理里运行，也不会合并进同一个 PR；详见 [evolution-mechanism.md](evolution-mechanism.md)。

`metrics/` 目录下的文件按「源文件、生成物、判据配置」三类明确分工：

| 文件路径 | 角色 | 写入方 | 读取方 |
|---|---|---|---|
| `metrics/entry-activity.d/deploy-<部署>.yaml` | 条目快照源：按本机全部 trace 全量重算覆盖，一行一条并自带 `week` | `scripts/trace_entry_activity.py --apply` | 聚合脚本 |
| `metrics/entry-activity.d/<周>.yaml` | 只读历史源：仅兼容早期迁移的 `kind: baseline` 行（现存 `2026-W42.yaml`） | 历史迁移脚本 | 聚合脚本 |
| `metrics/timeline.d/<期号>.yaml` | 周期快照源：每期一份，只追加不回改 | 快照脚本产出，维护者复核 | 聚合脚本 |
| `metrics/entry-activity/<部署>.yaml` | 生成物：单台部署按条目 id 汇总的视图 | `scripts/build_entry_activity.py` | 观测面板、知识整理 |
| `metrics/timeline.yaml` | 生成物：全部周期快照合并后的时间线 | `scripts/build_timeline.py` | 面板、体检器、演进看板 |
| `metrics/field.d/<部署>-<时间>.yaml` | 现场读数源：单台部署截至某刻的全量累计快照 | `scripts/metrics_field.py --apply` | 聚合脚本 |
| `metrics/field.yaml` | 生成物：各部署最新现场快照按周累计的结果 | `scripts/build_field.py` | 观测面板、体检器 |
| `metrics/gates.yaml` | 判据与阈值配置（不属于观测数据） | 人工维护 | 体检器、面板 |

条目记录之所以采用「一行一条自包含映射」的紧凑 YAML 格式，源于早期周文件启用过行级 `merge=union`：如果采用多行嵌套块，两人在相邻位置各插一段就会拼出非法 YAML。新的部署快照沿用了同一行格式，使读取脚本无需维护两套解析器：

```yaml
- {run: snapshot, deployment: local-a2, week: 2026-W42, sessions: 1, kind: case, id: VLLM-ASC-12430, selected: 3, loaded: 2, resolved: 0, misdiagnosed: 0, self_resolved: 0, excluded: 0}
- {run: snapshot, deployment: local-a2, week: 2026-W42, sessions: 1, kind: ref,  id: cann-runtime-error-codes, lookups: 6, hit: 5, miss: 1, skipped: 0, purpose: {signature: 3, background: 2, fix: 1}}
- {run: snapshot, deployment: local-a2, week: 2026-W42, sessions: 1, kind: tool, id: grep, calls: 41, p50_ms: 900, p90_ms: 9200, errors: 2, timeouts: 1}
```

合并策略在 `.gitattributes` 里按文件族严格隔离：仅对只读兼容的历史周文件（`20[0-9][0-9]-W*.yaml`）保留 `merge=union`，覆盖式的部署快照 `deploy-*.yaml` 不启用 union。一旦两人同时更新了同一部署的快照，git 会直接按常规冲突拦下，任意保留一侧后再跑一次 `trace_entry_activity.py --apply` 即可恢复，无需手工合并行数据。

快照行遵循几条确定性约束，用来保证「同一批 trace 重跑两遍，输出逐字节一致」：

- 行内不记录运行时间戳、`checkout` 或 `kb_rev`，`run` 固定写 `snapshot`（历史基线行写 `baseline-<日期>`，周号由文件名给出），检出版本交由 git 历史追溯。
- 同一个条目在同一周的触达计数与现场回报合在同一行，所有计数键即便为 `0` 也显式写出，避免读取方因为区分「缺键」和「零值」产生静默错误；唯一的例外是五键映射 `purpose`，只写出非零项。
- 聚合脚本按条目 id 求和，而非取最后一行；唯一键 `(deployment, week, kind, id)` 由 `scripts/verify_entry_activity.py` 强制查重。
- 误诊归因不落进条目行，而是由 `scripts/metrics/compute.py` 的 `session_attribution` 从轨迹实时计算：误诊对象取 `feedback` 指定的案例（而非初始 `hit`），按会话取最后一条非 `fix_basis` 归因，报告中的 `unattributed` 则由 `misdiagnosed - case_error - execution_error` 派生。晚到的归因在下一次上报时自动生效。
- `week` 的归属按事件时间判定：现场回报取最后一条有效 `feedback` 事件的 `at` 或 `confirmed_at`，选中、加载与工具行取轨迹 `created_at` 所在的 ISO 周，仅在时间缺失时退回当前周。若后续结论改判或撤销，重算后旧周自然归零、新周生效，不再产生负向冲销行。

多台部署并行协作时，每台部署的记录都带 `deployment` 字段，并各自生成独立的 `metrics/entry-activity/<部署>.yaml`，互不覆盖；观测面板只读取本部署那一份。`deployment` 按五级优先级解析：环境变量 `ASCEND_SLEUTH_DEPLOYMENT`、用户配置 `~/.config/ascend-sleuth/deployment-id`（首次写入时自动生成）、`sleuth.config.yaml` 中的 `deployment.name`、旧版只读路径 `.local/deployment-id`（首次写入时自动迁往用户配置），以及主工作目录名（仅当用户配置不可写时兜底）。同一仓库下的所有 worktree 都会解析出完全相同的部署标识，不会误用 worktree 子目录名。

条目快照随知识整理 PR 提交进仓库供中心算分，里面只有按 `(deployment, week, kind, id)` 聚合后的数字，不含会话号与客户原文；逐会话明细和会话日志继续留在本地。跨部署的诊断效果比率则走下一节的现场读数通道。

### 3.3 跨部署现场读数通道

中心仓需要回答「真实现场的命中率、误诊率和路由准确率究竟如何」，但只有实际运行过诊断的机器才能算出这些指标。按 [ADR-0013](../adr/0013-field-metrics-reporting.md) 的 2026-12 修订，诊断侧使用指标统一收归这一条通道；每台部署在知识整理结束时提交一份聚合报告：

| 设计维度 | 现行规则 |
|---|---|
| 部署标识 | 首次写入时在 `~/.config/ascend-sleuth/deployment-id`（Windows 为 `%APPDATA%`）生成形如 `ascend-sleuth-1a2b3c4d` 的稳定标识；支持用环境变量或 `sleuth.config.yaml` 覆盖；重新克隆仓库不会改变标识 |
| 全量累计快照 | `python3 scripts/metrics_field.py --apply` 产出 `metrics/field.d/<部署>-<YYYYMMDD-HHMM>.yaml`。每份文件都是截至当前的全量累计而非增量，因为现场回报经常滞后于诊断结束，增量口径会永久遗漏迟到的反馈 |
| 聚合字段白名单 | 仅允许提交 `scripts/metrics/schema.py` 中 `FIELD_FIELDS` 列出的字段：`sessions_total`、`sessions_in_progress`、`sessions_duplicate`、`retrospective_sessions`、`tier2_hit`、`unreported_hits`、`pending_hit_sessions`、`oldest_pending_days`、`hit_rate`、`resolution_rate`、`misdiagnosis_rate`、`routed_accuracy`、`by_category_hit`、`feedback_capture`、`trace_completeness`、`triage_miss_classes` 与 `stop_reasons`；含会话号的 `reference_detail` 与 `triage_miss_sessions` 只留本机 |
| 事后整理会话 | 标有 `origin: retrospective` 的会话不进入任何比率分母，但必须显式计入 `retrospective_sessions`（本地 `trace_metrics.py` 记作 `retrospective_excluded`），防止会话从统计中悄然消失 |
| 坏结局条目段 | 可选的 `entries` 与 `references` 段只收录出现坏结局的条目（案例 `misdiagnosed > 0`、先验 `fix_basis > 0`），附带分母、归因拆分与 `last_bad_week` |
| 本机状态留存 | `.local/field-state.json` 按会话保存累计指标与归因，迟到的回报会原地更新对应会话的结论，即使本地清理了历史 `traces/` 也不会丢账 |
| 中心聚合规则 | `python3 scripts/build_field.py` 为每台部署取最新一份报告，按周累加各部署计数，比率按 `ok / total` 加权计算，输出 `metrics/field.yaml`；趋势曲线反映的是累计口径而非当周增量 |
| 部署发现与可见性 | 部署集合直接从已提交报告的 `deployment` 字段发现，不要求预先登记；从未上报的部署不可见，部署名拼错或换名会静默产生新部署。体检器对超期未报、零报告或本部署未报均给出 warn，阈值读 `metrics/gates.yaml` 的 `field:` 段 |
| 跨部署条目复审 | 中心按条目 id 跨部署求和：`case_error` 进入待复审案例，`execution_error` 单列为流程改进线索，先验的 `fix_basis` 只看次数不算比率；按 `gates.yaml` 的 `review_window_days` 筛选近期异常，累计计数照常保留，系统绝不自动退休条目 |
| 近期与超期判定 | 上次上报距今天数不超过 `field.report_stale_days` 计为近期，超过计为超期，缺少上报时间则两边都不计。面板按经过时长四舍五入，体检器按日历日做差，在跨日边界上最多相差 1 天 |

需要守住两条边界：`metrics/timeline.yaml` 仅反映中心仓自身的结构与流程快照，与跨部署的 `metrics/field.yaml` 各自独立，两者绝不相加；下游 fork 产生的现场报告留在 fork 内部，不随上游同步合并。

### 3.4 与知识库解耦及排序算分

为了防止高频观测读数不断污染知识正文并引发合并冲突，系统严格执行「观测留在 `metrics/`，知识留在 `knowledge/`」的三条解耦约束：

1. **计数不进案例文件**：案例正文中不再存放 `hits`、`misdiagnoses`、`last_hit` 或 `self_resolved`，所有使用计数统一记入 `metrics/entry-activity.d/`。
2. **排序分是纯派生值**：`scripts/score_entries.py` 以使用计数和案例冷启动先验为输入计算排序分，结果只写入索引生成物 `knowledge/_index.yaml` 与 `knowledge/_index/*.list`。案例文件只因内容修订或存续决策而改动，不因观测波动而改动。
3. **人工干预走显式覆盖**：确需人工调整排序时，在案例中填写可选字段 `score_override`（含 `score`、`reason`、`by`）并走高风险两人复核。该覆盖优先于算分逻辑，并在条目退休或改 id 时自动失效，重新启用须重新填写。

以下是七类相关数据的存放位置与写入方对照：

| 数据类别 | 存放位置 | 写入方 | 更新时机 |
|---|---|---|---|
| 选中、加载、检索三态与排除计数 | `metrics/entry-activity.d/deploy-<部署>.yaml` | 汇总脚本 | 每次整理从本机全部 trace 全量重算 |
| 现场确认解决与自证解决计数 | 同一份部署快照 | 结算流程 | 每次整理按最后一条有效 feedback 重算 |
| 上游对照验证记录 | 案例正文中的 `validation_record` | 外部对照结算 | 每次整理按需写入 |
| 排序分数 | `knowledge/_index.yaml` 与 `knowledge/_index/*.list` | 索引重建 | 随知识变更或主干自动重建更新 |
| 历史基线条目的 `last_hit` | 生成物中对应条目的字段 | 汇总脚本 | 从早期迁移的基线行中直接带入，不另存他处 |
| 案例正文与存续状态 | `knowledge/` 下的案例文件或 `_archive/` | 复审与退休 | 仅在出现明确内容信号时修改 |
| 人工覆盖分 | 案例的可选字段 `score_override` | 人工（两人复核） | 极少数例外场景 |

排序算分内置了一条**小样本保护规则**：当某条案例的有效反馈（未衰减原始计数 `resolved + misdiagnosed + self_resolved`，含历史基线累计值）不足 3 条时，用于排序的 `score` 会停留在冷启动先验分，不随单次偶发结果大起大落。这样既避免一次误诊就把常用案例打到队尾，也防止一次偶发成功把罕见案例抬到前列。与此同时，`scripts/score_entries.py --json` 仍会输出 `feedback_count`、`feedback_sufficient` 与 4 位小数的 `raw_posterior`，让人工审阅看清早期趋势而不干扰线上排序；`score_override` 优先于该保护门槛。

由于索引依赖使用记录来计算分数，缺少活动记录的条目会自动退回冷启动先验分，构建脚本会在索引头注释中写明分数来源，体检器则按 `entry_activity_stale_days` 提醒记录缺失或过期。需要注意的是，记录过期只触发体检提醒，不会随日期推移自动衰减索引里的分数，否则主干生成物会在没有任何知识改动的情况下凭空变红。

在汇总口径上，算分脚本会跨全仓读取**所有部署**的 `metrics/entry-activity/*.yaml` 并按条目 id 求和，确保全仓共享的索引在任何一台机器上重建结果完全一致；面板里的条目使用排行则继续按当前部署隔离展示。记录键一律取条目自身的 `id` 字段，用 `kind` 区分 `case` 与 `ref`，并辅以全库 id 唯一且案例文件名与 id 一致的校验。

历史 `confidence` 块的迁移已经一次性完成：早期案例正文里的累计计数已由 `scripts/migrate_confidence_baseline.py` 迁移为 `metrics/entry-activity.d/2026-W42.yaml` 中 `kind: baseline`、`run: baseline-<日期>` 的基线行，并附带原有的 `last_hit`。汇总脚本会把基线行计入 `totals` 并保留其 `last_hit`，但不会把它算入 `by_week`、本期增量或「近期有活动」。平时非基线条目的 `last_hit` 不单独存储，直接由最近一次出现 `resolved` 或 `misdiagnosed` 的周推导。

### 3.5 现场反馈如何传导至排序

工程师的现场反馈在全链路中只写入一次原始轨迹，其余读数全部由脚本派生，从结构上杜绝多处计数对不上的问题：

1. **记录回报**：工程师在续接追问中确认修复结果后，轨迹追加一条 `feedback{case, outcome, confirmed_at}` 事件，诊断主流程保持不变。
2. **全量重算快照**：知识整理时运行 `trace_entry_activity.py --apply`（兼容入口 `settle_trace_feedback.py --apply` 写同一份文件）。脚本扫描本机全部 trace，取每个 `(session, case)` 与 `(session, 条目)` 最后一条有效 `feedback` 事件，折算进对应 id 与对应周的快照行，累加 `resolved`、`misdiagnosed` 与 `self_resolved`。
3. **重算分数与索引**：同一次整理流程重新计算排序分；PR 合入后由主干重建任务更新索引生成物，整个过程不触碰案例正文。
4. **生效于下一次检索**：快照与索引纳入版本控制，新排序在下一次诊断加载索引时生效。

这套链路的准确性依靠三条不变式：彻底取消本地游标，每次重跑都是「此刻本机全部 trace 集合」的纯函数，不存在重复计分；迟到的反馈按实际确认时间归入对应周，不回头篡改已归档的历史期；跨机器协作时各部署维护各自的快照文件，互不覆盖。如果反馈引用的案例 id 在知识库里查不到，脚本会报错并将其列入清理清单，不会擅自改写历史轨迹；如果一次诊断先命中了案例 9005、最终沉淀出新案例 12430，两条 id 会如实分记各自的行（9005 记被选中，12430 记被选中与解决）。

### 3.6 指标准入标准与强度分级

任何一项指标想留在系统里，必须先答清五个问题：谁来读它；读完后做什么决策；指标变坏时下一步动作是什么；分子分母的定义以及覆盖哪些会话和检出；这个数字是如何产出的。答不出这五个问题的指标直接删掉。

第五个问题的答案被结构化地分成四个**证据强度等级**，登记在 `metrics/gates.yaml` 的 `metric_strength` 段，由 `scripts/build_timeline.py` 写入 `metrics/timeline.yaml` 供面板直接标注，并由 `scripts/verify_metrics.py --check` 强制校验所有已入库指标均已声明强度：

- **确定性**：直接来自脚本解析、确定性计数或模型计费账单。
- **代理**：用可计算的近似量替代难以直接测量的真实量。
- **自报**：由 agent 在轨迹中自行记录的判断或深度。
- **人工**：只能由工程师在真实环境验证后给出。

下表汇总全部在册指标。「现状」只取「已落地」与「蓝图」两值，目前仍处于蓝图的共有三项（漏检类别位置、无效探索与相似条目对）。同一含义只允许定义一次，新增指标前先确认是否属于既有行的同义表述：

| 分组与指标 | 读者与对应决策 | 读数变差时的下一步 | 分母与覆盖范围 | 强度 | 现状 |
|---|---|---|---|---|---|
| 路由准确率、候选召回与命中位次 | 维护者：调整 triage 词法、补充案例或优化排序键 | 定位漏检类别与样本落在哪个命名空间格子；| 已判定路由的会话、带预期答案的回放样本 | 确定性 | 已落地 |
| 跨部署现场读数（命中率、误诊率、路由准确率） | 维护者：评估真实效果并追踪超期未上报的部署 | 催促超期部署补报；比率下降时先核对分母与平台类别分布 | 各部署现场报告的全量累计 | 确定性 | 已落地（`metrics/field.yaml`） |
| 条目级坏结局（案例归因与先验 `fix_basis`） | 维护者：定位需要复审的具体条目 | 按 `review_window_days` 查近期异常；`case_error` 改案例，`execution_error` 改流程 | 出现坏结局的条目，分母为 `resolved + misdiagnosed` | 确定性 | 已落地（`metrics/field.yaml` 的 `entries` 与 `references`） |
| 降级检索挽救与先验读取三态 | 维护者与作者：判断是案例缺口还是缺少先验 | 案例缺口补案例，流程问题改说明，按三态分流处理 | 全部诊断会话、走先验读取的会话 | 确定性 | 已落地 |
| 漏检类别 | 维护者：补充 triage 词法或调整分类归属 | 按漏检类别补齐路由关键词 | 未路由命中的会话 | 确定性 | 蓝图：轨迹已有产出，期文件暂无位置 |
| 步数、分步成本与单次诊断成本 | skill 维护者：裁剪最贵步骤并比较各故障类别开销 | 优先改造高频出现却不推进结论的动作；| 全部诊断会话、含会话日志且带 `ts` 的会话 | 确定性（单次成本为下限） | 已落地 |
| 工具耗时与失败分布 | 维护者：评估哪些工具需要设置硬超时 | 定位最耗时或最常失败的调用形态 | 该工具的总调用次数 | 次数与失败数确定性，跨运行分位为代理 | 已落地 |
| 一次诊断的读入成本 | 维护者：治理超预算的索引读路径 | 对照四个读入分项定位具体超标路径 | 全部诊断会话 | 确定性 | 已落地 |
| 停止原因 | 维护者：评估诊断在当前位置终止是否合理 | 先补齐未记录停止原因的会话 | 全部诊断会话 | 确定性 | 已落地 |
| 无效探索 | 维护者：评估是否更换探索策略 | 在历史决策树上离线打分对比同策略基线 | 历史决策树 | 代理 | 蓝图：缺离线打分代码 |
| 词表合规与反馈捕获 | 维护者：补齐词表并判断学习链路是否有真实输入 | 逐条核查违规事件；反馈捕获为 0 时将误诊率与归因比标为不可解读 | 全部事件、产出结论的会话 | 确定性 | 已落地 |
| 现场解决计数 | 排序与退休流程：触发降权或复审 | 连续两次未解决转人工复核 | 已有现场回报的会话 | 人工 | 已落地 |
| 外部对照结果 | 维护者：校准案例内容是否与上游事实一致 | 无上游 issue 或 PR 关联的案例标为不可对照 | 有上游关联的案例 | 确定性 | 已落地 |
| 归因比 | 维护者：修复误诊前先区分案例错还是执行错 | 缺少归因时先补归因事件再改内容 | 已归因的误诊会话 | 自报 | 已落地（两种键名均支持） |
| 结论强度分布 | 维护者与读者：区分可靠结论与弱证据推断 | 弱强度结论不得直接升格为高置信事实 | 产出结论的会话 | 自报 | 已落地 |
| 条目使用与长期零选中 | 知识整理：决定复审、降权、合并或补充样例 | 高选中低解决时重点复审；零选中时先查触发词面 | 当期选中数与全库条目 | 确定性 | 已落地 |
| 格子读入成本 | 维护者：决定何时拆分索引或按平台切分 | 查看对应格子的实际读入 token | 绝对量，无分母 | 确定性 | 已落地 |
| 草稿校验通过率 | 维护者：把控新增草案质量 | 按报错补齐草案缺失字段与章节 | 待审草案 | 确定性 | 已落地 |
| 相似条目对 | 知识整理：合并重复或高度重叠的条目 | 对检出的候选对逐一人工确认 | 整理流程检出的条目对 | 代理 | 蓝图：缺相似度检出代码 |
| 改进项积压 | 维护者：积压超限时暂停产出新改进项 | 优先清理待合入的既有改动 | 绝对量，无分母 | 确定性 | 已落地 |
| 预测实测三态、采纳与拒绝比 | 评审者与维护者：判断改进卡可信度与拒绝机制是否生效 | 补跑判据或补写预期；拒绝率为 0 时审查采纳记录质量 | 卡片总数与终态卡片数 | 确定性 | 已落地 |

### 3.7 面板消费契约

面板的每一块视图都必须对应一个明确的工程判断。为了避免前后端各自计算口径分叉，面板只读取现成的生成物与本机明细：累计读数卡读取 `metrics/entry-activity/<部署>.yaml`、`metrics/timeline.yaml` 与 `metrics/field.yaml`，单次诊断卡读取本机明细。带示例数据的版式示意集中在 [panel-observability-demo.html](../diagrams/panel-observability-demo.html)；各区块必须呈现的信息如下：

| 视图卡片 | 区块 | 必须展示的内容 |
|---|---|---|
| 单次诊断 | 结论 | 会话号、最终状态、结论强度等级、一句话根因、命中案例与排序分、沉淀目标案例及现场回报状态 |
| 单次诊断 | 各步 | 步骤名称、单步成本占比、并发执行分组以及返工标记 |
| 单次诊断 | 检索 | 展开条数、排除条数、命中条目与被排除 id 列表；先验的命中、未命中、跳过次数及消费点分布 |
| 单次诊断 | 成本 | 四类 token 消耗、工具总耗时与最慢单次调用、单次诊断读入成本的四个分项 |
| 单次诊断 | 本次没记 | 明确列出本次缺少数据的字段；原始字段存在但无法算出结果的归入「不可解读」 |
| 累计读数 | 覆盖与不可解读 | 部署标识、期号、覆盖的会话数与期数；列出缺分母导致不可解读的指标及所缺分母；样本不足项标出「小样本」 |
| 累计读数 | 需处理 | 待处理告警数量以及体检判据的评估完成进度 |
| 累计读数 | 条目使用 | 本期增量榜与跨期累计榜，逐条给出 id、标题与计数；累计榜额外提供「最后一次」列 |
| 累计读数 | 现场读数 | 各部署负责人、最近上报时间及按周累计的命中、误诊与路由趋势；缺分母标「缺分母」；读不到生成物时展示缺失提示与重建命令 |
| 累计读数 | 长期零选中 | 本期与跨期均未被选中的案例数，并明确提示「不单凭零选中退休条目」 |
| 累计读数 | 变差与本期该做 | 每项变差的读数附带阈值或基线对照及对应动作；给出 3 到 5 条本期优先事项，每条落到具体操作 |

展示层有两条不可破的红线：没有采集到数据的格子必须写「本次没记」，绝不填 `0`；缺少分母的比率必须写「不可解读」，同样绝不填 `0`。

## 4 边界与失败模式

| 边界情形 | 系统行为 |
|---|---|
| 反馈捕获为 0 | 误诊率与归因比标记为「不可解读」而非 `0`，面板明确告知属于无数据而非零误诊 |
| 某指标本期无数据 | 源文件不写入该键，面板显示「本期未采集」 |
| 某一周无任何使用计数 | 快照中不生成该周记录；生成物的 `covered.weeks` 只列出存在计数的周 |
| 轨迹引用了知识库里不存在的 id | 报错标出该 id 及所属运行，不计入排行，并列入清理清单 |
| 快照被误改、合并出现同键重复行或多人并发改同一部署 | `deploy-*.yaml` 不配 union，并发直接触发常规 git 冲突；任选一侧后重跑 `trace_entry_activity.py --apply` 即可覆盖修复；若已出现同键重复行，读取方暂取首行，`verify_entry_activity.py` 报红并提示重跑 |
| 跨时区部署或面板读不到生成物 | 按写入机器本地 ISO 周归周并按 `deployment` 分组；缺少生成物时直接展示文件名与重建命令，绝不退回面板自行求和 |
| 在 worktree 中执行整理，或缺少 git 环境 | 共享本机文件自动解析回主工作目录；无 git 环境时退回当前目录并给出提示，避免悄悄产出空指标 |
| 本机清理了历史 `traces/` | 跨部署现场读数依托 `.local/field-state.json` 保留历史累计，不会缩水；条目快照则反映当前留存轨迹，变化会在 PR diff 中清晰可见 |
| 两个 worktree 同时组装新的一期 | 期号碰撞自动追加后缀，不同期分别写入独立文件，互不覆盖 |
| 结论来自来源会话自证或 agent 自行判定 | 证据强度写入数据并在面板显式标出「自证」，不与确定性或现场确认数据混为一谈 |
| 超过观察窗仍无现场回报 | 标为存疑并提醒人工跟进；更完整的正式降级状态设计见 [records.md](records.md) |

## 5 未落地蓝图与被否决方案

对照第 3.6 节，目前仍有两组蓝图项尚未补齐代码实现：

| 蓝图项 | 当前缺口 | 后续落地方式 |
|---|---|---|
| 漏检类别与漏检会话入期 | `scripts/trace_metrics.py` 已从轨迹算出相关字段，但周期快照里尚无对应字段位 | 评估确认值得保留后，将其加入期文件白名单并在快照组装时写入 |
| 相似条目对检出与无效探索离线打分 | 分别缺少条目相似度检出脚本与历史决策树打分代码 | 相似度检出先接入整理摘要供人工逐对确认；离线打分待前置条件齐备后另行立项 |

设计阶段被否决的替代方案主要集中在三类错误方向：一是把记录与分数放错位置（如写回案例正文、按条目拆分海量小文件、塞进期文件的 `metrics` 段）；二是把聚合节律放错层级（如每次诊断开一个 PR、让前端面板自行聚合原始文件）；三是越过数据面边界（如让 agent 自动替用户判定现场是否解决、把 token 账单直接塞进轨迹事件）。每条被否决方案的具体代价与取舍详见 [ADR-0011](../adr/0011-diagnosis-observability-data-plane.md) 的「被否决的替代方案」一节。

## 6 代码与文档入口

| 职责模块 | 对应文件与脚本 |
|---|---|
| 轨迹字段与事件词表 | `skills/diagnose/references/diagnosis-trace.md`、`diagnosis_state.yaml.example`、`trace-status.yaml` 的 `status` 段 |
| 诊断明细汇总与本机缓存 | `scripts/trace_entry_activity.py`、`scripts/metrics/activity.py`、`metrics/entry-activity.local/<session_id>.yaml` |
| 条目快照与生成物 | `metrics/entry-activity.d/deploy-<部署>.yaml`（快照）、`metrics/entry-activity.d/2026-W42.yaml`（历史基线）、`scripts/build_entry_activity.py`、`scripts/verify_entry_activity.py` |
| 现场回报结算 | `scripts/settle_trace_feedback.py`（兼容入口）、`scripts/metrics/trace.py` |
| 周期快照、体检与判据 | `scripts/metrics_snapshot.py`、`scripts/metrics_health.py`、`scripts/verify_metrics.py`、`scripts/build_timeline.py`、`metrics/gates.yaml` |
| 跨部署现场读数 | `scripts/metrics_field.py`、`scripts/metrics/field.py`、`scripts/build_field.py`、`metrics/field.d/`、`metrics/field.yaml` |
| 字段白名单契约 | `scripts/metrics/schema.py` 的 `FIELD_FIELDS` 与 `LIVE_FIELDS` |
| 排序算分、索引与读入成本 | `scripts/score_entries.py`、`scripts/build_index.py`、`scripts/index_read_cost.py` |
| 基线迁移、上游核验与沉淀 | `scripts/migrate_confidence_baseline.py`、`scripts/verify_upstream_outcomes.py`、`scripts/settle_s2_feedback.py`、`scripts/sediment_batch.py` |
| 会话账单与路径解析 | `scripts/session_cost.mjs`、`scripts/exec_log_path.py` 的 `main_checkout`、`scripts/shared_dir.py` |
| 面板、目录归属与演进入口 | `dsh-plugins/ascend-panel/README.md`、[git-workflow.md](../guide/git-workflow.md) 的目录归属表、`skills/evolve-check/SKILL.md`、`skills/self-evolve/SKILL.md`、`skills/knowledge-groom/SKILL.md` |

## 7 外部参考

与本篇设计直接相关的三篇文献如下：

- **Dream-RSI（arXiv 2609.14858）**：强调历史决策树离线重放与策略可重算，并指出把历史抽象成泛化洞见注入提示词反而劣于不注入；这是第 3.6 节坚持只做可机械验证指标的直接依据。
- **Library Drift（arXiv 2605.19576）**：说明疏于维护的知识库会退化到拖累效果，但过早淘汰条目同样有害；这是累计面板禁止仅凭「零选中」退休条目的依据。
- **Falsifiable Release Gates（arXiv 2607.13070）**：指出永远不会报错的门禁在可观测意义上等同于没有门禁；这是每个在册指标都必须写明「变差后下一步动作」且体检器严格区分退出码 `0` 与 `2` 的依据。
