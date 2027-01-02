# ascend-sleuth Metrics

要看中心仓每期的数据，查 [`metrics/timeline.yaml`](../../metrics/timeline.yaml)。它由 `metrics/timeline.d/<期号>.yaml` 汇总生成，每期一个源文件。要比较各部署现场的结果，查 [`metrics/field.yaml`](../../metrics/field.yaml)，来源是 `metrics/field.d/<部署>-<时间>.yaml`。

下面说明指标怎么算、何时更新，以及整理知识和调整检查条件时怎样使用。只有指标定义、统计范围或处理流程变化时才更新本文。

### 装完面板之后：指标为什么还是空的（记录不会自己长出来）

新克隆或刚拉完代码的机器上，「指标」tab 会显示缺件或几乎空白。这不是坏了：仓库里只带
**搬运行**（三个案例的历史计数迁移，在 `metrics/entry-activity.d/2026-W42.yaml`，该文件的头注释只作
历史留存）与各部署自己提交的**快照**，不带任何机器上的逐会话数据。记录要自己长出来，而它不会
在诊断时自动写——诊断只写轨迹。

链路是两跳显式的（第二跳整体覆盖本部署的快照 `metrics/entry-activity.d/deploy-<部署>.yaml`，没有游标）：

```bash
python3 scripts/trace_entry_activity.py             # 先 dry-run：读 traces/ 与会话日志，看快照会有多少行、落在哪几周
python3 scripts/trace_entry_activity.py --apply     # 从本地全部 trace 重算，整体覆盖 deploy-<部署>.yaml
python3 scripts/trace_entry_activity.py --local-only # 只重建本机明细（面板自动走这一档）
python3 scripts/build_entry_activity.py             # 重建生成物 metrics/entry-activity/<部署>.yaml（面板读它）
```

`--local-only` 与 `--apply` 的分界是写什么：前者只写 `metrics/entry-activity.local/`（gitignored），
后者还整体覆盖快照。面板重建成本明细时只能用前者；后者是知识整理例行维护的入口。

这三条是知识整理的第 3.6 步（见 `skills/knowledge-groom/SKILL.md`），日常不跑也不影响诊断。

快照每次都从本地全部 trace 重算：同一份 trace 跑两次逐字节一致；删掉任何本地临时状态再跑，计数
不变；现场回报改判或撤销时，旧周归零、新周生效，不写 `-1` 冲销行。`--apply` 遇到快照为空
（本地没有可记录的活动）拒绝写入并报错，已有快照保持原样。

三个前提，缺了那一格会写「本次没记」而不是数字：

- 轨迹顶层写了 `harness_session` —— 否则 token 与工具耗时关联不上会话账单；
  会话日志按几个候选目录逐个找：`DSH_HOME`、`~/.dsh`、桌面版放数据的目录，找到第一份为止。
  都找不到时不会覆盖已有的本机明细：`--local-only` 以非零退出（面板据此报失败），`--apply`
  仍照写快照（这些会话的工具分布缺席）、退出 0；若旧明细里本来有账单而这次读不到日志，`--apply`
  拒绝覆盖快照并退出 2（否则快照里的工具分布会整段消失）；
- 轨迹顶层有 `created_at` 与 `ended_at` —— 单次成本按 `created_at` → `ended_at` 切窗口；没写 `ended_at`
  就退到 `updated_at`，本机明细里标 `bound_to: updated_at`、面板上写明。同一段对话里做过两单时，
  只有这个窗口能把两单的读数分开（本会话累计会被两单各算一遍）。窗口边界是手写时间，读数是下限；
- 每个诊断步至少一个事件带 `ts` —— 否则「每步成本」切不出窗口（见 `diagnosis-trace.md`）。

## 知识库健康的三个阈值（`metrics/gates.yaml` 的 `health:` 段）

「低置信评分线」「低置信告警占比」「先验过期天数」原先写死在面板代码与文案里，改一处漏一处，而且体检器不知道面板在用它们。现在它们与容量线同住 `metrics/gates.yaml`：面板读它、标签文字用它的值；读不到时退回内置兜底，并在面板上标「阈值来自内置兜底」。

## 1 做完得到什么

得到一期可读的指标快照：`metrics/timeline.yaml` 里多出一条 live period，体检通过后随 PR 提交。

## 2 前置条件

### 角色分工

