# ascend-sleuth Metrics

本篇是操作手册：跑什么命令、怎么读数、出错了怎么恢复。数据怎么流转、为什么这样设计，见 [diagnosis-observability.md](../mechanism/diagnosis-observability.md)；阈值与可解读性下限在 [`metrics/gates.yaml`](../../metrics/gates.yaml)，本篇不抄数值。

## 三条数据通道

| 通道 | 源文件（进 git） | 生成物（脚本重建，不手改） | 用途 |
|---|---|---|---|
| 现场诊断读数 | `metrics/field.d/<部署>-<时间>.yaml`，每台部署一份全量累计 | `metrics/field.yaml`，由 `scripts/build_field.py` 重建 | 跨部署的命中、解决、误诊、路由比率 |
| 条目使用与排序输入 | `metrics/entry-activity.d/deploy-<部署>.yaml`，每台部署一份快照；历史搬运行在 `2026-W42.yaml` | `metrics/entry-activity/<部署>.yaml`，由 `scripts/build_entry_activity.py` 重建 | 条目每周计数；`scripts/score_entries.py` 据此算排序分 |
| 结构与流程快照 | `metrics/timeline.d/<期号>.yaml`，一期一个 | `metrics/timeline.yaml`，由 `scripts/build_timeline.py` 重建 | 结构侧与内容流程侧的趋势；体检与演进看板读它 |

刚克隆的仓库里面板几乎是空的，这不是坏了。仓库只带搬运行与各部署已提交的快照，不带任何一台机器上的逐会话数据；逐会话明细在本机 `metrics/entry-activity.local/`，诊断只写 `traces/`，要跑下面的命令才会生成。

## 日常操作（知识整理收尾，按顺序）

诊断只写 `traces/`，下面每一步由跑知识整理的人触发，顺序固定。节律由维护者决定，不要求每周跑。

```bash
# 1. 条目快照：先 dry-run 看行数与周分布，再 --apply 从本地全部 trace 重算并整体覆盖
python3 scripts/trace_entry_activity.py
python3 scripts/trace_entry_activity.py --apply
python3 scripts/build_entry_activity.py
python3 scripts/verify_entry_activity.py

# 2. 排序分：读全部部署的生成物，算出的分数只进索引生成物
python3 scripts/score_entries.py
python3 scripts/score_entries.py --check-overrides

# 3. 现场读数：dry-run 看将写入什么，--apply 写 field.d/ 并更新 .local/field-state.json
python3 scripts/metrics_field.py
python3 scripts/metrics_field.py --apply

# 4. 体检：判据读 gates.yaml，退出码见下表
python3 scripts/metrics_health.py --check

# 5. 组一期（需要留档时）：期号自动生成，同天撞号自动加 -2 后缀
python3 scripts/metrics_snapshot.py --kind live            # 默认输出第一行给出期号
PERIOD=2027-W05-live-0115                                  # 换成上一步给出的期号
python3 scripts/metrics_snapshot.py --emit-yaml > "metrics/timeline.d/$PERIOD.yaml"
python3 scripts/build_timeline.py

# 6. 全量重建校验：有合入后重建 job 的部署由主干提交生成物，本地看完用 git checkout -- <生成物> 还原
python3 scripts/rebuild_generated.py --check
```

几条细节：

- `trace_entry_activity.py --local-only` 只重建本机明细、不写快照，面板自动走这一档；`--apply` 是知识整理的入口。`settle_trace_feedback.py --apply` 与 `--apply` 写同一份快照，顺序与次数都无所谓。
- `metrics_field.py --apply` 在本机没有新诊断、结论也没变时不写新报告，`--force` 才强制写。首次写入会把部署标识落到用户配置 `~/.config/ascend-sleuth/deployment-id`（Windows 用 `%APPDATA%`）。
- `metrics_snapshot.py` 不写文件：默认打印人读摘要，`--emit-yaml` 打印单期源文件，由人复核分母后写进 `metrics/timeline.d/`。`recorded_at` 是复核日期，脚本预填的当天不等于已复核。
- 在 worktree 里跑这些命令时，`traces/` 与本机明细都解析到主工作目录，不读当前 worktree 的副本。

### `metrics_health.py --check` 的退出码

| 退出码 | 含义 | 处置 |
|---|---|---|
| `0` | 判据全部被评估过且无越界 | 本期没有阻塞项 |
| `1` | 有判据被违反 | 按报告里每条的 `action` 处置 |
| `2` | 有判据没被评估，检测器或数据源坏了 | 「没有越界」不成立，先修检测器或数据源再看结论 |

