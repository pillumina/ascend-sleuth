# 记录与数据契约

遇到问题先记录线索（signal）；需要比较两种行为的效果时，再保存实验样本、执行过程与结论；只有高风险操作才另建授权卡（EV 卡），并由版本坐标保证每次实验可复现。常规程序修复和内容修订不需要凑齐这四类记录。

本文面向修改字段或 schema、编写写入脚本或核对数据是否入库的维护者，前置阅读为 [evolution-mechanism.md](evolution-mechanism.md) 与 [evaluation.md](evaluation.md)。运行节奏见 [operations.md](operations.md)，诊断侧指标字段见 [diagnosis-observability.md](diagnosis-observability.md)。

本文不写易过期的数量快照：卡片状态分布用 `python3 scripts/ev_measure.py --audit` 现算，知识库条数用 `python3 scripts/index_counts.py` 现算。

## 1 解决什么问题

行为质量改动要能事后复核，必须同时具备三样东西：说清改哪与成功标准的提案、锁定环境的版本坐标、以及只追加不篡改的判定记录。本文定义各记录的数据契约与存储归属，不重复评估判据（见 [evaluation.md](evaluation.md)）和运行节奏（见 [operations.md](operations.md)）。

## 2 最小可执行模型

按改动性质选用最小记录集合：

- **确定性缺陷**：最小回归测试加 PR，不产 EV 卡或实验记录。
- **内容缺口**：案例、词条或批量导入记录，走内容审核流。
- **行为质量改动**：signal → 实验提案 → 样本 → 执行 → 结论。
- **高风险授权**：轻量 EV 卡，记录授权、回滚与历史，不替代实验或 PR。

存储按「是否逐轮变化」二分：提案契约、结论与授权卡属于受控资产，随 PR 入 git；逐轮进度、token 账目与本地评估池属于运行时文件，留在本地。

## 3 完整机制

### 3.1 高风险 EV 授权卡

EV 卡只用于高风险授权与历史档案，写清改哪、风险、授权人与回滚方式，不承担普通行为改动的提案职责，也不混装 PR 或合入等 git 协作状态：

```yaml
id: EV-2026-XXX                 # 由 ev_proposal --new 分配
layer: L2                       # L1 知识内容 / L2 流程与 skill / L3 工作流与编排
title: triage 分支 vllm-ascend 启动参数族执行错率 0.6 → 修订该分支
status: in_experiment           # in_experiment / validated / rejected / superseded
authorization: review           # auto / review / dual
supersedes: []
created_at: 2026-09-01
source_signals: [{signal: component_error, evidence: "组件 triage 的 execution_error 归因 6 条", trajectory: ["traces/*.yaml#attribution"]}]
hypothesis: 修订该分支的症状匹配逻辑后，执行错率降至 0.3 以下
predicted_effect: {metric: 组件执行错率, from: 0.6, to: "<0.3", measure: {command: python3 scripts/eval_arena.py --gate, expect_exit: 0}}
validation: {method: golden_replay, success_criteria: golden 无回归且归因簇不再增长, rollback: revert}
actual_cost: null               # validated 后必填 {tokens, source}
decisions: []                   # 只追加：proposal / action / eval / decision
measure_evidence: []            # 只追加：ev_measure --run --record 实测结果
```

执行契约字段回答四个核心问题：改哪（`target_component`、`affected_paths`）、改前错在哪（`baseline_behavior` 含 1–3 个具体反例）、怎么改（`edit_semantics`、`hypothesis`）以及如何证伪与回退（`predicted_effect`、`predicted_effect.measure`、`validation`、`rollback`）。其中 `predicted_effect.measure` 必须给出可执行命令与期望（`expect_exit` 或 `expect_stdout`），确实不可度量时写明 `reason`，防止预测退化为散文、逼迫评审落入「橡皮图章」。

五条完整性规则：

1. 普通 signal 不产卡，行为质量改动走实验，仅高风险授权建卡。
2. 终态卡（`validated`、`rejected`、`superseded`）必须在 `decisions` 中记录对应结论与证据依据。
3. 标记 `validated` 后必须填写 `actual_cost` 以便审计。
4. 同一时刻每个 `target_component` 至多一张 `validated` 卡，新卡通过 `supersedes` 与 `superseded_by` 构成替换链。
5. 已有 `type: decision` 记录却仍停在 `in_experiment` 视为状态滞后，必须推进到终态。