| 载体 | 内容 | 变更频率 |
|---|---|---|
| `metrics/timeline.d/<期号>.yaml` | 时序数据的源：一期一个文件（period / kind / metrics / sources / notes） | 每期（谁做知识整理收尾谁写一个） |
| `metrics/timeline.yaml` | 生成物：由源重建的聚合（`periods:` 列表，读侧的唯一入口） | 每次源变化后重建（不要手改） |
| `metrics/field.d/<部署>-<时间>.yaml` | 现场读数的源：一台部署一次一份全量累计快照（只带比率与分母，不带 session id） | 每次知识整理收尾（`scripts/metrics_field.py --apply`） |
| `metrics/field.yaml` | 现场读数的生成物：各部署最新快照按周累计 | 每次源变化后重建（`scripts/build_field.py`） |
| `scripts/build_timeline.py` | 聚合重建 / `--check` 校验生成物与源一致（CI 强制） | 随机制 |
| `scripts/metrics_field.py` | 现场读数的产出命令：本机 `traces/` → 一份部署报告（默认 dry-run，`--apply` 写源并更新本机状态） | 随机制 |
| `scripts/build_field.py` | 现场读数生成物重建 / `--check`（源形状、部署集合、生成物与源一致） | 随机制 |
| `docs/guide/metrics.md`（本文） | 机制文档：指标定义、口径、汇总流程、示例 | 机制变化时 |
| `metrics/gates.yaml` | 阈值与可解读性下限（数据）：新鲜度上限、读入成本线（类视图 `cell_read_soft_tok` / `cell_read_hard_tok`，兜底视图 `fallback_read_soft_tok` / `fallback_read_hard_tok`）、反馈下限、哪些指标分母为 0 即"不可解读" | 判据变化时 |
| `scripts/metrics_snapshot.py` | 一期快照的单一产出命令：组装诊断侧 + 结构侧 + 内容流程侧（逐块标 `sources`）；撞号自动加后缀 | 随机制 |
| `scripts/metrics_health.py` | 闭环检测器：读 timeline + gates，判新鲜度 / 越界 / 可解读性；`--check` 三态（0 判据全评过且无越界 / 1 有违反 / 2 有判据未被评估）；`--json` 是诊断面板的数据契约 | 随机制 |
| `scripts/trace_metrics.py` | 诊断侧指标（markdown 概览 + `--emit-yaml` 骨架 + `--emit-yaml-only` 供组装）；`--source-usage` 给源码取用切片（仓 / 版本 / 退出码 / 验证结果），只进人读与 `--json` | 随机制 |
| `scripts/verify_metrics.py` | 校验聚合结构（period 唯一 / kind 合法 / live 期号命名 / 比例字段合法 / live 字段白名单 / 每个指标都声明了强度档），CI 强制 | 随机制 |
| `scripts/session_cost.mjs` | 真实账单（提供方 usage）：解析 DSH 会话日志（多帧 zstd + JSONL），按 (turn, step) 去重后给出未缓存输入 / 缓存读取 / 缓存写入 / 输出与逐轮汇总；`--session <id>` / `--file` / `--all`；`--tools` 给工具流量表（按工具名的调用次数与返回累计字符数、平均每条、单条上限、参数完全相同的重复调用、同一目标的重复访问）；`--decompress <file>` 只把日志解成 JSONL，供 Python 侧（`trace_entry_activity.py`）读多帧 zstd；exec-log 的 `--cost-source measured` 就该填它读出来的值 | 需要 measured 口径时 |
| `scripts/audit_skill_cost.py` | skill 上下文成本审计。分常驻面（CLAUDE.md/AGENTS.md/被注入的 description）、按需面（正文 + 本地 references）和重复面（同一行出现在 ≥2 skill）三类。另给强制词密度与输出段数。skill-review 的 A 静态审计调它 | skill 改动前后 |

工具流量表的读法：`node scripts/session_cost.mjs --tools --file <会话日志>` 按工具名列出调用次数与返回累计字符数，`≈tok` 是字符数按 B/3.4 折算。重复那一行给两类：参数完全相同的调用多出几次、同一目标被重复访问几次。花费是调用次数乘每次返回量，只看单条上限会漏掉重复访问。

**两把尺不要混**：`session_cost.mjs` 与 `trace_entry_activity.py` 读的是提供方 usage（计费）。`audit_skill_cost.py` 按字节 B/3.4 折算，`index_read_cost.py` 按 CJK 一字一 token、其余 3.6 字符一 token 折算，两个都是估算。同一个量用两套算法得到的数不可比，引用时写明是哪一套。

### 指标定义

指标来自多处，不是"单一脚本"：本行原写作"所有指标由 `trace_metrics.py` 计算（单一数据源）"，
而实际 timeline 里还有结构侧与评测侧指标。这个错误表述让知识整理只跑 trace_metrics、其余靠人手工搬运，
实测导致结构指标 10 天没进快照（快照 `case_total 52` vs 现实 158，某格已 `85/30` 而快照里还是 `36/30`）。

| 来源 | 谁产出 | 指标 |
|---|---|---|
| 诊断侧 | `trace_metrics.py`（读 `traces/*.yaml`） | 命中率、误诊率、路由准确率、归因比、按类命中、置信度分布、trace 完整性、Tier 3、反馈捕获、reference 引用/消费点、流程加载与跟随；`origin: retrospective` 的事后整理 trace 不进这些诊断过程指标，被排除的条数单独报为 `retrospective_excluded`（现场报告里同一个数叫 `retrospective_sessions`：事后整理会话不进任何比率分母，但要显式计数，免得靠打标记静默退出统计；条目侧反馈结算照旧计入） |
| 结构侧 | `index_counts.py`（条数，现算）+ `index_read_cost.py`（读入成本，现算）+ `verify_references.py` | `case_total`、`reference_total`、`capacity_by_ns`（每格 `count` + `tok`；成本才是被治理的量）。一次诊断的读入账另有三个分项由 `index_read_cost.py` 现算（兜底视图 / 先验层 / 阶段二候选全文），体检的 `capacity_fallbacks` 取自它 |
| 内容流程侧 | `log_skill_exec.py` → `tail_exec_log.py --summary` | `content_flow_runs`、`evolve_check_runs`、`evolve_check_no_signal` |
| 现场读数 | `metrics_field.py`（读本机 `traces/`，按 session 汇成一台部署的全量累计快照）→ `build_field.py` 聚合 | 跨部署的命中率、误诊率、路由准确率（按部署分组、按周累计） |
| 评测侧 | 交互回放 / golden / issue 回放等按需 | `ixn_*`、`golden_suite`、issue 回放内容验证（口径见下） |
| 条目使用记录 | `trace_entry_activity.py`（从本地全部 trace 重算：被选中 / 被加载 / 被排除、先验三态与消费点、现场回报的最终结论，整体覆盖 `metrics/entry-activity.d/deploy-<部署>.yaml`，另写本机明细 `metrics/entry-activity.local/`；`settle_trace_feedback.py --apply` 是同一份快照的兼容入口）；读端是生成物，由 `build_entry_activity.py` 重建 | 条目每周计数（被选中、被加载、解决、误诊、自证解决）、先验三态与消费点 |
| 工具分布 | 会话日志 → `trace_entry_activity.py` 的 `kind: tool` 行 → `build_entry_activity.py` 生成物的 `tools` 段 | 按工具的次数、耗时 p50/p90、失败与超时数 |

