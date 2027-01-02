# 指标采集与体检操作手册

这份手册面向日常维护知识库和查看观测面板的工程师，只讲三件事：按什么顺序运行命令、各项指标该怎么解读、出错后如何恢复。如果你想了解这套数据面为什么这样拆分，请阅读 [diagnosis-observability.md](../mechanism/diagnosis-observability.md)；所有容量线与告警阈值的具体数值统一维护在 [`metrics/gates.yaml`](../../metrics/gates.yaml)，本手册不重复抄录。

## 三条数据通道

仓库里的观测数据按用途分成三条独立通道，每条通道都严格区分「提交进仓库的源文件」与「脚本重建的生成物」：

| 通道 | 源文件（纳入 git） | 生成物（由脚本重建，勿手改） | 主要用途 |
|---|---|---|---|
| 现场诊断读数 | `metrics/field.d/<部署>-<时间>.yaml`，每台部署提交一份截至当前的全量累计报告 | `metrics/field.yaml`，由 `scripts/build_field.py` 汇总重建 | 跨部署统计命中率、解决率、误诊率与路由准确率 |
| 条目使用与排序输入 | `metrics/entry-activity.d/deploy-<部署>.yaml`（另有历史基线文件 `2026-W42.yaml`） | `metrics/entry-activity/<部署>.yaml`，由 `scripts/build_entry_activity.py` 重建 | 记录案例与先验的每周使用次数，供 `scripts/score_entries.py` 计算排序分 |
| 结构与流程快照 | `metrics/timeline.d/<期号>.yaml`，每期对应一个只追加的快照文件 | `metrics/timeline.yaml`，由 `scripts/build_timeline.py` 合并重建 | 追踪知识库结构与整理流程的长期趋势，供体检与演进看板读取 |

刚克隆仓库时，面板里的诊断数据几乎是空的，这是正常现象。仓库只保存早期迁移的历史基线以及各部署已经提交的聚合快照，并不包含某台机器上尚未整理的逐会话轨迹。本地诊断默认只写入 `traces/`，逐会话明细存放在本机的 `metrics/entry-activity.local/`，需要运行下面的整理命令才会汇总生成。

## 日常操作顺序

每次诊断结束时只会往本机 `traces/` 追加记录，以下六个步骤统一在知识整理阶段由维护者按顺序触发。执行频率由团队按实际诊断量决定，不强制每周固定运行。

```bash
# 1. 重算条目使用快照：先试跑查看周分布与行数，确认后再加 --apply 全量重算并覆盖
python3 scripts/trace_entry_activity.py
python3 scripts/trace_entry_activity.py --apply
python3 scripts/build_entry_activity.py
python3 scripts/verify_entry_activity.py

# 2. 计算条目排序分：汇总全部部署的生成物，分数只写入索引生成物，不改案例文件
python3 scripts/score_entries.py
python3 scripts/score_entries.py --check-overrides

# 3. 更新跨部署现场读数：先试跑预览差异，--apply 会写入 field.d/ 并更新 .local/field-state.json
python3 scripts/metrics_field.py
python3 scripts/metrics_field.py --apply

# 4. 运行体检门禁：所有判据均读取 metrics/gates.yaml，退出码含义见下表
python3 scripts/metrics_health.py --check

# 5. 生成一期时间线快照（需要留档时执行）：期号自动生成，同日重复会自动追加 -2 后缀
python3 scripts/metrics_snapshot.py --kind live            # 第一行输出本次建议期号
PERIOD=2027-W05-live-0115                                  # 替换为上一步打印的期号
python3 scripts/metrics_snapshot.py --emit-yaml > "metrics/timeline.d/$PERIOD.yaml"
python3 scripts/build_timeline.py

# 6. 校验生成物一致性：配了主干自动重建任务的仓库由合入后任务提交生成物；本地验收后可还原工作区生成物
python3 scripts/rebuild_generated.py --check
```

操作时有四点需要注意：