必填字段与生效日常量以 `scripts/verify_proposals.py` 中的 `REQUIRED`、`TARGET_CUTOVER`、`MEASURE_CUTOVER`、`MEASURE_EVIDENCE_CUTOVER` 为唯一事实源；存量旧卡豁免，新卡实测证据缺口由 `verify_proposals.py --check` 报出，预测口径缺口由 `ev_measure.py --audit` 报出。卡入 git 时只留聚合值与脱敏引用，原始现场文件留在本地 `traces/evidence/`。

### 3.2 样本

样本以三个正交字段刻画：`object_type`（`diagnosis`、`case`、`reference`、`trace`）、`origin`（静态 `core` / 动态 `field`）与 `purpose`（六类用途见 [evaluation.md](evaluation.md) §3.1）：

```yaml
sample:
  id: VLLM-ASC-14871
  status: candidate             # candidate / active / retired / rejected
  object_type: diagnosis
  origin: field                 # core / field
  purpose: evaluation           # evaluation / feedback / test / regression / cross / scale
  source: https://github.com/vllm-project/vllm-ascend/issues/14871
  input: {symptoms: "..."}
  expected: {namespace: inference/vllm-ascend, category: interrupt}
  expected_kind: resolution     # resolution / assertion / rubric
  rubric: null
  non_diagnostic: false
  limits: null                  # 仅 scale 用：max_tokens / max_calls
```

状态与层级流转受严格约束：`candidate` 审核不过转终态 `rejected`（不复活），通过转 `active`（`field`）；稳定覆盖后经 `sample promote` 从 `field` 升格 `core`；失效后转 `retired`，复活必须先回 `candidate` 重审。禁止候选直入 `core`、`core` 退回 `field` 或 `active` 直标 `rejected`。任一状态、层级或用途变化均记录时间、原因与操作人，并令旧结论作废。候选与 `field` 样本留在本地，`core` 样本入 `eval/samples/`，未脱敏客户数据严禁升 `core`。

### 3.3 执行与结论

执行（`Run`）与结论（`Conclusion`）均采用只追加记录，不就地改写；需改判时重跑并追加新结论，旧结论标明作废原因：

```yaml
run:
  sample: VLLM-ASC-14871
  versions: {protocol: p1, policy: policy-3, base_kb: 9f2c1a, candidate_kb: 9f2c1a, candidate: C-14871-001, model: deepseek-flash, algorithm: baseline, algorithm_version: manual, budget: {}, seed: 0}
  metrics: {routing: true, case_hit: false, root_cause: null, fix: null, safety: pass}
  cost:
    source: provider_billed     # provider_billed / normalized / estimate
    cache_accounting: reliable  # reliable / unreliable / unknown
    tokens: {uncached: 209617, cache_read: 27300000, cache_write: 0, out: 111653, billed: 27387126}
    calls: {knowledge: 3, source: 2, web: 0, command: 4}
    tool_ms: {total: 94000, pending: 0}
    rounds: null
  harness_session: null         # 回放必须补齐，否则成本无法关联样本
  trace_ref: traces/2026-11-17-....yaml
```

版本坐标须带 `algorithm` 与 `algorithm_version`（手工基线填 `baseline` 与 `manual`），缺值的指标或成本一律写 `null` 不补 `0` 或 `false`。结论记录结构如下（判定公式见 [evaluation.md](evaluation.md) §3.4）：

```yaml
conclusion:
  decision: insufficient        # accept / insufficient / reject / unknown
  metrics: {routing: 0.9, case_hit: 0.6, root_cause: null, fix: null, safety: pass}
  cost: {tokens: 18342, calls: 12, ms: 94000, baseline_tokens: 20000}
  reason: "b=2, c=0, p=0.25 > alpha_eff=0.10"
  versions: {...}
  pool_hash: 5c1d2e
  reuse_index: 0
  alpha_eff: 0.10
```

搜索循环内部的接受与拒绝写入决策日志（字段含 `run`、`loop`、`kind`、`step`、`candidate`、`parent`、`score`、`baseline`、`accepted`、`reason`），仅用于复盘与展示，不替代正式 `Conclusion`。

### 3.4 版本

执行与结论共享六个版本坐标，缺一不可：

| 坐标 | 字段 | 口径 |
|---|---|---|
| 评估协议 | `protocol` | 样本分层、答案可见性与结论定义；协议升级后旧结论不可直接比较 |
| 可调策略 | `policy` | 主指标、阈值、样本量与成本预算（`sleuth.config.yaml` 的 `evolution.policy` 哈希） |
| 基线知识库 | `base_kb` | 改动前 `knowledge/` 内容哈希（`python3 scripts/kb_rev.py --content`） |
| 候选知识库 | `candidate_kb` | 候选 worktree 内容哈希；含未提交补丁时带 `+patch:<补丁哈希>`，失效记 `unknown` |
| 候选改动 | `candidate` | 候选标识；隔离 worktree 内的差异由补丁哈希锚定 |
| 模型 | `model` | provider、模型名与思考等级；取不到记 `unknown` |

