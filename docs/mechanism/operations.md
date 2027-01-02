# 运行：节奏、预算与内容维护

日常整理内容时，系统在结束前记录遇到的问题；只有维护者希望了解全库情况时，才会主动发起全面检查。下文说明触发入口、运行模式与授权、每周动作、内容维护顺序、长期任务与工程形态。

本文面向负责跑一轮观测、排定每周任务、设定停止条件或维护流程的人，前置阅读为 [evolution-mechanism.md](evolution-mechanism.md) 与 [records.md](records.md)。判定规则见 [evaluation.md](evaluation.md)，groom 内部协议见 [agent-groom.md](agent-groom.md)。

## 1 解决什么问题

自演进会持续运行并修改自身流程，如果没有边界，既无法审计也停不下来。本文明确四类运行边界：触发入口、单轮目标与停止条件、预算分层，以及每周固定动作。

## 2 最小可执行模型

一条演进指令走完四步：

| 步骤 | 动作 | 承接位置 |
|---|---|---|
| 1 装载默认策略 | 自动带出信号观测、评测协议、授权分级、停止条件与预算分层 | 系统默认策略 |
| 2 确认目标 | 回显理解并澄清层级、数据前提与目标冲突，未确认不执行 | 会话入口 |
| 3 建立任务 | 定义目标、范围、预算与单轮循环（拉取、评测、沉淀、候选、实验、合入、报告） | `proposals/tasks/<TASK-ID>.yaml` |
| 4 记录并观测 | 内容流程收尾写执行记录；任务、卡片与指标按视图呈现 | [records.md](records.md) 与本文 §3.6 |

用户只需给出目标和边界，不需要把机制细节塞进提示词；把机制当成用户输入要求，会把系统复杂度转嫁给维护者。

## 3 完整机制

### 3.1 什么时候跑，谁发起

演进有三个入口，前两个自动伴随内容流程，深度体检必须由人发起：

| 入口 | 发起方 | 覆盖内容 |
|---|---|---|
| 内容流程收尾检查（`evolve-check`） | 系统自动 | 本次产生的新沉淀、未命中、重复动作与流程摩擦；只写信号，不产卡、不跑实验 |
| 例行维护收尾检查 | 系统自动 | 知识库覆盖缺口与结构健康 |
| 深度观测轮（`/self-evolve`） | 人显式发起 | 跨轮聚合、归因聚类、容量水位与候选排优；只归类候选，不自动跑实验 |

部署角色在 `sleuth.config.yaml` 的 `evolution.role` 声明，唯一读取端为 `scripts/evolve_mode.py`：`maintainer` 记录信号并按需进入实验或导入，不自动产 EV 卡；`signal-only` 只记信号、不跑实验（适合下游 fork，防止与上游卡号冲突）；`off` 只留跳过记录。

### 3.2 运行模式、授权与停止

会话启动时确认运行模式（缺省为 `default`）：

| 模式 | 语义 | 处理方式 | 人审时机 |
|---|---|---|---|
| `default` | 自动跑，关键改动攒批人审 | `auto` 仅在 `auto_merge.enabled=true` 时自动合入（当前为 `false`，按 `review` 批审）；`review` 与 `dual` 攒批 | 轮末或批边界提一个批 PR |
| `hands-off` | 信任范围内连续跑，完成后审 PR | 三个级别按预授权连续执行，事中不打断 | 目标完成或批边界提一个批 PR |

`hands-off` 必须显式指定并满足三条硬前提：每个行为改动有信号或实验证据（高风险另有授权卡）；每条改动独立提交且可逐条 revert；验证先于合入。

运行模式决定何时人审，授权级别（`auto`、`review`、`dual`）决定改动是否需要签字，人工介入等级（见 [evolution-mechanism.md](evolution-mechanism.md) §3.4）决定权限与审计频率，三者相互独立：

| 授权级别 | 适用范围 | 合入方式 | 升降级机制 |
|---|---|---|---|
| `auto` | 低风险、可逆、可机械验证 | 仅 `auto_merge.enabled=true` 时自动合入；当前关闭，按 `review` 批审 | 月度抽审发现 1 处错误即退回 `review` 并在季度自评复核 |
| `review` | 判断性、中风险 | 人审合入（单条约 30 秒） | 连续多轮回测通过且抽审零问题可申请降为 `auto`（可随时撤销） |
| `dual` | 高风险、结构性、不可逆 | 双签合入（改 active reference、triage 结构、skill 骨架、新 skill 立项） | 不自动降级 |