- `trace_entry_activity.py --local-only` 只刷新本机的逐会话明细，不会改写仓库里的快照文件，面板展示默认调用这一模式。日常整理请使用 `--apply`；旧入口 `settle_trace_feedback.py --apply` 会写入同一份快照，无论先跑哪个、重复跑多少次，最终结果都完全一致。
- 本机如果没有新增诊断记录，或已有会话的结论没有变化，`metrics_field.py --apply` 会跳过写入，只有加上 `--force` 才会强制生成新文件。首次写入时，脚本会在用户配置目录 `~/.config/ascend-sleuth/deployment-id`（Windows 为 `%APPDATA%`）持久化当前机器的部署标识。
- `metrics_snapshot.py` 本身不直接写文件：默认打印可读摘要，加上 `--emit-yaml` 后输出单期 YAML，由维护者复核分母无误后再重定向到 `metrics/timeline.d/`。字段 `recorded_at` 代表人工复核日期，脚本预填的当天日期并不代表已经完成复核。
- 如果你在 git worktree 中执行上述命令，脚本会自动将 `traces/` 和本机明细解析回主工作目录，不会误读 worktree 里的空目录。

### 体检脚本的退出码

运行 `python3 scripts/metrics_health.py --check` 时，退出码严格区分「正常」「指标越界」和「检查器失效」三种状态：

| 退出码 | 含义 | 建议动作 |
|---|---|---|
| `0` | 所有判据都完成了评估，且没有越界项 | 本期没有阻塞问题，可以继续 |
| `1` | 至少有一项判据触发越界 | 按体检报告中对应条目的 `action` 字段逐项处置 |
| `2` | 至少有一项判据未能评估，说明检测器或数据源异常 | 此时「无越界」结论不成立，必须先修好检测器或数据源再重跑 |

不加 `--check` 时，脚本始终以退出码 `0` 结束，只输出体检报告。各项新鲜度与记录陈旧检查只作提醒，不会拉红退出码。

## 指标口径速查

判读比例类指标时，必须连同分母一起查看；当分母小于 10 时，单次诊断就能造成剧烈波动，不宜据此下结论。

| 指标或规则 | 计算方式 | 判读要点 |
|---|---|---|
| 命中单占比 `hit_rate` | 已结单且非重复的会话中，命中真实知识库案例的比例 | `in_progress` 会话仅计入 `sessions_total` 与 `sessions_in_progress`；重复单计入 `sessions_duplicate`；两者都不进入分母 |
| 命中后解决率 `resolution_rate` | 已有现场回报的命中单里，`feedback.outcome=resolved` 的比例 | 按 `(session, case)` 取最后一条有效 `feedback` 事件；顶层 `status=resolved` 仅表示诊断流程结束，不计入解决率 |
| 误诊率 `misdiagnosis_rate` | 已有现场回报的命中单里，`not_resolved` 与 `partial` 所占的比例 | 尚未回报的命中单绝不当作成功，统一单列在 `unreported_hits`、`pending_hit_sessions` 与 `oldest_pending_days` |
| 排序分小样本保护 | 有效反馈不足 3 条时，`score` 保持在冷启动先验分 | 有效反馈按未衰减原始计数 `resolved + misdiagnosed + self_resolved` 计算；`--json` 仍输出 `raw_posterior`、`feedback_count` 与 `feedback_sufficient`；`score_override` 优先于该保护 |
| 事后整理会话 | 标有 `origin: retrospective` 的会话不进入任何比率分母 | 跨部署现场报告中显式计为 `retrospective_sessions`；本地 `trace_metrics.py` 输出里同名计数记作 `retrospective_excluded` |
| 容量线与健康阈值 | 统一读取 `metrics/gates.yaml` | 容量线位于 `gates:` 段；`case_low_confidence_score`、`case_low_confidence_alert_ratio`、`reference_stale_days` 位于 `health:` 段；面板读不到时使用内置默认值并在界面注明 |
| 新鲜度提醒 | 对应 `live_snapshot_max_age_days`、`structural_max_age_days`、`entry_activity_stale_days` 与 `field.report_stale_days` | 仅提示数据偏旧，不阻断体检门禁；维护节奏由团队自主掌握 |
| 零分母处理 | 分母为 `0` 的比率统一记作「不可解读」 | 禁止记为 `0` 或解读为「零问题」；写入 notes 时须注明「本期该指标不可解读（原因）」 |

### 一次诊断的读入成本