配对判定时 `protocol`、`policy`、`base_kb` 与 `model` 必须一致，候选与基线的知识差异必须等于候选补丁。改协议须评审并升版本号，改策略须通过配置加载校验并刷新策略哈希。

### 3.5 存储与写入规则

各类数据的存储位置、入库归属与写入方分工如下：

| 数据 | 路径 | 进 git | 写入方 |
|---|---|---|---|
| 高风险授权卡 | `proposals/ideas/<EV-YYYY-NNN>.yaml` | 是 | agent，随 PR |
| `core` 样本 | `eval/samples/` | 是 | 维护者，随 PR |
| 候选与 `field` 样本 | 本地运行目录（gitignored） | 否 | `evolve.py sample` |
| 评估池与影响记录 | `.s2-replay/arena/pool-*.yaml`、`impact.yaml` | 否 | `eval_arena.py` |
| 内容流程执行日志 | `metrics/skill-exec-log.yaml` | 否 | `log_skill_exec.py` |
| 实验执行与结论 | `.s2-replay/evolve/runs.jsonl`、`conclusions.jsonl`、`rsi-events.jsonl` | 否 | `evolve.py` |
| 搜索循环决策日志 | `<state>.decisions.jsonl` 或 spec 指定路径 | 否 | `loop` / `experiment arms` |
| 条目活动与周期源 | `metrics/entry-activity.d/deploy-<部署>.yaml`、`metrics/timeline.d/<期号>.yaml` | 是 | 汇总与快照脚本 |
| 指标生成物 | `metrics/entry-activity/<部署>.yaml`、`metrics/timeline.yaml`、`metrics/field.yaml` | 是（不手改） | 主干 job 或本地重建 |
| 会话、任务、自评与实验 | `proposals/{sessions,tasks,reviews,experiments}/` | 否 | 会话脚本或人工 |
| 诊断 trace | `traces/<session_id>.yaml`（同一克隆的主检出，所有 worktree 共写） | 否 | `trace_begin.py` 建 header、`trace_event.py` 追加事件与运行期字段、`trace_transition.py` 管状态轴与内容轴 |

写入遵守三条纪律：

1. **追加与覆盖按族分离**：结论、决策与周期源只追加不回改；条目活动现役源为按部署覆盖式快照 `deploy-<部署>.yaml`（不配 `merge=union`），仅历史周文件 `20[0-9][0-9]-W*.yaml` 保留单行自包含 `merge=union`。
2. **本机共享文件加锁**：同一克隆内的共享运行文件写侧必须持 `flock`（无锁并发实测 16 次写入仅存 3 条），路径统一用 `python3 scripts/shared_dir.py <名字>` 解析到主检出。
3. **跨部署分账不混算**：跨机效果比率走 `metrics/field.d/` 上报（见 [diagnosis-observability.md](diagnosis-observability.md) §3.3），`metrics/timeline.d/` 按部署独立。部署标识按五级优先级解析：`ASCEND_SLEUTH_DEPLOYMENT` → `~/.config/ascend-sleuth/deployment-id`（首次写入生成）→ `sleuth.config.yaml` 的 `deployment.name` → 旧版只读 `.local/deployment-id`（自动迁移）→ 主工作目录名；同一克隆下所有 worktree 共享同一标识。

### 3.6 记录之间的接口

记录流转遵循单向数据流：提案声明预期 → 样本供输入 → 执行产指标与成本 → 结论比两侧 → 影响记录存档。权限在接口层强制隔离：执行器不可见评估集答案，评分器与评估器可见答案，归因与起草仅见反馈集；四类错误（数据缺失、版本不一致、评审不可用、格式错误）统一映射为 `unknown`，不吞异常也不补零。

代码中已固化为可替换协议端口的有三处：

- **存储端口 `Backend`**（`scripts/evolve/store/ports.py`）：含本地文件与内存实现，`RSIStore` 仅依赖该端口。
- **轨迹源 `TraceSource`**（`scripts/evolve/trace_source.py`）：注入 `trace_attribution.sync`。
- **Issue 源 `IssueSource`**（`scripts/evolve/sources/base.py`）：经 `sources/registry.py` 注册，含 GitHub 与本地实现。