`metrics_snapshot.py` 把诊断侧、结构侧、内容流程侧拼成一期骨架（评测侧按需；拿不到的块不写，不用 0 冒充）。
条目使用记录不在这里：它是另一份文件族，产出 `metrics/entry-activity/<部署>.yaml`，不进期文件。
比例类指标要连同分母解读，样本量小（分母不足 10）时波动很大。

traces 是各检出各一份的运行时件：在 worktree 里跑知识整理收尾读不到主检出的 trace
（实测会静默产出空诊断指标）。诊断侧使用指标已收敛到 `metrics/field.yaml` 一条读源；
`metrics_snapshot.py` 的 live 期只保留结构侧与内容流程侧，不再写诊断侧指标。

| 指标 | 含义 | 数据来源 |
|---|---|---|
| 命中单占比 | 已结单且非重复的会话里，命中真实知识库 case 的比例（`in_progress` 单只计入 `sessions_total` / `sessions_in_progress`，不进比率分母；重复单计入 `sessions_duplicate` 并排除出分母） | trace `hit` 事件（`case` 必须在知识库索引里）+ `status` / `ending.duplicate_of` |
| 命中后解决率 | 有回报的命中单里 `feedback.outcome=resolved` 的比例；`status=resolved` 只表示诊断收尾，不参与 | 按 `(session, case)` 取最后一条有效 `feedback` 事件 |
| 误诊率 | 有回报的命中单里 `not_resolved` / `partial` 的比例；没有回报的命中单不冒充成功，单列 `unreported_hits` | 按 `(session, case)` 取最后一条有效 `feedback` 事件 |
| 路由准确率 | 最终定位到的根因，是否落在当时加载的 namespace 集合内 | triage `routed` / triage_semantic `namespace` vs hit case 实际 namespace |
| 执行-误诊归因比 | 误诊中 case 错与执行错的比例 | trace `attribution` 事件 verdict（diagnose 反馈 not_resolved 后自动归因） |
| 跨面读取 | 读过设备面条目的 session 数；或根因在设备面却没读到条目的 session 数。 | trace `reference_lookup` 的 `purpose: cross_domain`（前者）与顶层 `root_cause_domain: hardware`（后者，且本单没有读到条目的 cross_domain 事件；`skipped` 不算读过）。前者看链接有没有被用上。后者看链接没写或写了没被读（本列不分这两种）。两个都是按 session 的确定性计数 |
| 按类命中 | interrupt / precision / performance 各自的命中率 | trace triage/triage_semantic 的 category vs hit |
| triage miss 归类 | 未命中分三类，各多少。「token 在场而词法层没接住」（真缺陷，进 router 错例池）；「本来无 token」（级联换挡）；「routed 未记录」（取数字段缺口）。 | 每个 session 的 user 文本是否含 token 类信号（错误码/环境变量名/算子名/文件名/版本），以及 triage / triage_semantic 事件形态 |
| 置信度分布 | 低置信（score<0.5）case 占比 | `knowledge/_index.yaml` score 统计（该 score 由 `scripts/score_entries.py` 从条目使用记录加冷启动先验算出，不落在案例里） |
| 自起草采纳率 | groom 验证通过的草案 / agent 起草总数 | 暂无数据源（agent 自起草未落地，落地后补） |
| trace 完整性 | 有 trace 记录的 step / 实际执行 step | proxy：含 triage + 过滤步 |
| Tier 3 收尾挽救率 | 走 Tier 3 兜底检索且最终诊断收尾 resolved 的比例（名字不再写成「解决」） | trace `tier3` action + `status=resolved` |
| 反馈捕获率 | 有回报的命中单 / 已结单且非重复的命中单；没回报的命中单单列 `unreported_hits` 与 `pending_hit_sessions` / `oldest_pending_days` | 每个 session 最后一条有效 `feedback` 事件 |
| reference 引用 | 引用次数 / 引用后诊断收尾率 / 平台分布。消费点分布（`reference_purposes`：collect / signature / background / fix / procedure，进 live 快照）。`cross_domain` 也记 `reference_lookup`，但它读的是知识层硬件条目，不计入本行指标。跨面单数见「跨面读取」一行。另有触发三态分布（hit / miss / skipped） | trace `reference_lookup` 事件：引用后 outcome 从 session 最终 status 派生。消费点看 `purpose`；`collect` 是数据缺口的采集面，此前无该值可记，等于零观测。触发三态（EV-2026-093）看 `outcome`：`hit` 用到；`miss` 查了没命中（指向知识库覆盖缺口）；`skipped` 没查且写了理由（指向流程执行）。三态缺一，"没查"与"查了没命中"同形，消费率无法归因。`skipped` 不计入「引用次数」；那个口径是"查过" |
| 流程加载与跟随 | 流程加载率（`purpose: procedure` 的会话占比）。每条流程的加载次数与跟随深度（`procedure_follow` 的 `steps_executed` 长度 / `branch_taken` 分布）/ 跟随后诊断收尾率 | trace `reference_lookup`（purpose=procedure）+ `procedure_follow` 事件。这是流程层唯一的可观测面。没有它就无法判断某条流程该留、该改、该摘（EV-2026-038）。注意：加载率是活动度量，不是价值度量（加了触发点必然接近 100%）；必须与"跟随后诊断收尾率"配对读。`purpose: procedure` 也会计入上表的"reference 引用次数"；该口径自此混装五个消费点（collect / signature / background / fix / procedure）。看消费点构成请用 `purpose` 分布，不要只看总数。强度标注（原则十）：加载率是确定性的（来自 `reference_lookup` 事件）；跟随深度（`steps_executed` / `branch_taken` / `conflict`）是 agent 自报，属弱观测，只可作趋势与异常信号，不可当验收证据；跟随后诊断收尾率来自工程师反馈闭环（S1），是本行唯一较强的效果信号 |
| 零执行评估所需的记录 | 停止原因记了几单 / 未记录几单；同批并发标记与候选全集各记了几条事件；字段违规几处（给总数，另列前 5 条） | trace 顶层 `stop_reason`（词表 = `scripts/trace_metrics.py` 的 `KNOWN_STOP_REASONS`）与 agent 事件的 `parallel_group`、`considered_candidates`。这是用历史记录离线比较探索策略的前提：不知道当时在哪停、哪些动作是同一批并行、筛候选时看过哪些，换一个策略在历史上走一遍就只能按人回忆重讲。未记录数与记了 `unknown` 分开算：前者是记录缺口，后者是当时确实拿不到；旧 trace 没有这些字段属未记录，不回填 |
| 知识基线切片（`--kb-baseline`，默认关闭） | 看 `kb_behind` 落后 / 最新 / unknown 三组各自的解决率与组间差（百分点）。另看 `kb_merge: ff-only` 在有该字段的单里的触发率。 | trace 顶层 `kb_behind`（整数或 `unknown`）与 `kb_merge`（`ff-only` / `none`）。解决率判据沿用脚本内 `status == resolved`，分母是组内 session 数；字段缺失（旧 trace）计入 unknown 组，不回填。切片只进人读输出与 `--json`，**不进 live 快照**：`verify_metrics.py` 的 `LIVE_FIELDS` 是白名单，新字段塞进去会被下一期校验拦下；要进 timeline 需另开一张卡同时改白名单与快照 schema |
| 源码取用切片（`--source-usage`，默认关闭） | `source_analysis` 的仓写法与版本写法种数（按原值计，别名不合并）。`fetch_exit` 分布、`verify` 三态、按仓失败（`fetch_exit` 非零 / `verify` 未命中，T12 的判据）、分字段的未记录数。 | agent 事件 `source_analysis` 的 `repo` / `ref` / `fetch_exit` / `verify`。字段缺失按"未记录"分字段计，不回填；越界值报违规，不中断整张表。切片只进人读输出与 `--json`，**不进 live 快照**：理由同上一行的白名单限制 |
| issue 回放内容验证（定义，数据积累后进 timeline） | case 被 issue 回放校准（S2，下同）验证的分布。consistent（内容与外部 resolution 一致）/ self_consistent（自证）/ inconsistent（复审） | `.s2-replay/*.result.yaml` → `settle_s2_feedback.py` 结算 → case `validation_record`。统计规则：consistent ≠ 现场 resolve。S1 现场解决率看条目使用记录里的现场计数（上表命中单占比/命中后解决率/误诊率）；issue 回放内容验证是独立通道，进 timeline 时标注 `source: issue-replay`，不与 S1 混算。按检查准入三条件，待 S2 结算有真实数据（≥2 期）后再扩展 verify_metrics 白名单 |