批边界满足任一条件即触发：单轮结束、卡数达上限（默认 10 张）或任务级批提交到达目标点（跨多轮批必须配卡数与时间双上限）。单轮会话固定六步：目标、装载策略、确认目标、计划、确认、执行与报告；运行状态保存在本地 `proposals/sessions/<SESSION-ID>.yaml`（不入 git），中断后可续跑未完成项。

满足以下任一停止条件即停并出报告：预算耗尽；`validated` 卡达标（默认 3 张）；连续多个候选被否决（默认 3 次，防低质信号空转）；本轮收敛无新候选；或人随时打断（优先级最高）。会话预算参考分层为观测 10%、起草 30%、实验 50%、报告 10%（按实测校准），卡级实际成本须回写 `actual_cost`。

候选积压以 `proposals/gates.yaml` 的 `backlog_over`（默认 20 张）为水位，读数为 `python3 scripts/ev_proposal.py --waterline`。超限时先跑 `python3 scripts/ev_proposal.py --mark-merged --from-prs` 补齐合入记录再看余量，仍超限则只记信号不产卡（分子统计统一由 `has_merge_pointer` 单点实现）。某范围连续两轮无新信号、无拒收、无存疑卡且达标时标记为 `steady` 并降频（默认停 4 轮，有新信号自动解除）。

### 3.3 每周流程

常规分工与时间预算如下：

| 角色 | 频率 | 动作与产出 |
|---|---|---|
| 工程师 | 每次诊断 | 诊断、应用建议并回报现场结果，产生本地轨迹与反馈 |
| 本地 agent | 每周或按需 | 回顾记录，产出脱敏现场读数、候选样本或候选提案 |
| 维护者 | 每周（读数与体检约 15 分钟） | 从新关闭 issue 补样、审候选队列、抽检答案、跑维护整理与快照 |
| 维护者 | 累计 3 条不同反馈失败 | 跑一轮归因、改动与对照评估，提批 PR 与报告 |
| 维护者 | 每月 / 每季度 | 每月跑一次外部回放；每季度自评信号质量、授权、产出质量、参数与流程 |

首次冷启动建样本约需 8–12 人时，稳态每周约 1–2 小时（单条诊断标注约 5–15 分钟，双标加 10–15 分钟）；若维护预算低于每周 1 小时，循环会停滞，建议不建。

维护者每周只看一个只读入口：`python3 scripts/evolve.py run`（或 `brief`，面板用 `--json`）。它汇总样本队列、结论、`evolution.policy` 与指标新鲜度（读 `metrics/gates.yaml` 的 `freshness`），输出按优先级排列的 `next_actions`、分层计数与缺口告警，绝不自动改库或合入：

```mermaid
flowchart TD
  A[self-evolve] --> B[evolve.py run / brief]
  B --> C{next_actions}
  C -->|候选或缺答案| D[sample set-answer → review]
  C -->|field 样本不足| E[sample ingest-issues 或 sample new]
  C -->|test 不足或失效| F[absorb → draw-test]
  C -->|无结论| G[replay → judge-stats]
  C -->|core 回归不足| H[补 core regression]
  G --> I{判定}
  I -->|accept| J[record → 常规批 PR]
  I -->|insufficient / reject| K[停止并补样或记证据不足]
  J --> L[人工 review 与合入]
  H --> B
```

常用运维与实验入口速查：

| 类别 | 入口命令 |
|---|---|
| 例行整理与读数 | `/knowledge-groom`；`metrics_snapshot.py --kind live`；`metrics_field.py --apply`；`evolution_health.py` |
| 批量导入与补样 | `/issue-ingest`；`/eval-ingest`（底层 `evolve.py sample ingest-issues` / `set-answer` / `review`） |
| 卡实测与健康检查 | `ev_measure.py <卡号> --run --record`；`evolve.py health --json`（`--check` 失败退出 1、损坏退出 2） |
| 轨迹归因与计划 | `evolve.py traces sync` / `traces status`（幂等状态在 `.s2-replay/evolve/trace-state.json`）；`evolve.py rsi plan` / `status` |
| 实验、搜索与用量 | `evolve.py experiment list/propose/records/request/flow/show/arms`；`evolve.py loop list/show/init/next/apply/result`；`pilot prepare/collect`；`candidate validate/apply/rollback/diff`；`knowledge-usage` / `source-usage` / `tool-usage` |

平时只跑新增样本，判定时才跑全量。缺数据时读数记 `unknown` 或 `unavailable`，绝不补零；新卡标 `validated` 前须先跑通 `ev_measure.py --run --record`。在线观测与离线判定的晋升边界见 [evaluation.md](evaluation.md) 第 2 节。