其余环节采用模块函数与 CLI 契约（`trace_attribution.py`、`proposal_engine.py`、`decision.py`），适配器层 `scripts/evolve/adapters/` 只对旧脚本做薄封装。

### 3.7 内容流程的执行记录

内容技能（`issue-ingest`、`to-postmortem`、`to-reference`、`knowledge-groom`）在收尾检查前记一条执行记录，`evolve-check` 自身也记一条（含无信号情形，以区分「跑过无信号」与「未运行」）；`diagnose` 已有更全的 trace，不重复记录。

记录包含调用信息、产出与状态流转、关键决策依据及成本（无记账环境标 `source: estimate`），仅记录流程与产物 id，不涉及个人。文件在主检出 `metrics/skill-exec-log.yaml`，由 `scripts/log_skill_exec.py` 写、`scripts/verify_exec_log.py` 验、`scripts/tail_exec_log.py` 读（缺失或空表正常退化退出 0）。周期快照通过 `tail_exec_log.py --summary` 将 `content_flow_runs`、`evolve_check_runs`、`evolve_check_no_signal` 聚合写入当期 `timeline.d/`。

### 3.8 诊断 trace 的派生字段与评估记录

诊断 trace 是 `diagnose` 的过程记录，也是误诊归因与回放的数据源；agent 侧的写法见 `skills/diagnose/references/diagnosis-trace.md`，本节只给维护者要知道的字段口径。顶层字段清单以 `diagnosis_state.yaml.example` 为准，`scripts/verify_trace_status.py --all` 按它判未登记字段。

**建单时写定的派生字段**（`trace_begin.py` 填，之后不改）：

- `origin`：`diagnose`（实时 `/diagnose`）或 `retrospective`（事后按多轮对话整理）。缺省与词表外的值按 `diagnose` 处理，不放宽实时单的收尾门禁；`retrospective` 单不进诊断过程指标，收尾只查 `stop_reason`，不要求过程事件，也不为过校验补写没发生过的 `triage` / `hit` / `miss`。
- `harness_session`：harness 侧会话号（DSH 的 `$DSH_SESSION_ID`），与诊断自起的 `session_id` 是两套号。面板按它把 trace 挂到会话行，收尾按它去会话日志取逐次工具调用与 token；取不到留空，不猜，猜的号会把账单挂到别的会话。漏写用 `scripts/link_harness_sessions.py` 补。
- `kb_rev` 与 `kb_rev_dirty`：建单时检出的 HEAD 短 sha，即这一单实际读的那份 `knowledge/` 的版本坐标；工作区有未提交的已跟踪改动时 `kb_rev_dirty: true`，sha 单独指认不了脏工作区里的规则。拿不到 git 写 `unknown`。跨机接手用它比对知识库版本，事后归因用它回答「当时库里有什么」。
- `kb_remote` / `kb_remote_rev` / `kb_behind` / `kb_sync` / `kb_sync_reason` / `kb_merge`：建单时同步一次知识库的结果（fetch 成功与否、合没合、差多少）。它们记同步动作，不替代 `kb_rev`。

**零执行评估所需的三项记录**：换一种探索策略在这段历史上重放时，要靠这三项还原当时的决策点。都可选，旧 trace 没写按「未记录」统计，不回填。

- 顶层 `stop_reason`：这一单为什么停，取值在 `trace-status.yaml` 的 `stop_reasons`；进终态时缺它会被收尾门禁拒绝。
- 事件的 `parallel_group`：同一次并行展开的几个动作共用一个短名，串行展开不写。
- 事件的 `considered_candidates`：筛选时看过的候选全集，含没取全文的；`candidates` 只写实际取全文的，必须是前者的子集。

三项的字段违规由 `scripts/trace_metrics.py` 报出（停止原因不在词表、并发标记不是非空字符串、候选全集不是 id 列表、取全文候选不在全集里），先给总处数再列前 5 条。两个事件级字段在 `trace_event.py append` 写入时按同一口径校验。

**成本窗口的关联键**：事件级 `ts`（epoch 毫秒）与顶层 `ended_at` 不把耗时或 token 写进轨迹（那条已否决，见 [ADR-0011](../adr/0011-diagnosis-observability-data-plane.md)），只做关联键。收尾脚本按相邻两个带 `ts` 的步边界，把会话账单里的工具调用与 token 折进诊断步，每一步至少一个事件带 `ts` 才切得出窗口；单次总耗时按 `created_at` → `ended_at` 切，缺 `ended_at` 时退到 `updated_at` 并标 `window_truncated`。`trace_event.py append` 自动填 `ts`；`ended_at` 仍由收尾时手写或 `set --set-json` 给。