### 计数与分数分居三处

条目使用记录是原始观测，分数是它的派生值，人工覆盖是例外。三者各写一处：

| 量 | 写在哪 | 谁写 |
|---|---|---|
| 计数（被选中、被加载、解决、误诊、自证解决、先验三态、消费点、被排除） | `metrics/entry-activity.d/deploy-<部署>.yaml` 的快照行（每次整体覆盖；历史累计值在 `2026-W42.yaml` 的搬运行） | `trace_entry_activity.py`（`settle_trace_feedback.py --apply` 写同一份） |
| 排序分数 | 索引生成物 `knowledge/_index.yaml` 与 `knowledge/_index/*.list` | `score_entries.py` 从计数加冷启动先验算出，`build_index.py` 写进生成物；有合入后重建 job 的部署由主干 job 在合入后提交 |
| 人工覆盖的分数 | 案例的可选字段 `score_override`（`score`、`reason`、`by`） | 人，两人复核 |

`score_override` 的合法性由 `python3 scripts/score_entries.py --check-overrides` 判：不带 `reason` 的覆盖报错（CI 的 `case-structure` job）。

排序分还有一道小样本保护。一条案例的有效反馈（`resolved` + `misdiagnosed` + `self_resolved`，
按**未衰减的原始计数**算）不足 3 条时，排序分停在冷启动先验：一次失败不把被反复命中的案例
压到排序末尾，一次成功也不把只被选中过一次的案例抬到前列。同一批数据算出的原始后验分照常给
人工看（`score_entries.py --json` 的 `raw_posterior`），是否达到门槛看 `feedback_sufficient`，
反馈条数看 `feedback_count`。人工覆盖 `score_override` 优先于这条门槛。

