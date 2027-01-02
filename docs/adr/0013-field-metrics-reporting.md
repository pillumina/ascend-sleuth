# 现场读数：跨部署的现场数据由部署自己上报

## 状态

已采纳（随本 PR 合入生效）。补充 `0011-diagnosis-observability-data-plane.md` 的数据面：那篇定的是"诊断记录 → 条目使用记录 → 生成物"这套本机链路，本篇补上"本机数据怎么跨部署到中心"。取代 `docs/guide/git-workflow.md` 中"读数不做跨部署合并"在**诊断侧比率**上的绝对表述；条目计数仍不跨部署合并。

## 背景

诊断只写本机 `traces/`（gitignored）。条目使用记录按设计只在同一克隆内累积，跨克隆与跨机不聚合；唯一的跨机通道被写成"聚合值进 `metrics/timeline.d/`"，而路径归属又把 `timeline.d/` 定为每部署一份、不参与合并——"同期名的指标文件也按本仓处理，两份部署的读数混进一条趋势线本身不成立"（`docs/guide/git-workflow.md:136`）。两句话同时成立时，现场数据没有一条路能到中心。

现场留下的三条证据（中心仓指接收各部署上报的仓库）：

- 条目使用记录的源文件自己写着"本机运行行不进 PR"（`metrics/entry-activity.d/2026-W42.yaml:13`），提交 `6cb330f5` 照这条把 77 条本机行从 PR 里移出。历史上一共出现过 363 行，`deployment` 全是同一个值，HEAD 只剩 3 条搬运行。
- 指南写着"工程师不必为此做额外动作……无需工程师提交"（`docs/guide/metrics.md:205`），与维护流程要求跑 `--apply` 并提交相反。
- 缺失不可见：CI 只验已提交文件的结构；`metrics/gates.yaml` 的 `entry_activity_stale_days` 在中心仓算不出锚点（只有搬运行），体检给的是"新鲜度判不了"，不是"从来没有数据"。

结果是中心侧的命中率、误诊率、路由准确率都没有分母，季度校准与闸门复核只能对着 replay 快照做。这不是某一处实现写错，是"中心收不收现场计数"这条政策没有落成机制。

## 决定

新增**现场读数**通道：由每台部署自己产一份聚合报告，随知识整理的 PR 提交。

- **部署标识**：首次写入时生成在用户配置 `~/.config/ascend-sleuth/deployment-id`（Windows 用 `%APPDATA%`），一台机器一份，不进仓；环境变量 `ASCEND_SLEUTH_DEPLOYMENT` 与 `sleuth.config.yaml` 的 `deployment.name` 可以显式覆盖，旧 `.local/deployment-id` 只读并自动迁移。不再按目录名取名——所有 clone 的目录名都相同，分不开。
- **上报单位**：每次知识整理跑一次 `python3 scripts/metrics_field.py --apply`，产出一份 `metrics/field.d/<部署>-<YYYYMMDD-HHMM>.yaml`。一份报告是**截至此刻的全量累计**，不是增量。
- **上报内容**：只有白名单字段（`sessions_total`、`tier2_hit`、`routed_accuracy`、`misdiagnosis_rate`、`by_category_hit`、`feedback_capture`、`trace_completeness`、`triage_miss_classes`、`stop_reasons`），另带 `skipped_traces`（解析失败、没进累计的 trace 数）让分母缺口可复核。带 id 的字段不进：`reference_detail`、`triage_miss_sessions` 留在本机。
- **本机状态**：`.local/field-state.json` 按 session 保存指标。晚到的现场回报更新同一 session 的结论；`traces/` 被清理不丢历史。
- **聚合**：`scripts/build_field.py` 每台部署取最新一份报告，再按周把各部署的计数相加（比率按 `ok` / `total` 加权），生成 `metrics/field.yaml`。趋势点是**累计**口径，不是当周增量。
- **没有登记表**：部署集合来自报告本身，不再有预期集合。报告带 `deployment`；中心按它分组、求和，不要求预先登记，也不在报告未登记时拒收。
- **缺失可见（弱化）**：`metrics_health.py` 只报「已有报告的部署最近一份超过全局 `report_stale_days`」，以及「一份现场报告都没有」。从没交过的部署不可见；`id` 写错或机器改名会静默变成新部署。这是去掉预期集合的代价。
- **读取边界**：`metrics/timeline.yaml` 的语义不变，仍是中心仓自己的事实快照；现场系列是独立一条，两者不相加。fork 的现场数据留在 fork，不随上游合并；知识内容同样不回流。

## 为什么是全量累计，不是增量