运行 `scripts/index_read_cost.py` 可以评估单次诊断需要读入多少 token，结果拆为四个分项。具体软硬阈值可直接执行 `grep -B1 -A4 "dimension:" metrics/gates.yaml` 查询：

| 读入分项 | 触发时机 | 对应阈值 |
|---|---|---|
| 类视图 `knowledge/_index/<ns>__<category>.list` | 路由成功判定出具体类别时 | `cell_read_soft_tok` 与 `cell_read_hard_tok` |
| 兜底视图 `knowledge/_index/<ns>.list` | 路由未能判定出具体类别时 | `fallback_read_soft_tok` 与 `fallback_read_hard_tok`，数值与类视图一致 |
| 先验层 | 步骤 2 结束与步骤 5 查证时 | 不设固定上限：先验按检索读取，成本不随库规模线性增长，退化量体现为检索残量 |
| 阶段二候选全文（最多 5 条） | 候选验证阶段 | 不设字数上限：上限已由候选条数控制，强压单篇字数会直接削弱证据完整度 |

### 计数、排序分与人工覆盖的存放位置

为了避免观测数据频繁改动案例正文，三类数值分别存放在三个位置：

| 数值类别 | 存放位置 | 维护方式 |
|---|---|---|
| 原始使用计数（选中、加载、解决、误诊、自证解决、先验三态、消费点、排除） | `metrics/entry-activity.d/deploy-<部署>.yaml` 的快照行；历史基线在 `2026-W42.yaml` | 由 `trace_entry_activity.py --apply` 重算覆盖 |
| 条目排序分 | `knowledge/_index.yaml` 与 `knowledge/_index/*.list` | 由 `score_entries.py` 计算、`build_index.py` 写入；配了自动重建任务的仓库由主干提交 |
| 人工覆盖分 | 案例正文中的可选字段 `score_override`（含 `score`、`reason`、`by`） | 仅由人工修改并经两人复核；`--check-overrides` 强制检查 `reason` 非空 |

### 两套 token 统计口径不可混比

不同脚本统计 token 的方式不同，引用数据时必须注明口径，切勿把估算值与计费值直接相减：

- **提供方计费口径**：`session_cost.mjs` 与 `trace_entry_activity.py` 直接读取模型服务商返回的 usage 计费字段。
- **离线估算口径**：`audit_skill_cost.py` 按字节数 `B/3.4` 折算；`index_read_cost.py` 按中文字符 1 tok、其余字符 3.6 字符折算 1 tok。

如需排查单次会话里哪个工具最耗成本，可运行 `node scripts/session_cost.mjs --tools --file <会话日志>`。脚本会按工具名列出调用次数与累计返回字符数（其中 `≈tok` 按 `B/3.4` 折算），并在重复行标出完全相同的重复调用次数与同一目标的重复访问次数。总花费等于调用次数乘以单次返回量，只盯单条上限容易漏掉高频重复读取。

### 其余指标与可选切片说明

除核心比率外，`trace_metrics.py` 与相关脚本还产出以下诊断辅助指标。其中 `--kb-baseline` 与 `--source-usage` 两个可选切片只输出到终端摘要和 `--json`，不会进入 `timeline.yaml`；若要将新字段纳入时间线，必须同步更新 `scripts/metrics/schema.py` 中的 `LIVE_FIELDS` 白名单与快照结构。