已知限制与边界：算分不感知 `kb_rev`（旧知识版本下的误诊靠 12 周衰减自然退去，等出现「修完仍被旧误诊压分」的真实案例再做版本感知加权）；条目退化保持人工决定（系统只出坏结局与低置信候选清单，不做自动降级）；先验词条不做数值置信度或排序分数，退化由坏结局清单、使用计数与 90 天过期检查驱动。

案例文件里因此不再有 `confidence` 块：计数搬进记录（历史累计值由 `scripts/migrate_confidence_baseline.py` 搬成 `kind: baseline` 行），分数搬进索引。
一个量在两处表达时，对不上没有判据说该信哪一处（口径与取舍见 [diagnosis-observability.md](../mechanism/diagnosis-observability.md) 3.4）。

### 现场读数（跨部署）

中心仓（接收各部署上报的仓库）要回答"命中率、误诊率、路由准确率在真实使用里是什么样"，这三个数只有跑过诊断的机器算得出来。做法是让每台部署产一份聚合报告，随知识整理的 PR 提交；明细仍留本机。

```bash
python3 scripts/metrics_field.py            # dry-run：读本机 traces/，打印这一份会写什么
python3 scripts/metrics_field.py --apply    # 写 metrics/field.d/<部署>-<时间>.yaml，并更新 .local/field-state.json
python3 scripts/build_field.py              # 重建 metrics/field.yaml（主干 job 也会重建）
```

口径：

- 每份报告是**全量累计**，不是增量。现场回报常在诊断收尾之后才到，增量会让这些结论永远进不了聚合。
- 报告只带白名单字段（`sessions_total`、`sessions_in_progress`、`sessions_duplicate`、`retrospective_sessions`、`tier2_hit`、`unreported_hits`、`pending_hit_sessions`、`oldest_pending_days`、`routed_accuracy`、`misdiagnosis_rate`、`hit_rate`、`resolution_rate`、`by_category_hit`、`feedback_capture`、`trace_completeness`、`triage_miss_classes`、`stop_reasons`），另带 `skipped_traces`（解析失败、没进累计的 trace 数）；带 id 的 `reference_detail` 与 `triage_miss_sessions` 留在本机。
- 事后整理会话（`origin: retrospective`）不进任何比率分母，但报告里带 `retrospective_sessions` 计数：打上这个标记就能退出诊断统计，不显式计数的话，报告里少了会话却看不出少了什么。诊断侧读数里的同一个数叫 `retrospective_excluded`（live 快照契约里的字段名）。
- 本机状态按 session 保存结论；`traces/` 被清理不丢历史，晚到的回报改同一 session。
- 聚合时每台部署只取最新一份，再按周把各部署的计数相加。趋势点是累计口径，不是当周增量。
- 报告另有可选的 `entries` / `references`：只收有坏结局的条目（case `misdiagnosed > 0`、reference `fix_basis > 0`），带分母与归因拆分；归因从 trace 现算（对象取 `feedback` 的 case），晚到的结论下一次上报生效；中心按 id 跨部署求和，只出合计，不出按部署明细。复审列表按 `metrics/gates.yaml` 的 `review_window_days` 取近期，`case_error` 才算待复审 case，`execution_error` 是执行错线索，reference 的 `fix_basis` 只给次数不算率。
- 部署集合来自报告本身：体检提示已有报告的部署超期、本部署尚未上报与覆盖计数，不做全局名册；超期只作提醒不挡他人 PR。首次写入时部署标识落到用户配置 `~/.config/ascend-sleuth/deployment-id`（Windows 用 `%APPDATA%`），一台机器一份，重 clone 不丢；旧 `.local/deployment-id` 只读并自动迁移。
- 条目快照（`metrics/entry-activity.d/deploy-<部署>.yaml` 的 `kind: case/ref/tool` 行，不含 session id 与客户原文）随本次知识整理 PR 提交，供中心算分；逐会话明细仍只留本机。
- 现场读数卡只显示团队合计、条目复审与覆盖计数（N 台报过 / M 台近期上报 / K 台超期），不列每台部署的 id 或指标；累计读数卡仍显示本部署标识（自己的，不是别人的）。逐部署明细用 `python3 scripts/metrics_health.py` 的 CLI 看。
- 覆盖计数里的近期与超期按**当天日期**判：某台部署上次上报距今不超过 `stale_days` 天算近期，多于算超期；没有上报时间的部署既不算近期也不算超期。`stale_days` 取 `metrics/gates.yaml` 的 `field.report_stale_days`（默认 14 天），体检判超期用同一个阈值；两处算"距今天数"的方式不同（面板按经过的时长四舍五入，体检按日历日差算），边界上最多差一天。
- 诊断侧使用指标（命中、误诊、路由、反馈、归因）只读 `metrics/field.yaml`；`metrics/timeline.yaml` 的 live 期只保留结构侧与内容流程侧。设计与取舍见 [ADR-0013](../adr/0013-field-metrics-reporting.md)。

