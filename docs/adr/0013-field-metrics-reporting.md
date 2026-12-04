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

- **部署标识**：首次上报时生成在 `.local/deployment-id`（gitignored，锚主检出），形如 `ascend-sleuth-1a2b3c4d`；环境变量 `ASCEND_SLEUTH_DEPLOYMENT` 与 `sleuth.config.yaml` 的 `deployment.name` 可以显式覆盖。不再按目录名取名——所有 clone 的目录名都相同，分不开。
- **上报单位**：每次知识整理跑一次 `python3 scripts/metrics_field.py --apply`，产出一份 `metrics/field.d/<部署>-<YYYYMMDD-HHMM>.yaml`。一份报告是**截至此刻的全量累计**，不是增量。
- **上报内容**：只有白名单字段（`sessions_total`、`tier2_hit`、`routed_accuracy`、`misdiagnosis_rate`、`by_category_hit`、`feedback_capture`、`trace_completeness`、`triage_miss_classes`、`stop_reasons`），另带 `skipped_traces`（解析失败、没进累计的 trace 数）让分母缺口可复核。带 id 的字段不进：`reference_detail`、`triage_miss_sessions` 留在本机。
- **本机状态**：`.local/field-state.json` 按 session 保存指标。晚到的现场回报更新同一 session 的结论；`traces/` 被清理不丢历史。
- **聚合**：`scripts/build_field.py` 每台部署取最新一份报告，再按周把各部署的计数相加（比率按 `ok` / `total` 加权），生成 `metrics/field.yaml`。趋势点是**累计**口径，不是当周增量。
- **登记表**：`metrics/deployments.yaml` 一行一台部署（id / owner / cadence_days / joined_at / 可选 left_at）。没有登记表就判不出"该报没报"，只能看到"一份都没有"。退场写 `left_at`：体检不再要求它上报，历史报告仍留在趋势里；直接删行会让既有报告变成未登记。
- **缺失可见**：`metrics_health.py` 增加现场读数面，报三件事——登记了从没上报、超过约定间隔没上报、登记表长期没有新增。只出 warn，不出 fail：中心不能强迫另一台机器跑命令。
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

## 面板可见性与自动登记（2026-12 补充）

- 现场读数卡只显示团队合计、条目复审与覆盖计数（N 台登记 / M 台按约定上报 / K 台超期），不列每台部署的 id、owner 或指标；累计读数卡仍显示本部署标识（自己的）。逐人明细只在 `metrics_health.py` 的 CLI 与 `--json` 里，供维护者核对与催报。个人报告仍在 git 里、可按提交人审计，面板不是审计面。
- 首次上报时 `metrics_field.py` 自动追加登记行，owner 取 `ASCEND_SLEUTH_OWNER` → git `user.name` → `user.email` → `unknown`；登记表一行一条并配 `merge=union`，两人各加一台不会冲突。用户不需要手工登记。
- 面板的 `entry-activity` 生成物按环境变量 → `sleuth.config.yaml` → `.local/deployment-id` → 目录名解析，与 `entry_activity.deployment()` 同一套。
- 代价：自动登记后，「已登记但从没上报」只对旧的手工登记行成立；新部署在首次上报前不可见，缺失判断降为覆盖计数，团队名单核对回到维护者手上。

## 被否决的替代方案

- **允许本机运行行进 PR**（现行条目的原路径）：每条行带 checkout、知识库版本与逐次工具调用，与所改内容无关；多人的行按 id 求和会把一台机器的表现混进另一台；而且行里没有路由与候选信息，算不出路由准确率。
- **增量上报**：见上节，晚到的回报会永久丢失；要做对必须让中心按 session 去重，等于把 session 级数据交上去。
- **诊断收尾时自动上报**：诊断不访问客户环境，也不应该每单开一次上报；每次知识整理产一份，与现有节律一致。
- **只做体检、不做通道**：能把"从来没有数据"报出来，但数据仍然缺；季度校准继续只能读 replay 快照。
- **把现场读数写进 `timeline.d/` 同一族**：会让面板、体检器、演进看板、生成器四个读点各加一条"只算中心期"的过滤；新一族的源与生成物形状与条目使用记录一致，新增读点只有一个。

## 影响

- 中心趋势从一条变成两条：中央事实（`timeline.yaml`）与现场读数（`field.yaml`）。报告里引用哪个数要说清楚。
- 部署迁移到新机器就是新的部署标识，旧机器的历史留在旧标识下；交接时两台都可登记，计数不合并。
- 登记表与字段白名单都需要人维护。白名单变化要同时改 `scripts/field_report.py`、`docs/mechanism/diagnosis-observability.md`、`docs/guide/metrics.md` 与本篇。
- 体检只报 warn 意味着它不会挡 merge；中心侧真正能挡的是 `build_field.py --check`（源形状、是否登记、生成物一致）与生成物守卫。
- 现场读数只覆盖诊断侧比率。条目排序分数仍只由本机记录决定，这是有意保留的边界：分数服务于本机检索，不需要跨部署可比。