| 指标 | 含义说明 | 数据来源 |
|---|---|---|
| 路由准确率 `routed_accuracy` | 最终定位到的根因是否落在当时加载的 namespace 集合内 | triage `routed` 或 `triage_semantic` 的 `namespace` 与命中案例实际所属 namespace |
| 按类命中 `by_category_hit` | interrupt、precision、performance 三类问题各自的命中率 | triage 与 `triage_semantic` 的 category 判定及命中事件 |
| 路由未命中归类 `triage_miss_classes` | 分为四类：`lexical_gap`（用户原文含信号词但词法层漏检，进入 router 错例池）、`semantic_path`（级联降级）；`routed_unrecorded`（有 triage 事件却未记 `routed`）、`no_triage_event`（无 triage 事件） | triage 与 `triage_semantic` 事件形态，结合用户文本是否含错误码、环境变量、算子名、文件名或版本号 |
| 跨面读取 `cross_domain_sessions` 与 `cross_domain_unlinked` | 前者统计读过设备面条目的会话数；后者统计根因在设备面却未读取对应条目的会话数 | `reference_lookup` 中 `purpose: cross_domain` 事件，以及顶层 `root_cause_domain: hardware`（`skipped` 不算已读） |
| 归因比 `attribution_ratio` | 误诊会话中「案例本身有误」与「执行过程有误」的占比 | trace 中的 `attribution` 事件 |
| 反馈捕获 `feedback_capture` | 已有现场回报的命中单占全部已结单且非重复命中单的比例 | 每个会话最后一条有效 `feedback` 事件，按 `resolved`、`not_resolved`、`partial` 分桶 |
| 兜底检索挽救 `tier3` | `used` 为触发 Tier 3 兜底检索的会话数；`saved` 为其中未命中案例但最终 `status=resolved` 的会话数 | trace 中的 `tier3` 事件；挽救率由读者按 `saved / used` 计算 |
| 先验引用与消费点 `reference` / `reference_outcomes` / `reference_purposes` | 统计先验引用次数、引用后诊断结束率、触发三态分布及消费点分布 | `reference_lookup` 事件的 `outcome`（`hit`/`miss`/`skipped`）与 `purpose`（`collect`/`signature`/`background`/`fix`/`procedure`）；`skipped` 不计引用次数，`cross_domain` 不计入本项 |
| 流程加载与跟随 | 包含流程加载率（`purpose: procedure` 会话占比）、跟随深度（`procedure_follow` 的 `steps_executed` 与 `branch_taken`）及跟随后结束率 | `reference_lookup` 与 `procedure_follow` 事件；加载率仅反映活动频率，须与结束率对照判读；跟随深度为 agent 自报，仅作趋势参考 |
| 轨迹完整性 `trace_completeness` | 记录在案的步骤数与实际执行步骤数的比值 | 代理指标：检查轨迹是否包含 triage 与过滤步骤 |
| 置信度分布 `confidence_distribution` | 排序分低于 0.5 的低置信案例占比 | 统计自 `knowledge/_index.yaml` 中的 score（由 `score_entries.py` 算出，不写入案例正文） |
| 零执行评估记录 | 停止原因分布与漏记数、并发分组标记与候选全集事件数，以及字段违规明细 | 顶层 `stop_reason`（合法词表见 `scripts/metrics/schema.py` 的 `KNOWN_STOP_REASONS`）及事件的 `parallel_group`、`considered_candidates`；未记录与显式记作 `unknown` 分开统计，旧轨迹不回填 |
| 知识基线切片（`--kb-baseline`，默认关闭） | 对比 `kb_behind` 为落后、最新与 unknown 三组的解决率差异，以及 `kb_merge: ff-only` 的触发率 | trace 顶层 `kb_behind` 与 `kb_merge`；字段缺失归入 unknown 组 |
| 源码取用切片（`--source-usage`，默认关闭） | 统计 `source_analysis` 中仓库与版本写法种数、`fetch_exit` 分布、`verify` 三态、按仓失败及漏记数 | agent 事件 `source_analysis` 的 `repo`、`ref`、`fetch_exit` 与 `verify` 字段 |
| 外部 issue 回放校验 | 案例经上游 issue 回放校准后的三态分布：`consistent`、`self_consistent`、`inconsistent` | `.s2-replay/*.result.yaml` 经 `settle_s2_feedback.py` 写入案例 `validation_record`；与现场解决率分属独立通道，待积累真实数据后再接入 timeline |
| 自起草采纳率 | 通过知识整理校验的草案数占 agent 起草总数的比例 | 暂无数据源，待上游采集链路落地后补齐 |

## 排错与恢复

遇到脚本报错或合并冲突时，可按以下对照表直接定位和恢复：