### 快照 schema（`metrics/timeline.yaml`）

每个 period 条目结构固定，字段清单与形状不在本文抄示例，现查：

```bash
python3 scripts/metrics_snapshot.py --kind live   # 实产一份新快照骨架（字段、结构以它为准，生成 metrics/timeline.d/ 源文件）
python3 scripts/build_timeline.py --check          # 源与生成物 metrics/timeline.yaml 一致性（CI 同款）
grep -n "白名单" scripts/verify_metrics.py   # live 指标字段白名单与结构校验规则的实现处
```


规则：
- 源与生成物：`metrics/timeline.d/<期号>.yaml` 是源（一期一个文件，各人各写一个不互相覆盖）；
  `metrics/timeline.yaml` 是由 `scripts/build_timeline.py` 重建的聚合，读侧只读它，CI 校验两者一致。
  冲突因此是机械动作（重跑一次重建），不是判断题（留哪一份读数）。
- live 期号规则：`YYYY-Www-live-MMDD`（如 `2026-W37-live-0913`；同一天的第二期加后缀 `-2`），
  `verify_metrics.py --check` 强制。为什么带日期：期号是趋势锚点，而知识整理人人可跑（并发修改靠
  PR merge 合流，见 CLAUDE.md「多 agent 协作」）。手写期号有两种坏结局——同名（CI 靠 period
  唯一性拦住，但拦在 merge 时）与异名同期（各自进 main，趋势线上同一周两个数字，读的人分不清
  哪个是真的）。带快照日期后两人产出的期号天生不重；同一天的第二期由生成器自动加 `-2`。
  `2026-09-12` 之前的期豁免、不追溯改名（改名是改写历史锚点，而源数据是 append-only）——
  豁免是标注，不是放宽。
- `kind` 只有 `live` 参与跨期趋势对比；`replay`（回放评估）与 `example`（示例）供参考，不参与趋势
  - 结构性指标（`case_total` / `reference_total` / `capacity_by_ns`）允许出现在 live：它们是最该看趋势的治理指标，早期只能放在 replay 里 → 按本规则等于没有趋势通道（实测某格已 `85/30`，快照里还停在 `36/30`）
- `verify_metrics.py --check`（CI）校验：period 唯一、kind 合法、recorded_at 必填、metrics 非空、比例字段 ok/total 合法、live 字段在白名单内、`sources` 若填必须是 mapping。期文件里出现的每个指标都在 `metrics/gates.yaml` 的 `metric_strength` 里声明了强度档（漏声明即红）
- 无数据的指标不写（reference 刚建立时 hits=0 是现状，不是 bug）

### 为什么源与生成物分开，数据不进 docs

为什么源与生成物分开（2026-09-13，起因是提问"两个 PR 都生成了这个文件、同名怎么办"）：
`timeline.yaml` 原先既是源、又是所有人 append 的目标，而它是一个列表文件——任意两人各加一期
都会撞在同一段文本上，冲突要人判断"留哪一份"，而判断错了就静默丢掉一期读数（实测这个冲突连
不同周也会发生，因为大家写的是同一个文件的尾部）。改成"一期一文件 + 生成物"后，冲突的性质变了：
各人各写一个小文件（互不相干），聚合由脚本重建——冲突从"判断题"变成"重跑一次命令"（机械动作）。
这与仓库既有模式一致：`knowledge/` 174 个 case 文件 + 生成的 `_index.yaml`、`proposals/ideas/` 58 张卡。
读侧没变：7 个读点继续读 `metrics/timeline.yaml`。

为什么数据不进 docs：docs 是给人看的稳定文档，指标数据是随使用增长的结构化记录——两者变更节奏不同，混在一起会让文档随数据漂移（曾发生 W28/W35 字段格式不同、跨期不可比的教训）。数据进 `metrics/timeline.yaml` 后，结构由 CI 校验兜底（原则二：不变量写进结构）。

## 3 步骤

### 知识整理收尾的组期步骤（谁做：跑知识整理的人）

本期读数在需要留档的一次知识整理收尾时生成并 append（每期一条，团队共享）；知识整理节律由维护者决定，不要求每周跑——不是某个角色的专属动作：
知识整理可由任何人跑（groom 本身人人可跑），而写入的并发不靠覆盖、也不靠判断：
一期一个源文件（`metrics/timeline.d/<期号>.yaml`），聚合是生成物、由重建命令产出，
两个人最多在各自那个小文件上冲突——合流时是"重跑一次 build_timeline.py"的机械动作
（CLAUDE.md「多 agent 协作」：各 worktree 是各自分支副本，合流时显式合并），
期号唯一性、命名规则与生成物一致性由 `verify_metrics.py --check`、`build_timeline.py --check` 兜底。