指标按决策问题分三层采集，答不出决策问题的指标不采。第一层看机制健康（采纳率、通过率、误报率、抽审发现率、回滚率）；第二层看知识质量（命中率、现场解决率、误诊率、路由准确率、覆盖缺口）；第三层看单次沉淀与组件质量（`validation_record`、现场解决计数、归因事件簇）。周预算耗尽时只完成当前项并如实记录未启动项，上游断流或无评审时如实停在记录步，不伪造运转。

### 3.4 采样与 issue 的三种用途

上游 issue 的 resolution 同时承担三种用途：作为内容验证反馈源（由 `scripts/settle_s2_feedback.py` 结算 `consistent` / `inconsistent`）、作为评测后的沉淀素材，以及用 open issue 作覆盖缺口弱信号（不参与对照评分）。

系统严格执行「先评测后沉淀」的三条隔离规则：

1. 新关闭 issue 先整体过 issue 回放校准（S2），此时库里尚未沉淀这批案例，分数才代表用旧知识解新题。
2. 结算时检查回放 issue 是否为该案例来源或已被案例正文引用（`#N`、`issues/N`、`pulls/N`），命中即标 `self_consistent`，不计入外部验证。
3. 小池阶段若确需混入已沉淀源，指标须显式标注「测试含已沉淀源」并降权。

校准集的 selection 与 test 分离待池规模达标后再启用（见 [evaluation.md](evaluation.md)）。

### 3.5 内容维护

内容维护涵盖过期重核、重复合并、容量拆退与退休，不产 EV 卡，走普通 PR。误诊归因事件写在诊断轨迹中，需要时用 `scripts/component_tally.py` 现聚合失败簇，不维护常驻表。

一次知识整理内部按固定顺序执行（前七步为常规整理主线，第 8 步随整理收尾上报现场读数；自无游标重构后，`trace_entry_activity.py --apply` 与兼容入口 `settle_trace_feedback.py --apply` 一次写齐同一份部署快照）：

| 步骤 | 动作 | 入口 |
|---|---|---|
| 1 处理 inbox | 分诊并将草稿升格为案例 | `knowledge-groom` 的 intake 步骤 |
| 2 结算现场回报 | 将有效反馈折算进部署快照，不改案例文件 | `scripts/trace_entry_activity.py --apply`（兼容 `scripts/settle_trace_feedback.py --apply`） |
| 2b 外部对照结算 | 将 issue 回放结果折算为外部验证记录 | `scripts/settle_s2_feedback.py --apply` |
| 3 汇总本机记录 | 按条目 id 折算触达与工具分布（与第 2 步同次写入） | `scripts/trace_entry_activity.py --apply` |
| 4 算分 | 结合冷启动先验与反馈计数计算排序分 | `scripts/score_entries.py` |
| 5 复审与退休 | 按坏结局计数与分数修订内容或退休 | `knowledge-groom` 的复审步骤 |
| 6 索引重建 | 合入后由主干 job 重建，PR 不提交生成物 | `scripts/rebuild_generated.py`、`scripts/index_read_cost.py` |
| 7 组装周期读数 | 周期节点组装时间线快照 | `scripts/metrics_snapshot.py --kind live` |
| 8 现场读数上报 | 整理收尾更新全量累计现场快照（本机状态在 `.local/field-state.json`） | `scripts/metrics_field.py --apply` |

「降置信」不是独立动作，低分由第 4 步自然算出，内容处置留在第 5 步。每次只处理有信号的条目，不每周重写全库。

### 3.6 长期任务与视图

长期任务将多轮会话串联为同一目标线，保存在本地 `proposals/tasks/<TASK-ID>.yaml`（含目标、范围、源配置、预算、停止条件与运行模式），状态取四值：`active`（运行中）、`paused`（预算用完或人中断）、`steady`（收敛降频）、`stopped`（人终止）。轮间按上一轮产出调度下一轮（新关闭 issue 触发评测沉淀、观察窗到期触发回测、指标漂移触发诊断候选）。

视图分四层：任务总览（`proposals/tasks/`）、会话直播、卡流转（`proposals/ideas/`）与指标视图。所有视图须明确标注「中心全量」或「本地视角」，禁止混用两类读数。

### 3.7 工程形态

仓库按四类载体严格分工，避免把确定性校验塞进提示词（设计原则二）：

| 层次 | 载体目录 | 职责 |
|---|---|---|
| 流程协议 | `skills/self-evolve/SKILL.md` | 单轮会话协议，由人显式触发，防止自发批量改库 |
| 确定性逻辑 | `scripts/` | 回放评测、结算、归因聚合、校验与执行日志，agent 只消费结构化输出 |
| 领域状态 | `proposals/` | 授权卡为受控资产，会话、任务、自评与实验记录为运行时文件 |
| 可视化 | `dsh-plugins/` | 任务总览、卡流转与指标展示 |