不带 `--check` 时始终退出 `0`，报告即结果。新鲜度与记录陈旧只作提醒，不参与退出码。

## 口径速查

| 读数 | 怎么算 | 注意 |
|---|---|---|
| 命中单占比 `hit_rate` | 已结单且非重复的会话里，命中真实知识库 case 的比例 | `in_progress` 单只计入 `sessions_total` / `sessions_in_progress`；重复单计入 `sessions_duplicate`；两者都不进分母 |
| 命中后解决率 `resolution_rate` | 有回报的命中单里 `feedback.outcome=resolved` 的比例 | 按 `(session, case)` 取最后一条有效 `feedback` 事件；顶层 `status=resolved` 只表示诊断收尾，不参与 |
| 误诊率 `misdiagnosis_rate` | 有回报的命中单里 `not_resolved` / `partial` 的比例 | 没回报的命中单不冒充成功，单列 `unreported_hits` 与 `pending_hit_sessions` / `oldest_pending_days` |
| 排序分的小样本保护 | 有效反馈不足 3 条时，`score` 停在冷启动先验 | 有效反馈 = `resolved` + `misdiagnosed` + `self_resolved`，按未衰减的原始计数算；同批数据仍输出 `raw_posterior`，`feedback_count` 看条数，`feedback_sufficient` 看是否达到门槛；`score_override` 优先于这条门槛 |
| 事后整理会话 | `origin: retrospective` 的会话不进任何比率分母 | 现场报告里显式计入 `retrospective_sessions`；诊断侧读数里同一个数叫 `retrospective_excluded` |
| 容量线与健康阈值 | 全部读 `metrics/gates.yaml` | 容量线在 `gates:` 段；健康三阈值 `case_low_confidence_score` / `case_low_confidence_alert_ratio` / `reference_stale_days` 在 `health:` 段；面板读它，读不到时退回内置兜底并在面板标明 |
| 新鲜度 | `live_snapshot_max_age_days` / `structural_max_age_days` / `entry_activity_stale_days` / `field.report_stale_days` | 只提醒、不报红；知识整理的节律由维护者决定 |
| `0/N` | 分母为 0 的比率写「不可解读」 | 不写 0，不读成「零问题」；写进 notes 时写「本期该指标不可解读（原因）」 |

比例类指标连同分母一起读，分母不足 10 时波动很大。

### 其他指标的定义

`--kb-baseline` 与 `--source-usage` 两个切片只进 `trace_metrics.py` 的人读输出与 `--json`，不进 live 快照：`verify_metrics.py` 的 `LIVE_FIELDS` 是白名单，新字段要进 timeline 得同时改白名单与快照 schema。