现场回报通常在诊断收尾之后才到：`feedback.outcome` 先写 `pending`，人回报后才改成 `resolved` / `not_resolved`。增量口径下，这些晚到的结论永远不会进任何一份之后的报告，误诊率会恒为 0。全量累计让下一份报告覆盖旧结论，中心侧只需要"每台部署取最新一份"，不需要在脚本里做减法。代价是每份报告随历史增长，但它是聚合值，增长的量级是字段数，不是 session 数。

## 条目级复审（2026-12 补充）

聚合段回答「整体好不好」，不回答「哪条该复审」。条目段补这一层，范围刻意收窄：

- **收什么**：只收有坏结局的条目（case `misdiagnosed > 0`，reference `fix_basis > 0`），带 `selected` / `loaded` / `resolved` / `misdiagnosed` 与归因拆分。全量已触达条目不进中心：好条目不产生动作，只会让报告随条目库线性增长。
- **从哪来**：投影本机源行 `metrics/entry-activity.d/`，调用与 `build_entry_activity.py` 相同的聚合函数；不读生成物，避免旧版本静默少算。
- **归因**：从 trace 现算，不写进条目行。每轮按 session 读 `attribution` 事件，误诊对象取 `feedback` 的 case（不是 hit），取最后一条非 `fix_basis` 结论；本机状态按 session 覆盖，晚到的结论在下一轮上报时生效。`unattributed` 是派生量：`misdiagnosed - case_error - execution_error`，不单独存储。结论冲突另记 `attribution_conflict`；reference 的 `fix_basis` 按 session × ref id 去重。
- **怎么用**：中心按 id 跨部署求和，只出合计，不出按部署明细。主率 `misdiagnosed / (resolved + misdiagnosed)`；`selected` / `loaded` 只作上下文，不平均不同分母。复审列表按 `review_window_days`（初始 90 天）取近期；`case_error` 才算待复审 case，`execution_error` 单列线索，reference 只给次数与命中单数、不算率；不自动退休。
- **不做什么**：条目段不进中心排序分数；排序仍只按本机记录算。

## 面板可见性与部署标识（2026-12 补充）

- 现场读数卡只显示团队合计、条目复审与覆盖计数（N 台报过 / M 台近期上报 / K 台超期），不列每台部署的 id 或指标；累计读数卡仍显示本部署标识（自己的）。逐部署明细只在 `metrics_health.py` 的 CLI 与 `--json` 里，供维护者核对。个人报告仍在 git 里、可按提交人审计，面板不是审计面。
- 部署标识由用户配置自动生成，首次写入时落 `~/.config/ascend-sleuth/deployment-id`；没有 owner、没有手工登记，也没有按部署的 cadence。
- 面板的 `entry-activity` 生成物按环境变量 → 用户配置 `~/.config/ascend-sleuth/deployment-id` → `sleuth.config.yaml` → 旧 `.local/deployment-id` → 目录名解析，与 `entry_activity.deployment()` 同一套。
- 代价：没有预期集合，从没上报的部署不可见；`id` 写错或机器改名会静默变成新部署，只能靠覆盖数发现。

## 被否决的替代方案

- **允许本机运行行进 PR**（现行条目的原路径）：每条行带 checkout、知识库版本与逐次工具调用，与所改内容无关；多人的行按 id 求和会把一台机器的表现混进另一台；而且行里没有路由与候选信息，算不出路由准确率。
- **增量上报**：见上节，晚到的回报会永久丢失；要做对必须让中心按 session 去重，等于把 session 级数据交上去。
- **诊断收尾时自动上报**：诊断不访问客户环境，也不应该每单开一次上报；每次知识整理产一份，与现有节律一致。
- **只做体检、不做通道**：能把"从来没有数据"报出来，但数据仍然缺；季度校准继续只能读 replay 快照。
- **把现场读数写进 `timeline.d/` 同一族**：会让面板、体检器、演进看板、生成器四个读点各加一条"只算中心期"的过滤；新一族的源与生成物形状与条目使用记录一致，新增读点只有一个。

## 影响

- 中心趋势从一条变成两条：中央事实（`timeline.yaml`）与现场读数（`field.yaml`）。报告里引用哪个数要说清楚。
- 部署迁移到新机器就是新的部署标识，旧机器的历史留在旧标识下；交接时两台各用各的标识，计数不合并。
- 字段白名单与用户配置路径需要人维护。白名单变化要同时改 `scripts/metrics/field.py`、`docs/mechanism/diagnosis-observability.md`、`docs/guide/metrics.md` 与本篇。
- 体检只报 warn 意味着它不会挡 merge；中心侧真正能挡的是 `build_field.py --check`（源形状、生成物一致）与生成物守卫。
- 现场读数只覆盖诊断侧比率。条目排序分数仍只由本机记录决定，这是有意保留的边界：分数服务于本机检索，不需要跨部署可比。