## 4 边界与失败模式

| 异常情形 | 系统行为 |
|---|---|
| 候选缺来源、缺 `expected` 或 rubric | 退回并记终态 |
| 候选直入 `core` 或 `core` 退回 `field` | 拒绝操作 |
| 样本答案中途入库或测试集被篡改 | 转回归并作废旧结论；测试集整套重设重跑 |
| 缺关键字段、版本不一致或工作区不干净 | 不出判定，分别记 `unknown` 或 `dirty` |
| 成本或指标缺值 | 记 `null`，绝不补 `0` 或 `false` |
| 多进程写共享日志、答案泄漏或含客户原文 | `flock` 串行写；泄漏样本移出池作废；客户原文拒绝入库并脱敏 |
| 卡缺终态或终态缺判断记录 | `verify_proposals.py` 报审计缺口 |
| 跨机分享证据或日志缺失 | 证据降级摘要并标缺项；执行日志缺失按正常退化退出 0 |

## 5 现状与演进

### 5.1 已落地

- **卡校验与实测门**：`scripts/verify_proposals.py --check`（CI `proposal-audit`）、三道生效日检查、`ev_measure.py --run --record`、`measure_evidence` 与替换链；`runnable_never_measured` 取卡内证据与 `metrics/ev-measure-log.yaml` 并集，新克隆不误报。
- **数据契约与适配器层**：`scripts/evolve/` 下的契约、样本、记录、策略、统计、判定、`RSIStore` 与 `adapters/` 薄壳、`eval/samples/` 目录及对应 CLI 子命令。
- **指标与日志链路**：`scripts/verify_metrics.py --check`、内容流程执行日志与 timeline 聚合，以及按部署覆盖式条目快照（见 [diagnosis-observability.md](diagnosis-observability.md)）。

### 5.2 目标态蓝图

- `case`、`reference`、`trace` 三类非诊断对象的自动评分器（当前 `object_types.py` 仅含描述表）。
- 历史样本统一迁入样本队列（现有样本仍分散在 `eval/issue-replay/`、`eval/golden/` 与池文件中）。
- 观察窗超时正式降级状态（`unconfirmed_valid`、`unconfirmed`、`rolled_back`，待现场反馈持续断供两期以上再建）与候选过期阈值校准。
- 内容流程执行日志的跨克隆服务化（当前为单克隆共享文件）。

### 5.3 已否决

- **在 EV 卡里混装 git 协作状态**：批提交与合入属流程层，进卡词表会污染状态机。
- **保留 `candidate` 卡待办态与旧 `estimated_cost`**：前者与「建卡即执行」冲突，后者已由 `actual_cost` 取代。
- **全量记录每次 skill 调用或把统计写回案例文件**：前者噪音大、后者引发高频合并冲突（计数归 `metrics/`、排序分归索引生成物）。
- **过早引入依赖现场通道的预测字段或把结论写进周文件**：结论按次记录，周期文件只记趋势，粒度不同。

## 6 代码与文档入口

| 用途 | 入口 |
|---|---|
| 卡 schema、水位与实测 | `scripts/verify_proposals.py`、`examples/sample-idea.yaml`、`scripts/ev_proposal.py`、`scripts/ev_measure.py`、`scripts/ev_board_data.py` |
| 执行日志与共享路径 | `scripts/log_skill_exec.py`、`scripts/verify_exec_log.py`、`scripts/tail_exec_log.py`、`scripts/exec_log_path.py`、`scripts/shared_dir.py` |
| 诊断 trace 写入口与校验 | `scripts/trace_begin.py`、`scripts/trace_event.py`（`schema` 子命令给字段与枚举）、`scripts/trace_transition.py`、`scripts/verify_trace_status.py` |
| 指标与条目快照 | `scripts/metrics_snapshot.py`、`scripts/build_timeline.py`、`scripts/verify_metrics.py`、`scripts/trace_entry_activity.py`、`scripts/build_entry_activity.py`、`scripts/verify_entry_activity.py`、`scripts/settle_trace_feedback.py`、`scripts/settle_s2_feedback.py` |
| 样本、执行与结论 | `scripts/evolve.py`、`scripts/evolve/`、`.s2-replay/evolve/`、`sleuth.config.yaml`（`evolution.policy`）、[evaluation.md](evaluation.md) |
| 总表入口 | [status.md](status.md) |

## 7 外部参考

无。数据契约属于本仓内部约定；评估实践与编排载体对照分别见 [evaluation.md](evaluation.md) 第 7 节与 [operations.md](operations.md) 第 7 节。