| 指标 | 含义 | 数据来源 |
|---|---|---|
| 路由准确率 `routed_accuracy` | 最终定位到的根因是否落在当时加载的 namespace 集合内 | triage `routed` / triage_semantic `namespace` 与 hit case 的实际 namespace |
| 执行-误诊归因比 `attribution_ratio` | 误诊中 case 错与执行错的比例 | trace `attribution` 事件 |
| 跨面读取 `cross_domain_sessions` / `cross_domain_unlinked` | 前者是读过设备面条目的 session 数；后者是根因在设备面却没读到条目的 session 数 | `reference_lookup` 的 `purpose: cross_domain`；顶层 `root_cause_domain: hardware` 且本单没有 cross_domain 事件（`skipped` 不算读过） |
| 按类命中 `by_category_hit` | interrupt / precision / performance 各自的命中率 | triage / triage_semantic 的 category 与 hit |
| triage miss 归类 `triage_miss_classes` | 未命中分四类。`lexical_gap`：user 文本含 token 类信号而词法层没接住，进 router 错例池；`semantic_path`：级联换挡；`routed_unrecorded`：有 triage 事件但 `routed` 未记；`no_triage_event`：没有 triage 事件 | triage / triage_semantic 事件形态与 user 文本是否含错误码、环境变量名、算子名、文件名、版本 |
| 置信度分布 `confidence_distribution` | 低置信（score < 0.5）case 占比 | `knowledge/_index.yaml` 的 score 统计；score 由 `score_entries.py` 算出，不落在案例里 |
| 自起草采纳率 | groom 验证通过的草案 / agent 起草总数 | 暂无数据源，落地后补 |
| trace 完整性 `trace_completeness` | 有 trace 记录的 step / 实际执行 step | proxy：含 triage 与过滤步 |
| Tier 3 收尾挽救率 `tier3` | `used`：走 Tier 3 兜底检索的会话数；`saved`：其中最终 `status=resolved` 且未命中 case 的会话数 | trace `tier3` 事件；挽救率由读者用 `saved / used` 算 |
| 反馈捕获 `feedback_capture` | 有回报的命中单 / 已结单且非重复的命中单 | 每个会话最后一条有效 `feedback` 事件，按 `resolved` / `not_resolved` / `partial` 分桶 |
| reference 引用与消费点 `reference` / `reference_outcomes` / `reference_purposes` | 引用次数、引用后诊断收尾率、触发三态分布、消费点分布 | `reference_lookup` 事件：`outcome` 的 `hit` / `miss` / `skipped`；`purpose` 的 `collect` / `signature` / `background` / `fix` / `procedure`；`skipped` 不计入引用次数；`cross_domain` 不计入本行 |
| 流程加载与跟随 | 流程加载率（`purpose: procedure` 的会话占比）、每条流程的跟随深度（`procedure_follow` 的 `steps_executed` / `branch_taken`）与跟随后诊断收尾率 | `reference_lookup` 与 `procedure_follow` 事件；加载率是活动度量不是价值度量，要与跟随后收尾率配对读；跟随深度是 agent 自报，只作趋势信号 |
| 零执行评估所需的记录 | 停止原因分布与未记录数、同批并发标记与候选全集的事件数、字段违规明细与总数 | 顶层 `stop_reason`（词表见 `scripts/metrics/schema.py` 的 `KNOWN_STOP_REASONS`）、事件的 `parallel_group` / `considered_candidates`；未记录与记了 `unknown` 分开算，旧 trace 不回填 |
| 知识基线切片（`--kb-baseline`，默认关闭） | `kb_behind` 落后 / 最新 / unknown 三组各自的解决率与组间差；`kb_merge: ff-only` 的触发率 | trace 顶层 `kb_behind` 与 `kb_merge`；字段缺失计入 unknown 组 |
| 源码取用切片（`--source-usage`，默认关闭） | `source_analysis` 的仓写法与版本写法种数、`fetch_exit` 分布、`verify` 三态、按仓失败、分字段的未记录数 | agent 事件 `source_analysis` 的 `repo` / `ref` / `fetch_exit` / `verify` |
| issue 回放内容验证 | case 被 issue 回放校准验证的分布：`consistent` / `self_consistent` / `inconsistent` | `.s2-replay/*.result.yaml` 经 `settle_s2_feedback.py` 写进 case `validation_record`；与现场解决率是独立通道，待有真实数据后再进 timeline |

### 一次诊断的读入成本：四个分项

`scripts/index_read_cost.py` 报查一次问题要读进来多少 token，分四项。判线数值现查 `metrics/gates.yaml`（`grep -B1 -A4 "dimension:" metrics/gates.yaml`），本篇不抄。

| 分项 | 何时读 | 判线 |
|---|---|---|
| 类视图 `knowledge/_index/<ns>__<category>.list` | category 判出来时 | `cell_read_soft_tok` / `cell_read_hard_tok` |
| 兜底视图 `knowledge/_index/<ns>.list` | category 没判出来时 | `fallback_read_soft_tok` / `fallback_read_hard_tok`，与类视图同一套数值 |
| 先验层 | 步骤 2 收尾与步骤 5 | 不判：检索式读取，成本不随库大小线性涨；退化量是检索残量 |
| 阶段二候选全文（≤5 条） | 候选验证 | 不判：上限是读几条候选，压低字数等于压低证据量 |

### 计数与分数分居三处

| 量 | 写在哪 | 谁写 |
|---|---|---|
| 计数（被选中、被加载、解决、误诊、自证解决、先验三态、消费点、被排除） | `metrics/entry-activity.d/deploy-<部署>.yaml` 的快照行；历史累计在 `2026-W42.yaml` 的搬运行 | `trace_entry_activity.py --apply` |
| 排序分数 | `knowledge/_index.yaml` 与 `knowledge/_index/*.list` | `score_entries.py` 算、`build_index.py` 写；有合入后重建 job 的部署由主干 job 提交 |
| 人工覆盖的分数 | 案例的可选字段 `score_override`（`score`、`reason`、`by`） | 人，两人复核；`--check-overrides` 判 `reason` 必填 |