## 2026-12 修订：单一读源与条目计数上仓

后续共识部分修订了本 ADR：

- 条目聚合行（`metrics/entry-activity.d/` 的 `case/ref/tool` 行，不含 session id 与客户原文）随知识整理 PR 提交，供中心算分；逐会话明细仍只留本机。
- 诊断侧使用指标统一只读 `metrics/field.yaml`；`timeline.d` 的 live 期只保留结构侧与内容流程侧。
- 新鲜度类天数只作提醒，不参与 `metrics_health.py --check` 的失败退出码；知识整理的节律由维护者决定，不按周。
- 报告字段白名单新增 `sessions_in_progress`、`sessions_duplicate`、`unreported_hits`、`pending_hit_sessions`、`oldest_pending_days`、`hit_rate`、`resolution_rate`；反馈事件按 `(session, case)` 取最后一条有效结论，未结单与重复单不进比率分母。

## 2027-01 修订：条目计数改为无游标按部署全量快照

后续共识再次修订本篇与 `0011` 共同定下的条目计数机制：本机不再靠游标推进往周文件追加增量，改为每次运行从本地全部 trace 重算、整体覆盖「每个部署一份」的快照。现场读数通道（`field.d/`）不变。

### 为什么改

旧机制是三件套：本地 `.settle-state.json` 游标记「结算到哪」、周文件按 `(deployment, run, week, kind, id)` 追加增量行、结论翻转时往原周写 `-1` 冲销行。它在「几台部署、几百条案例、离线 git PR 同步」的规模下没有带来与复杂度匹配的收益，反而有两类静默失效：

- 游标丢失、被清理或换机重跑时，`load_cursors` 返回空，所有历史事件再写一遍 `+1`——带新的 `run` 时间戳，绕过相邻去重，**永久重复计分**。`--audit` 只能查「有没有漏」，查不出「有没有重」。
- 机器部署名漂移时，跨部署按 id 求和直接双计。

同一仓库的现场读数（`metrics/field.py`）走的是「每部署全量累计快照、中心取最新」：天然幂等、晚到结论自动覆盖、没有单点状态文件。条目计数改成同构，依据是 #843 架构评审的判断；实现在 `scripts/metrics/trace.py`（读取与结算）与 `scripts/metrics/activity.py`（快照总装）。

### 新机制

- **文件布局**：每台部署一份 `metrics/entry-activity.d/deploy-<部署>.yaml`，由 `scripts/trace_entry_activity.py --apply`（兼容入口 `scripts/settle_trace_feedback.py --apply` 写同一份）从本地全部 trace 重算后**整体覆盖**。行格式不变（一行一条、`kind: case` / `ref` / `tool`），`week` 写在行里；`run` 固定写 `snapshot`、不记 `checkout` / `kb_rev`——同一份 trace 跑两次逐字节一致，检出版本看 git 历史。
- **归周**：触达与先验按 trace 的 `created_at` 落周（缺失退当前周）；现场回报按 `(session, case)` 与 `(session, 条目)` 取**最后一条有效** feedback 事件，落在事件自身所在的周（`at` / `confirmed_at`，缺失退 `created_at`，再退当前周）。
- **幂等**：没有「上一次算到哪」。删掉任何本地临时状态再跑，计数零翻倍。
- **跨周冲销删除**：结论改判或撤销直接体现在重算结果里——旧周归零、新周计数生效，不再写 `-1` 冲销行。
- **历史兼容**：`metrics/entry-activity.d/2026-W42.yaml` 的 3 条 `kind: baseline` 搬运行原样保留、只读；历史周文件里的旧增量 `case` / `ref` / `tool` 行不再读取（快照已把它们全部重算进去，叠加就是双计），读端跳过并给一行迁移提示，不删用户本地文件。
- **门不变**：`verify_entry_activity.py` 继续执行唯一键（快照行 `(deployment, week, kind, id)`）、行键白名单、id 存在、部署名一致；快照里同键两行多半是 `merge=union` 把两份快照拼在一起，读端只留第一行并报红，处置是重跑覆盖。

### 代价

- 快照反映 `traces/` **当前**持有的事实。清理 `traces/` 后下一次快照会变小，不像追加型账本那样保留历史；变化出现在 PR diff 里，不静默。历史累计值只有搬运的 baseline 行与已提交的快照版本（git 历史）。
- 快照为空时 `--apply` 拒绝写入并明确报错（已有快照保持原样），不写空文件。

### 什么时候再谈分片缓存

单部署历史 `traces/` 增长到万级、且全量确定性重算实测超过 5 秒时，再考虑按周分片缓存——且依然应采用**内容哈希幂等覆盖**，不回到本地增量游标。在那之前，全量重算的耗时随 trace 数线性增长，当前规模下可忽略。