现场数据分两条路出去，都不要求工程师在诊断时做额外动作：条目快照（`kind: case/ref/tool`，按 `(deployment, week, kind, id)` 聚合，不含 session id 与客户原文）随知识整理 PR 提交，供中心算分；逐会话明细留在本机 `metrics/entry-activity.local/`。跨部署的比率由知识整理收尾那一步产出（`scripts/metrics_field.py --apply`），随同一次 PR 提交。

```
0. 记录层（条目使用记录这一层）先落定（同一个知识整理里的结算、汇总、算分与索引重建，组期之前跑完）：
   python3 scripts/settle_trace_feedback.py          # dry-run：逐条看每个 (session, case) 的最终结论落在哪个周、哪个桶
   python3 scripts/trace_entry_activity.py --apply   # 从本地全部 trace 重算，整体覆盖 deploy-<部署>.yaml，写本机明细
                                                     # （settle_trace_feedback.py --apply 写的是同一份快照，顺序与次数都无所谓）
   python3 scripts/build_entry_activity.py           # 源 → 生成物 metrics/entry-activity/<部署>.yaml
   python3 scripts/verify_entry_activity.py          # 门：行形状 / 快照 (deployment,week,kind,id) 唯一 / id 查得到 / 部署名一致
   python3 scripts/build_entry_activity.py --check   # 门：生成物与源一致（与上一条同在 CI 的 metrics-validation）
   python3 scripts/score_entries.py                  # 算分：记录计数 + 冷启动先验，不落盘
   python3 scripts/rebuild_generated.py --check      # 重建索引/时序/记录生成物并校验；有合入后重建 job 时由主干 job 提交；本地只作预览，跑完 `git checkout -- <生成物>` 还原
1. 组一期骨架（结构侧与内容流程侧一起，不用再从多个脚本手工搬运；诊断侧只读 metrics/field.yaml）：
   python3 scripts/metrics_snapshot.py --kind live
   → 期号默认按 kind 生成正确形状（live 为 2026-W37-live-0912），不要手写
   → stdout：人读摘要（含"如实缺席"清单 + 已越界格子）+ YAML 骨架（逐块 sources）
2. 体检（判据在 metrics/gates.yaml：新鲜度 / 越界 / 可解读性）：
   python3 scripts/metrics_health.py
   → 逐面列出 ✓/!/✗ 与行动，末尾报"判据覆盖面"
   → `--check` 退出码三态：0 判据全评过且无越界 · 1 有违反 · 2 有判据未被评估（结论不可用）
3. 人复核：核对分母、把"不可解读"的指标写进 notes（禁止把 0/N 读成"零问题"）、
   越界格子按行动列处置（容量拆分走知识整理的容量治理步骤）；`recorded_at` 是复核日期，脚本预填的当天不等于已复核
4. 把这一期写进源文件 `metrics/timeline.d/<期号>.yaml`，再重建聚合：
   python3 scripts/build_timeline.py
   → 不要直接编辑 `metrics/timeline.yaml`（生成物，重建会覆盖；`--check` 会红）
   → 同一天已有同期时生成器会自动加后缀（`…-0913-2`），照它给的期号写
5. python3 scripts/verify_metrics.py --check 通过后随 PR 提交
5.5. python3 scripts/metrics_field.py --apply   # 现场读数（跨部署）：写 metrics/field.d/<部署>-<时间>.yaml，随同一个 PR 提交
```

### 季度回顾（固定动作）

诊断侧趋势读 `metrics/field.yaml`（`weeks` 是按周累计的各部署读数）与 `metrics/field.d/` 历史报告。核对命中单占比 / 命中后解决率 / 误诊率 / 路由准确率 / 反馈债。据此校准 [roadmap](../plan/roadmap.md) 的闸门数值，确认学习闭环在数据上成立。结构侧趋势读 `metrics/timeline.yaml` 的 live/结构快照。趋势直接从 YAML 读取，不需人眼 diff。

回顾前先跑一次体检：`python3 scripts/metrics_health.py` —— 它把"哪些指标超期没更新、
哪些闸门越界没人处理、哪些指标本期不可解读"直接列出来，避免回顾时对着过期快照讨论趋势。

## 4 怎么确认做对了

### 闸门与可解读性（`metrics/gates.yaml` + `metrics_health.py`）

阈值落成数据（`metrics/gates.yaml`），由 `metrics_health.py` 在知识整理收尾的组期那一步判三件事：

| 面 | 判据（gates.yaml） | 说明 |
|---|---|---|
| 新鲜度 | `live_snapshot_max_age_days` / `structural_max_age_days` / `entry_activity_stale_days` | 超期只作提醒、不参与 `--check` 失败退出码（知识整理节律由人按需决定）。`entry_activity_stale_days`（dimension `entry_activity_age_days`）判的是条目使用记录的新鲜度：记录越旧，排序越像在按很久以前的表现排，体检输出里的「记录层」一行报出它 |
| 越界 | dimension 清单与阈值现查：`grep -B1 -A4 "dimension:" metrics/gates.yaml`（数值与比较符以该文件为准，本文不抄） | 每条带 `meaning` 与 `action`，报告直接给下一步。容量线按实读 token 判（现算 `scripts/index_read_cost.py`），不按条数——条数只是代理量，实测每条 177 token 而旧政策按 70 估。两条读取路径各判一条线：类视图（category 已定）与 ns 兜底视图（category 未定才读）；先验层与阶段二候选全文只量不判（见下） |
| 可解读性 | 现场读数面的反馈覆盖检查 | 有命中但没有任何回报，或有命中单未回报时标不可解读/缺口，禁止把 `0/N` 读成"零问题"；诊断侧指标已不在 live 快照里，不再用 `readability` 规则检查 live 期 |