### 两套 token 算法不可比

`session_cost.mjs` 与 `trace_entry_activity.py` 读的是提供方 usage（计费）。`audit_skill_cost.py` 按字节 B/3.4 折算，`index_read_cost.py` 按 CJK 一字一 token、其余 3.6 字符一 token 折算，两者都是估算。同一个量用两套算法得到的数不可比，引用时写明是哪一套。

`node scripts/session_cost.mjs --tools --file <会话日志>` 按工具名列出调用次数与返回累计字符数（`≈tok` 是字符数按 B/3.4 折算），重复那一行给参数完全相同的调用多出几次、同一目标被重复访问几次。花费是调用次数乘每次返回量，只看单条上限会漏掉重复访问。

## 排错与回退

| 现象 | 原因 | 恢复 |
|---|---|---|
| `trace_entry_activity.py --apply` 退 `2`，提示快照为空 | 本地没有可记录的条目活动 | 不写空快照，已有快照保持原样；先有诊断再跑 |
| `--apply` 退 `2`，提示会话没读到日志但旧明细里有账单 | 会话日志路径变了或 `DSH_HOME` 没设 | 快照未写入；修好日志路径，或显式 `--no-session-log` 后重跑 |
| `--apply` 退 `2`，提示部署名非法 | 解析出的部署名含非法字符 | `ASCEND_SLEUTH_DEPLOYMENT` 显式指定（字母、数字、点、下划线、连字符） |
| `--local-only` 退 `2` | 部分会话没找到会话日志 | 旧明细已保留不覆盖；面板据此报失败 |
| `metrics_field.py --apply` 退 `1`，提示条目归因数大于误诊数 | 条目快照落后于 trace | 先跑 `settle_trace_feedback.py --apply` 与 `trace_entry_activity.py --apply`，再重跑 |
| `metrics_field.py --apply` 退 `1`，提示本机状态属于另一部署 | 部署标识变了，两台计数不能相加 | 改回原标识，或移走 `.local/field-state.json` 后重跑 |
| `verify_entry_activity.py` 报同键两行 | 两份快照被合并拼在一起 | 重跑 `python3 scripts/trace_entry_activity.py --apply` 整体覆盖；快照没有游标，重跑就是修复 |
| `build_timeline.py --check` 红 | 手改了 `metrics/timeline.yaml`，或源与生成物不一致 | 重跑 `python3 scripts/build_timeline.py` 从源重建 |
| `metrics_health.py --check` 退 `2` | 判据没被评估 | 看 `--json` 的 `broken` 字段；容量线未评估先跑 `python3 scripts/build_index.py` |
| 面板明细是旧格式或显示缺件 | 本机明细没有 `cost.window` | 面板展开时自动调 `trace_entry_activity.py --local-only` 重建 |
| 两人同时更新同一部署快照 | `deploy-*.yaml` 不配 union，走常规 git 冲突 | 取任一侧后重跑 `trace_entry_activity.py --apply`，再 `build_entry_activity.py` |

源文件写错时，`metrics/timeline.d/<期号>.yaml` 是 append-only 的源，不改历史期号（`2026-09-12` 之前的期豁免）。已合入指标口径的回滚不在本篇范围。

## 季度回顾

诊断侧趋势读 `metrics/field.yaml`（`weeks` 是按周累计的各部署读数）与 `metrics/field.d/` 历史报告，核对命中单占比、命中后解决率、误诊率、路由准确率与反馈债。结构侧趋势读 `metrics/timeline.yaml` 的 live 期。回顾前先跑一次 `python3 scripts/metrics_health.py`，它把超期未更新、越界未处理、本期不可解读的指标列出来。趋势直接从 YAML 读取，不需人眼 diff。

## 相关文档

- 数据模型、面板消费关系与边界失败模式：[diagnosis-observability.md](../mechanism/diagnosis-observability.md)
- 为什么源与生成物分开、条目计数为什么不写进案例：[ADR-0011](../adr/0011-diagnosis-observability-data-plane.md)
- 生成物为什么由主干重建：[ADR-0012](../adr/0012-generated-views-main-owned.md)
- 现场读数为什么是全量累计、条目快照为什么按部署全量覆盖：[ADR-0013](../adr/0013-field-metrics-reporting.md)
- 目录归属与多人协作：[git-workflow.md](git-workflow.md)