## 4 边界与失败模式

| 异常或边界情形 | 系统行为 |
|---|---|
| 预算耗尽或人中途打断 | 预算用尽完成当前项后转 `paused`；人打断立即停止、出中间报告并保留续跑状态 |
| 候选积压超水位 | 先回写合入点再算余量，仍超 `backlog_over` 则只记信号、不产卡 |
| 观察窗到期无反馈 | 标存疑并提醒人工补反馈或回滚（正式超时降级状态为待建项） |
| 数据前提不足或无 DSH 环境 | 先澄清基线与轮次；无 DSH 时任务文件配合手动或定时触发照常生效 |
| 并发写执行日志或日志缺失 | 写侧持 `flock`（无锁并发 16 写仅存 3 条）；缺失或空表正常退化 |
| 跨克隆或跨机 | 不聚合原文，仅通过 `metrics/field.d/` 与 `timeline` 交换聚合读数 |
| 判据越界或批上限触顶 | `proposals/gates.yaml` 越界将 `auto` 降为 `review`；批数或时间触顶提前提批 |
| 无 token 记账环境 | 使用估算值并显式标 `source: estimate` |
| 校准池过小或混入已沉淀源 | 降级单池运行；混入已沉淀源时指标显式标注并降权 |

## 5 现状与演进

### 5.1 已落地

- 三类入口：`skills/evolve-check/SKILL.md`、`skills/self-evolve/SKILL.md`、`skills/knowledge-groom/SKILL.md`；重型实验由维护者显式启动。
- 部署角色与水位治理：`sleuth.config.yaml` 的 `evolution.role`、`scripts/evolve_mode.py`、`scripts/ev_proposal.py --waterline` 与 `--mark-merged --from-prs`。
- 内容流程执行日志、聚合入 timeline，以及 `proposals/reviews/` 季度自评目录与规则。

### 5.2 目标态蓝图

以下设计待真实数据与触发条件出现后激活：会话协议预算试点与跨轮任务运行；`steady` 稳态降频与跨多轮攒批；策略记忆文件 `proposals/strategy-memory.yaml`；基于 `affected_paths` 的机械冲突检测；任务级可视化面板；回滚率与抽审发现率接入判据。

### 5.3 已否决

- **无人全自动**：`hands-off` 只省去事中打断，仍保留批 PR 人审、红线指标与逐条回滚。
- **把人当观测对象（KPI 采集）**：观测仅针对系统行为与产物，不采集个人绩效。
- **把机制写进用户指令或全量记录所有 skill 调用**：前者增加使用门槛，后者记录负担超过价值（诊断已有更全的 trace）。
- **靠无限扩池消化积压或提前造机制**：积压高应调低信号权重，未触发的能力只留设计不空建。

## 6 代码与文档入口

| 用途 | 入口 |
|---|---|
| 三类流程入口 | `skills/evolve-check/SKILL.md`、`skills/self-evolve/SKILL.md`、`skills/knowledge-groom/SKILL.md` |
| 角色、水位与实测 | `scripts/evolve_mode.py`、`scripts/ev_proposal.py`、`scripts/ev_measure.py` |
| 周读数与现场读数 | `scripts/metrics_snapshot.py`、`scripts/build_timeline.py`、`scripts/metrics_field.py`、`scripts/build_field.py` |
| 体检、日志与归因 | `scripts/evolution_health.py`、`proposals/gates.yaml`、`scripts/log_skill_exec.py`、`scripts/tail_exec_log.py`、`scripts/component_tally.py` |
| 状态目录与总表 | `proposals/sessions/`、`proposals/tasks/`、[status.md](status.md) |

## 7 外部参考

- [NanmiCoder/dsh-agent-teams](https://github.com/NanmiCoder/dsh-agent-teams)：多 agent 协作运行时与活动面板（数据源 `<workspace>/.agent-teams/<teamId>/`），仅覆盖协作执行直播，不包含卡状态机、指标与跨轮任务历史。
- [SkillOpt](https://github.com/microsoft/SkillOpt)：将优化对象从模型参数转为文本并累积跨轮经验；本仓未引入其运行时，仅在 `scripts/evolve/loops/skillopt.py` 借鉴了按批次微调文本的快更新机制，慢更新与 meta-skill 未实现。更多评估方法对比见 [evaluation.md](evaluation.md) 第 7 节。