### 一次诊断的读入账：四个分项，线只加在有证据的地方

`scripts/index_read_cost.py` 报的是"查一次问题要读进来多少字"，分四项：

| 分项 | 何时读 | 判线 |
|---|---|---|
| 类视图 `knowledge/_index/<ns>__<category>.list` | category 判出来时（命中路径） | 现查 `metrics/gates.yaml` 的 `cell_read_soft_tok` / `cell_read_hard_tok` |
| 兜底视图 `knowledge/_index/<ns>.list` | category 没判出来时 | 同一条线（`fallback_read_soft_tok` / `fallback_read_hard_tok`；单列 dimension 让"哪条路径越线"看得出来，数值现查 `metrics/gates.yaml`） |
| 先验层（背景索引整读 / 流程选择器 / 分片 / 错误族表） | 步骤 2 收尾与步骤 5 | 不判：检索式读取（一次 grep + ≤5 行），成本不随库大小线性涨 |
| 阶段二候选全文（≤5 条） | 候选验证 | 不判：上限是"读几条候选"，压低字数等于压低证据量 |

先验层的退化量不是 token 而是检索残量（平台 + 类别两刀切完剩多少行，`index_read_cost.py` 现算）——它随词条数线性涨，比 token 更早说明"还找不找得到"。兜底视图此前被明确写在线外：vllm-ascend 兜底视图 24270 tok（全系统最贵的一次读）不在任何判据里、`--json` 退 0。现在它接上同一条线（`fallback_read_soft_tok` / `fallback_read_hard_tok`）。先验层与阶段二先量不判：按准入判据（机械可判 + 确定性后果 + 已复发 ≥2 次），缺的是第三项。

为什么必须单独有这一层：`verify_metrics.py` 只验结构（period 唯一/字段合法），
它不判"该更新的没更新""越界了""这个 0 是没数据还是真没问题"——实测按旧流程走一遍
（trace_metrics → 复核 → append → verify）不会被告知上述任何一条，指标坏了只能等人想起来。
检测器不进 CI：安静的一周没有新快照是正常状态，强制检查会假红；它服务于知识整理收尾与季度回顾。

### `--check` 的三态：把「体检器坏了」与「本期没事」分开

`--check` 的退出码不止"有没有 ✗"（2026-09-11 起），语义与 `ev_measure.py` 三态同形：

| 退出码 | 含义 | 处置 |
|---|---|---|
| `0` | 判据全部被评估过且无越界 | 本期确实没有阻塞项 |
| `1` | 有判据被违反 | 按报告的 `action` 列处置 |
| `2` | 有判据没被评估（结构性） | 结论不可用——"没有越界"不成立，先修检测器/数据源 |

## 5 出错了怎么办

### 检测器假绿：判据没被评估时仍退 0

为什么需要 2 这一态（两个实测假绿的教训）：修前只看"有没有 ✗"，于是
①`metrics_health.py` 里一处 `collect_structural` 漏解包（返回元组未拆）让容量格子恒为空 →
两条容量闸门从未触发过一次，`--check` 照样 exit 0；
②`load_yaml` 把解析异常 `except: return {}` 吞掉 → `gates.yaml` 语法坏掉时判据变成 0 条，
体检器报 `clean（判据全部评过）`——检测器的配置读坏了它自己不会喊。
现在两种情况都报 2，并逐条点名（`--json` 的 `broken` 字段），
报告里也给"判据覆盖面"（`闸门 N/M 条已评估 · 可解读性规则 K/L 条已评估`）——
"没报越界"与"没被检查"从此在数据上可区分。Ascend Sleuth 的指标子页首屏据同一份输出显示
「体检器失效」，而不是"闭环未见阻塞项"。

### 不可解读：不能把 0/N 读成零问题

可解读性纪律：`metrics_health.py` 判为"不可解读"的指标（例：反馈捕获为 0 时的误诊率），
不得在 notes/报告里写成"零误诊/无异常"——那是把"没人回报"读成"没有问题"。写成
"本期该指标不可解读（原因）"。

## 6 怎么退回去

- 手工改坏了共享的 `metrics/timeline.yaml`：不要手改这份生成物，重跑 `python3 scripts/build_timeline.py` 从源重建。
- 源文件写错：`metrics/timeline.d/<期号>.yaml` 是 append-only 的源，不改历史期号（`2026-09-12` 之前的期豁免、不追溯改名）。
- 条目快照被手改或被合并拼出重复行：重建命令只把错值搬进生成物，修不了源。处置是重跑 `python3 scripts/trace_entry_activity.py --apply` 整体覆盖——快照没有游标，重跑就是修复。
- 已合入指标口径的回滚不在本文范围。