| 报错现象 | 常见原因 | 恢复步骤 |
|---|---|---|
| `trace_entry_activity.py --apply` 以退出码 `2` 退出，提示快照为空 | 本机当前没有可汇总的条目使用记录 | 脚本不会写入空文件，原有快照不受影响；待产生诊断轨迹后再运行 |
| `trace_entry_activity.py --apply` 以退出码 `2` 退出，提示读不到会话日志但旧明细里有账单 | 会话日志路径变更，或未设置 `DSH_HOME` | 快照未覆盖；请修复日志路径，或在确认放弃关联账单时显式加上 `--no-session-log` 重跑 |
| `trace_entry_activity.py --apply` 以退出码 `2` 退出，提示部署名非法 | 解析出的部署名包含非法字符 | 通过环境变量 `ASCEND_SLEUTH_DEPLOYMENT` 显式指定合法名称（仅允许字母、数字、点、下划线与连字符） |
| `trace_entry_activity.py --local-only` 以退出码 `2` 退出 | 部分诊断会话找不到对应的会话日志 | 旧版明细已保留且未被覆盖；面板会据此展示加载失败提示 |
| `metrics_field.py --apply` 以退出码 `1` 退出，提示条目归因数大于误诊数 | 条目使用快照落后于最新 trace | 先依次执行 `settle_trace_feedback.py --apply` 与 `trace_entry_activity.py --apply`，再重跑本命令 |
| `metrics_field.py --apply` 以退出码 `1` 退出，提示本机状态属于另一部署 | 当前部署标识发生变更，两台部署的累计计数不能直接相加 | 恢复原部署标识，或在确认切换新部署时移走 `.local/field-state.json` 后重跑 |
| `verify_entry_activity.py` 报错，提示同一键出现多行 | 两份快照在合并时被意外拼接到了一起 | 直接重跑 `python3 scripts/trace_entry_activity.py --apply` 覆盖即可；快照不依赖游标，重跑就能自愈 |
| `build_timeline.py --check` 校验失败 | 手工编辑了 `metrics/timeline.yaml`，或源文件与生成物不同步 | 运行 `python3 scripts/build_timeline.py` 从源文件重新生成 |
| `metrics_health.py --check` 以退出码 `2` 退出 | 部分判据未能完成评估 | 加 `--json` 查看 `broken` 字段定位原因；若是容量线未评估，请先跑 `python3 scripts/build_index.py` |
| 面板展开某条诊断时显示格式偏旧或缺少字段 | 该条本机明细缺少 `cost.window` 等新字段 | 面板展开时会自动调用 `trace_entry_activity.py --local-only` 完成重建 |
| 多人同时更新同一部署的快照引发冲突 | `deploy-*.yaml` 不启用 union 合并，按常规 git 冲突处理 | 任意保留一侧后重跑 `trace_entry_activity.py --apply` 与 `build_entry_activity.py` |

如果 `metrics/timeline.d/<期号>.yaml` 写错了内容，请记住它是只追加的源文件，原则上不回头修改历史期号（`2026-09-12` 之前的早期文件除外）。至于已经合入主干的指标口径变更如何回滚，不在本手册讨论范围内。

## 季度回顾

每季度做系统复盘时，先运行一次 `python3 scripts/metrics_health.py`，把超期未更新、越界未处理和本期不可解读的项目先筛出来。随后直接从 YAML 读取两类趋势，无需人眼翻历史 diff：

- **诊断效果趋势**：查看 `metrics/field.yaml`（其中 `weeks` 保存各部署按周累计的读数）与 `metrics/field.d/` 下的历史报告，重点核对命中单占比、命中后解决率、误诊率、路由准确率以及待回报的反馈积压。
- **结构与流程趋势**：查看 `metrics/timeline.yaml` 中的 live 快照序列，检查容量边界与内容整理效率的变化。

## 相关文档

- 观测数据模型、面板消费契约与边界失败模式：[diagnosis-observability.md](../mechanism/diagnosis-observability.md)
- 源与生成物分离、观测与案例解耦的设计决策：[ADR-0011](../adr/0011-diagnosis-observability-data-plane.md)
- 生成物统一由主干任务重建的约定：[ADR-0012](../adr/0012-generated-views-main-owned.md)
- 现场全量累计快照与条目按部署覆盖的设计修订：[ADR-0013](../adr/0013-field-metrics-reporting.md)
- 目录归属与多人分支协作规范：[git-workflow.md](git-workflow.md)
