# 评估：对象、评估集与判定

改动后多命中了几道题，还是恰好换了一批更简单的问题？要判断诊断、案例沉淀或方法提炼是否真正改善，必须在同一批样本上对照改前与改后，并保留可复跑的比较命令。

报告用实际实验条件标明各组，写清样本数及改善与退步各自落在哪些问题上；编号与分组映射留在原始记录中，标题、图表与正文直接写具体改动。缺少同批样本对照时，明确说明现有读数能证明什么、还不能证明什么。

本文面向调整判据、扩充样本、修改评分标准或追溯一次判定过程的维护者，前置阅读为 [evolution-mechanism.md](evolution-mechanism.md) 与 [records.md](records.md)。运行节奏见 [operations.md](operations.md)，诊断侧指标字段见 [diagnosis-observability.md](diagnosis-observability.md)。

本文不写易过期的数量快照：样本数与已评分数用 `python3 scripts/eval_arena.py --stats` 现算，issue 回放校准集分布直接读 `eval/issue-replay/vllm-ascend.yaml`。

## 评测面全景：四层与原料链

仓库评测资产按验证时机与判定方式分为四层，完整目录与 CI 门禁清单统一维护在 [eval/README.md](../../eval/README.md)，本文聚焦判定协议、评估台与实验编排：

| 层级 | 回答什么问题 | 核心目录与入口 | 是否门禁 |
|---|---|---|---|
| L1 防掉点回归 | 改 skill 或知识后，原本答对的题是否退步 | `eval/golden/`、`eval/holdout.yaml`、`eval/flow/`、`eval/ask/`（操作见 [eval.md](../guide/eval.md)） | 是（封存集校验 `holdout-integrity` 进 CI；golden 回放本地跑） |
| L2A 自演进判定池 | 真实回流样本能否支撑接受或拒绝改动 | `eval/samples/`、`eval/issue-replay/`、`scripts/eval_arena.py`、`scripts/evolve/` | 否（由准入规则把关） |
| L2B 综合能力基准 | 黑盒运行完整诊断，按多维度与一票否决打分 | `eval/bench/`（`inference-v1`、`expert-qa-v1`、`pr-lookup-v1`、`field-scene-v1`）、`scripts/eval_bench/run_task.py` | 否（实验态，数据集校验进 CI） |
| L3 误差与效率归因源 | 错在哪一步、消耗多少 token 与时间 | `traces/`、`metrics/entry-activity/`、`eval/scorecard.yaml` | 否（事后归因） |

真实故障进入评测的原料链固定为「现场脱敏打包 → 机检与人审 → 提炼样本」：离线现场包遵循 [raw-case-bundle.md](../spec/raw-case-bundle.md)（RawCaseBundle v1），经 `scripts/validate_raw_bundle.py` 与人工复核后才转入样本池。历史交互集 `eval/interaction/` 已冻结扩容，多轮现场诊断题改归 `eval/bench/field-scene-v1/`（见 [interaction-replay.md](interaction-replay.md)）。

## 1 解决什么问题

评估最容易被两类做法带偏：拿同一批样本边改边判，导致丧失独立性；在同一小池上反复用点估计涨跌做接受决定，导致假接受累积。

本设计用四条机制拦截这两类偏差：

1. **按用途分层并隔离答案**：起草与归因阶段隐藏评估集答案，测试集只在终判时使用。
2. **配对检验与复用折减**：只在同一批样本上比较方向不一致的对子，并随池复用次数收紧显著性门槛。
3. **质量与成本分账**：成本单独作为预算或效率路径参与判定，不与质量揉成单一加权总分。
4. **全量版本绑定**：每次执行与结论都记录协议、策略、知识库与模型版本，跨版本不混算。

评估明确不替代现场验证：修复方案在客户环境是否真正生效，只能由工程师回访确认。

## 2 最小模型与在线离线边界

一次离线评估由四个最小构件组成：**样本**（带对象类型、来源维护层级 `core`/`field`、用途与答案）、**执行**（在固定版本坐标下产出指标、成本与轨迹）、**结论**（`accept`、`insufficient`、`reject`、`unknown`）与**版本坐标**。在评估台 `scripts/eval_arena.py` 中，最小命令链只有三条：`--build-pool` 派生池、`--stats` 计算读数与判决向量、`--gate` 执行配对比较并写入影响记录。

在线观测与离线判定严格隔离：

| 维度 | 在线观测（现场） | 离线评估（固定池） |
|---|---|---|
| 数据源 | 本地 `traces/`、现场反馈、`entry-activity`、`timeline` | `eval/samples/`、field 候选、`eval/issue-replay/`、`golden`、`holdout` |
| 触发方式 | 日常诊断与内容流程自动产生 | 维护者主动运行实验、回放或基准套件 |
| 真值条件 | 多数缺真值，仅靠现场回访 | 必须有明确 `expected` 或人工 rubric |
| 合法结论 | 只产出信号、读数与补样候选，不判 `accept` | 产出四态 `conclusion`；测试集仅用于终判 |
| 入口 | `diagnose`、`evolve-check`、`self-evolve` 归类 | `experiment flow`、`pilot`、`stage`、`eval_arena`、`s2_replay`、`eval_bench` |

```mermaid
flowchart LR
  subgraph ONLINE["在线：现场"]
    DX["诊断与内容流程"] --> TR["本地 trace"]
    TR --> FB["现场反馈与活动统计"]
    FB --> SE["self-evolve 归类与信号"]
  end
  subgraph OFFLINE["离线：判定"]
    ISS["issue / eval-ingest"] --> CAND["候选样本"]
    CAND --> REV{"维护者复核"}
    REV --> POOL["field / core 评估池"]
    POOL --> EXP["experiment / replay / stage"]
    EXP --> CONC["conclusion"]
  end
  SE -->|"候选与信号"| CAND
  TR -->|"sample new --from trace"| CAND
  CONC --> PR["PR 审核"]
  ONLINE -.->|"只晋升脱敏派生样本，不搬原始 trace"| OFFLINE
```

两条硬边界不可逾越：在线侧只产信号与候选，绝不直接产出 `conclusion`；`self-evolve` 负责跨轮归类与排优，不是离线判定入口。当前有意不自动把本地 trace 晋升为共享样本，必须经人工脱敏、补答案并复核后入池。本地 `.s2-replay/` 中的结论在 PR 内不可见，合入前需绑定到 EV 卡或另行导出摘要。

## 3 完整机制

### 3.1 评估对象与集合分层

样本按「对象类型 × 用途」正交管理。对象类型决定评分器，用途决定答案可见性与能否决策合入：

| 对象类型 | 评估内容 | 主指标与评分方式 | 判定方式 |
|---|---|---|---|
| `diagnosis` | 历史 issue 或现场回放 | 命中或根因（二选一为主指标），修复与安全作硬约束 | 自动加人工，配对检验 |
| `case` | 知识案例沉淀 | 来源、完整、具体、去重、可检索（0–2 分 rubric） | 双标裁决，rubric 差值 |
| `reference` | 先验词条 | 事实、来源、范围、可复用、不过度概括（0–2 分 rubric） | 双标裁决，rubric 差值 |
| `trace` | 诊断工作轨迹 | 证据链、步骤、工具使用、追问纠偏（0–2 分 rubric，成本另记） | 人工 rubric 加自动计数 |

按用途划分六类集合：

| 集合 | 用途 | 答案可见性 | 能否决定合入 | 刷新方式 |
|---|---|---|---|---|
| 评估集 | 基线与候选对比 | 对起草与归因隐藏 | 能 | 吸收后转回归 |
| 反馈集 | 归因与起草改动 | 对归因与起草开放 | 不能 | 随新 issue 增长 |
| 测试集 | 最终判定 | 仅终判时可读 | 能，但不参与调参 | 从 core 评估集按哈希抽 4 条固定 |
| 回归集 | 防止既有能力退步 | 用于校验 | 不能，但必须全过 | 吸收样本与构造样例 |
| 交叉验证集 | 同签名、非来源 issue | 仅验证知识外部命中 | 不能 | 按签名补充 |
| 规模集 | 大日志场景预算 | 仅判成本 | 只判成本 | 按来源补充 |

已沉淀进知识库的源 issue 重放只算自洽读数，不计入外部验证。维护层级分为 `core`（公开 issue 与构造样例，测试集固定 4 条，配置在 `eval/test-stage.yaml`）与 `field`（内部 issue 与本地 trace，每周补样），判定时分开汇报、不混算。

子类型 `stratum` 来自样本的 `expected.namespace/category`（如 `inference/vllm-ascend/interrupt`），可选附 `fault_class`（`hardware`/`software`/`coupled`/`unknown`），在维护者补齐 `expected` 后才产生，不以原始 issue 标签作真值。

### 3.2 样本来源、入池与执行入口

无来源对象不入池。候选统一通过 `python3 scripts/evolve.py sample` 子命令生成、查重与流转，四种触发点（诊断结束、案例沉淀、issue 关闭导入、整理改案）共用同一管线：

- **上游 issue 导入**：走 `/eval-ingest` 或 `python3 scripts/evolve.py sample ingest-issues --repo <owner/repo> --labels triaged --min-comments 3 --limit 20 --state ingest-state.json --dry-run`。先经 `fetch_issues.py` 与 `issue_filter.py` 拉元数据并硬过滤，再单条取首帖正文（少于 20 字跳过，评论与结论不进输入）；新源通过 `IssueSource` 协议接入（现有 `github` 与 `local`）。
- **已收尾案例回流**：走过诊断的用 `sample new --from trace --trace <path>`；未走诊断的先经 `to-postmortem` 再用 `sample new --from postmortem --case <path>`。
- **状态与去重**：样本生命周期状态为 `candidate`、`active`、`retired`、`rejected`；入池前完整性检查的结论涵盖 `ready`、`needs_answer`、`needs_sanitize`、`needs_source`、`non_diagnostic`、`duplicate`、`absorbed`、`stale`。去重同时检查本地队列、`eval/issue-replay/`、`eval/holdout.yaml` 与 `knowledge/`（按来源 issue 号）；`eval/holdout.yaml` 隔离为硬检查，命中即拒。
- **共享隔离与复核**：候选与 `field` 样本留在本地运行目录不入公开仓；`core` 样本用 `sample export-core --id <id>` 写入 `eval/samples/` 并走 PR。入池前维护者按固定六项清单复核（来源可追、已脱敏、`expected` 或 rubric 完整、对象类型与层级正确、无重复、未吸收），任一不过退回。诊断样本由 agent 预标、维护者按每周新增的 20% 或至少 2 条抽检；`case`/`reference` 先 10–20 条双标再定阈值，`trace` 先全审 10 条再抽检。

执行方式分两种环境：会话内（DSH Desktop）由 subagent 直接写 trace 并走 `judge.subagent`，免额外认证；外部进程（终端、CI 或无人值守）通过 `experiment flow --runner-command`、`stage run` 与参考适配器 `python3 scripts/agent_adapter.py --agent dsh` 执行（`dsh` 分支检查 `DEEPSEEK_API_KEY` 或 `SLEUTH_DSH_ALLOW_STORED=1`，`judge_adapter.py` 认证错误包为 `JudgeError`）。`stage run` 仅支持外部命令且需显式传 `--output` 与 JSON 数组 `--command`。

### 3.3 规模下限与刷新规则

对于 `diagnosis` 的二元主指标，评估池规模由需要支撑的判定轮数 $K$ 反推：终判测试集至少 4 条，第 $k$ 轮复用所需最少独家命中数为 $b^*(k)$：

$$
N_{\text{pool}} = 4 + \sum_{k=0}^{K-1} b^*(k)
$$

$$
b^*(k) = \min\{b : 2^{-b} \le \alpha / (k + 1)\}
$$

取 $\alpha = 0.10$ 且对手独家命中 $c = 0$ 时，$b^*(k)$ 依次为 4、5、5、6、6。因此 $K=2$ 对应总判定下限 13 条（仅够流程冒烟，不能标 validated），$K=5$ 对应 30 条。配对检验的有效样本数是目标失败族内结果不一致的对数，重复运行与增加指标都不增加独立样本；按 80% 统计功效估算，目标失败族宽效果约需 56 条，窄效果约需 145 条。

`case`、`reference` 与 `trace` 不套用该公式，先做 10 条双标，待评审一致率达到 0.7 后再扩至 20 条。刷新遵守五条规则：答案入库即转回归；判定前必须重算吸收状态；测试集划出后固定，仅池内容变化时重划；封存对照集只整套替换；`field` 最小评估样本数配置在 `sleuth.config.yaml` 的 `evolution.policy.samples`。

### 3.4 评分与配对判定

三类非诊断对象采用 0–2 分人工 rubric（任一维度 0 分即退回，总分阈值读 `sleuth.config.yaml` 的 `evolution.policy`）；诊断对象另设路由、命中、根因、修复、安全、成本、追问负担与覆盖八个维度。每次实验事前只定一个主指标，其余指标分列为约束指标、硬约束（安全、修复、回归、测试集）或次要读数。

对二元主指标，记候选独家命中 $b$ 条、基线独家命中 $c$ 条，按精确二项配对检验与复用折减判定：

$$
p = \Pr\left[\mathrm{Bin}(b+c, 0.5) \ge b\right], \qquad
\alpha_{\text{eff}} = \frac{\alpha}{k+1}
$$

记主指标差值 $\Delta Q$（越高越好）、主成本比值 $C = \text{cost}_c / \text{cost}_b$、成本容忍上限 $B$ 与显著降本阈值 $\epsilon$。再记非劣容差 $\delta$（默认 0，安全与修复不可放宽）、全部硬约束通过为 $G$，则接受条件为：

$$
\text{accept} \iff G \land
\left[
(\Delta Q > 0 \text{ 且达证据门槛} \land C \le 1+B)
\lor
(\Delta Q \ge -\delta \land C \le 1-\epsilon)
\right]
$$

成本缺失（`null`）时，质量提升路径跳过成本项，纯降本路径不成立；主指标退步时无论省多少成本一律拒绝。结论取四值：

| 结论 | 判定条件 | 后续动作 |
|---|---|---|
| `accept` | 满足质量提升或非劣降本任一路径且 $G$ 全过 | 合入或进入高风险人工审批 |
| `insufficient` | 主指标未退步但证据不足，或成本缺失无法判降本 | 补样、扩池、重跑；可回退时暂留 |
| `reject` | 主指标退步、硬约束失败，或成本超预算且质量无提升 | 回滚或关闭 |
| `unknown` | 数据缺口、版本不一致或评审不可用 | 记待办，绝不猜测 |

缺数据不判失败，但也绝不能借 `--exploratory` 将低样本结果抬升为 `accept`。直接运行二元配对判定可用 `python3 scripts/evolve.py judge --b <b> --c <c> --n <n> [--record]`；评委自身须经 `python3 scripts/evolve.py judge-calibration --a A.json --b B.json` 校准（默认原始一致率不低于 0.8 且 Cohen's $\kappa$ 不低于 0.6），未过校准的评委只能提名，不能支撑 `accept`。

### 3.5 成本与版本坐标

成本是次要向量，至少记录 tokens（分 `uncached`、`cache_read`、`cache_write`、`out`、`billed`）、分类工具调用、工具耗时、交互轮次、纠偏次数、墙钟与人工时间，并按常规、大日志与跨机场景切片。另记 `cost_source`（`provider`/`normalized`/`estimate`）与 `cache_accounting`（`reliable`/`unreliable`/`unknown`）：缓存计数不可信时停用 `billed` 判定，改用 `uncached + out` 归一化；两项均不可信时改用轮次、工具调用或耗时。token 差小于 20% 记噪声，工具调用与轮次至少相差 1 且配对数不少于 10 才判。现场诊断成本只作观测，不能替代离线回放成本。

每次执行与结论都绑定六个版本坐标（协议、策略、基线知识库、候选知识库、候选改动、模型，字段口径见 [records.md](records.md) §3.4）；候选知识库与基线差异必须等于候选补丁。

### 3.6 评估台（`scripts/eval_arena.py`）

评估台专用于检索与路由层（`triage-tree`、`quickly_check`、案例排序）的离线对照：

1. **机械建池与动态防陈旧**：`scripts/issue_replay_calibration.py` 先从已关闭且 `state_reason=completed` 的实体缺陷生成校准集；`--build-pool` 再按 `split` 与 `--only-scored` 读取 `eval/issue-replay/`，依据 `knowledge/` 下是否存在 `VLLM-ASC-<issue>.yaml` 拆为判定池 `pool-val.yaml`（未吸收）与回归池 `pool-val-absorbed.yaml`。每条池只对本池样本行计算 `absorption_rev`（sha256 前 12 位），`--stats` 与 `--gate` 均重算核对，避免无关新案例误伤池新鲜度。
2. **三态门控与退出码**：`--gate` 输出三态结论：`accept`（无回归且 $p \le \alpha_{\text{eff}}$）；`weak_accept`（无回归且有提升，但证据不足或无逐条判决向量，不能标 validated）；`reject`（有回归、无提升或跨池）。退出码为数据约定：`0` 结论成立并写入 `impact.yaml`，`1` 读盘或结构错误，`2` 参数或选错池，`3` 池过期或无有效样本（结论作废）。
3. **三条分母纪律**：路由率分母只计有 `expected_ns` 的条目；非诊断样本由人工标注剔出命中率，不按字数猜测；跨知识库版本的回放结果在 `replay_revs` 告警但不拒判。交叉验证样本若已被案例正文引用，记 `self_consistent` 不算外部验证。
4. **范围限制**：`--gate` 只保证本池无回归（`no_regression_scope: arena-pool-only`），不替代 `scripts/replay_golden.py` 全量回归与高风险双签。`--self-test` 随 CI `arena-gate-rule` 校验门控规则本身未损坏。

### 3.7 综合能力基准（`eval/bench/`）

L2B 综合能力基准用于黑盒评测完整诊断能力，包含 `inference-v1`、`expert-qa-v1`、`pr-lookup-v1` 与 `field-scene-v1` 四套题（题量、协议与弱基线见 [eval/bench/README.md](../../eval/bench/README.md)，测量口径见 [ADR-0016](../adr/0016-eval-dimensions-and-arms.md)）。统一 CLI 入口为 `scripts/eval_bench/run_task.py`，提供四个子命令：

- **`run`**：执行任务预检、调用包内沙箱 runner（支持 `--concurrency` 的包可并发）并跑声明的评分器；桥接脚本 `eval/bench/examples/adapter_bridge.sh` 在 stdout 为空或超时时从已落地的诊断报告兜底取答卷；证据纪律区分「无源码无法核验」与「无效引用」。
- **`compare`**：核验对照组的比较键并输出并表骨架。比较键将「被测知识库版本（`kb_source_commit`）」与「运行器代码版本（`runner_commit`）」拆开，修运行器或审计规则后不必重跑未改知识库的基线组。
- **`rescore`**：零模型调用，对已有只读运行目录重算确定性维度（`evidence`、`compliance`、`usage`）并输出到全新目录，方便迭代评分器后低成本回溯旧产物。
- **`suite`**：读取 `eval/suites/*.yaml`（如 `inference-mini-compare.yaml`），按声明顺序执行多次 `run`、自动配对 `compare` 并产出分维度分桶报表（`--dry-run` 零费用预检）。

配套审计包括 `scripts/eval_bench/leak_audit.py`（只读语义泄漏抽查）、`scripts/sanitize_scan.py`（六面脱敏扫描，进 CI `sensitive-scan`）与 `scripts/validate_raw_bundle.py`（校验 RawCaseBundle v1 及 `work_domain` 归属一致）。

### 3.8 实验编排、用量维度与搜索循环

自演进实验（`scripts/evolve.py`）将存储、编排、用量约束与搜索算法分层解耦：

- **事件存储与提案引擎**：权威追加流为 `.s2-replay/evolve/rsi-events.jsonl`（后端由 `sleuth.config.yaml` 的 `evolution.store` 或环境变量 `SLEUTH_RSI_STORE_BACKEND`/`SLEUTH_RSI_STORE_PATH` 配置，`RSIStore` 仅依赖 `Backend` 端口）；`store verify` 校验关联完整性，`store history` 与 `experiment show` 可回查完整轨迹。提案引擎在 `scripts/evolve/proposal_engine.py`，归档写 `.s2-replay/evolve/proposals.jsonl`，支持 `select.best`、`select.pareto` 与 `gepa` 策略；`scripts/agent_gepa.py` 与 `scripts/evolve/agent_gepa.py` 仅作兼容适配，不调用外部官方 GEPA 库。
- **试点、终判与早停流程**：`experiment flow --card EV-YYYY-NNN` 将行为实验绑定到 EV 卡（内容面实验不产卡）；候选写入前执行目标专属语法与结构校验，非 `accept` 自动回滚 worktree。`pilot prepare` 拒绝 `test`、`regression`、`feedback` 与 `holdout` 样本，支持 `--baseline-traces` 在同版本下复用基线；每跑完一对执行 `pilot checkpoint`，无望达标（`b + 剩余 < required_b`）或超预算即早停（只用于提前止损，绝不提前 `accept`）。`pilot decide` 写入 `runs.jsonl` 与 `conclusions.jsonl`，合入后用 `readback --card EV-YYYY-NNN` 回读结论。终判 `stage plan/run/judge/report` 强制校核 `eval/test-stage.yaml` 的 `sealed_sha256`、已校准评委及有效 trace，一律拒绝 `adapter_fallback` 合成轨迹。纯确定性工具改动可用 `evolve.py benchmark` 多次复跑比中位耗时。回放验证工具包括 `validate_rsi_replay.py`、`validate_rsi_gepa.py` 与 `validate_rsi_full_flow.py`。
- **三类用量维度统一接线**：知识使用（`knowledge-usage`）、源码访问（`source-usage`）与工具性能（`tool-usage`）在 `scripts/evolve/usage_dimensions.py` 共用一张注册表，统一生成 `from-trace`/`evaluate`/`compare` 子命令（演进 trace 放 `.s2-replay/evolve/usage-traces/`，不写真实 `traces/`）。三者均逐样本配对且在双侧皆有值的样本上求均值；准确率不降、至少一项改善且无项回退才给 `accept`，连续耗时项（`elapsed_ms`/`elapsed`）须置信区间不跨 0 才算方向成立。工具补丁（`target_kind: tooling`）仅限修改登记的 `paths`，并在无 shell 的 worktree 中按白名单枚举执行 `py_compile`、`diff_check` 或 `src_fetch_self_test`，失败即回滚。
- **节点层与搜索循环层**：单步节点固定六点（`attribute`、`select_region`、`select_candidate`、`propose`、`judge`、`gate`）；搜索循环注册在 `scripts/evolve/loops/registry.py`（当前含 `gepa`、`loo`、`baseline`、`skillopt`，入口 `evolve.py loop` 与组合实验 `experiment arms`，预设在 `config/rsi/recipes/`）。四个优化目标与评测映射关系如下（逐目标权限等级见 `scripts/evolve/targets/registry.py` 的 `TargetSpec.authority`）：

| 优化目标 | 改动范围 | 评测面 | 端到端评估器 | 目标权限（`authority`） | 默认提案器 |
|---|---|---|---|---|---|
| `skill` | 技能文本、步骤与流程 | 评估台配对门禁（加 golden/issue 回放） | 已接（`arena`） | `A2` | `baseline` |
| `knowledge` | case 与 reference 内容 | 0–2 分确定性 rubric + 效用审计 | 已接（`rubric`） | `A2` | `baseline` |
| `tooling` | 工具路由、缓存、重试与目录数据 | replay + trace 工具使用指标 | 已接（`replay_trace`） | `A1` | `baseline` |
| `harness` | 调度与控制流 | 端到端回放与回归 | 未接（`end_to_end`） | `A1`（高风险，默认逐次人审） | `baseline` |

未接端到端评估器的目标执行 `experiment propose` 时会打印 `eval_ready: false`，绝不把提案记录误作通过评估。

## 4 边界与失败模式

| 异常情形 | 系统行为 |
|---|---|
| 池不新鲜（`absorption_rev` 不符）或无已评分样本 | `--gate` 退出码 3、不出结论、不写影响记录；无指纹池放行但显式标明未校验 |
| 缺逐条判决向量或基线与候选池哈希不同 | 前者结论上限降为 `weak_accept`；后者直接判 `reject`（跨池不可比） |
| 样本缺 `expected_ns`、`ground_truth: none`、`non_diagnostic` 或 `held_out` | 分别剔出路由率分母、结论一致率分母、命中率与配对、评估台统计与决策 |
| 判定池过小导致结果不一致对数少 | 结论落在 `insufficient`，属池规模缺口而非判据失效 |
| 池复用超限（`pool_reuse_uncontrolled`） | 必须重新选样或扩池归零计数，绝不放宽 $\alpha$ |
| 缺主指标、硬约束或某维度数据 | 缺主指标或硬约束不出 `accept`；缺值记 `unknown` 不补 0 |
| `adapter_fallback` 轨迹或未校准评委 | `flow`、`pilot` 与 `stage report` 一律拒收，不放行 `accept` |
| 复跑改后侧前覆盖了基线 stats 文件 | 丧失配对依据；运行 `--stats` 前应先保留基线副本 |

## 5 现状与演进

### 5.1 已落地

- **L1 回归与封存**：`eval/golden/`、`eval/holdout.yaml`（`scripts/holdout.py --check`）、`eval/scorecard.yaml` 与 `scripts/replay_golden.py`；历史交互集 `eval/interaction/` 已冻结扩容。
- **L2A 评估台与自演进框架**：`scripts/eval_arena.py`（配对检验、复用折减、`absorption_rev` 与 `arena-gate-rule` CI）、`scripts/evolve/`（策略与统计、`RSIStore`、三类用量维度、`loops/` 搜索循环与 `experiment arms`）以及 `eval/issue-replay/` 校准集。
- **L2B 综合能力基准**：四套能力题 `eval/bench/*`、确定性弱基线、`scripts/eval_bench/run_task.py`（`run`/`compare`/`rescore`/`suite`）、知识库与运行器比较键分离、无源码证据纪律区分、超时报告兜底、`eval/suites/` 套件跑批、`leak_audit.py` 及 CI `bench-checks`。
- **原料链与脱敏**：RawCaseBundle v1（含 `work_domain` 校验）、`scripts/validate_raw_bundle.py`、`scripts/sanitize_scan.py`（CI `sensitive-scan`）、`origin_key` 多源前缀与 `scripts/_dsh_paths.py` 统一路径解析。

### 5.2 目标态规划

完整设计与排期在六篇开放 RFC 中持续跟踪：`#890`（评测基准总体设计）、`#894`（目标态架构与统一评分）、`#885`（受限与噪声现场多轮诊断基准）；以及 `#915`（样本回流与全仓评测分层收敛）、`#922`（评测体验、场景切片、标签治理与分层自动化）、`#871`（Trace Collector 授权采集与评测题追溯）。待触发条件满足后落地：评估台与 issue 校准集的终判集分离、归因层与交互层指标接入 timeline、`case`/`reference`/`trace` 自动评分器、以及 RawCaseBundle 到评测样本的提炼管线。

### 5.3 已否决

- **点估计判定**：在固定小池上反复比比例涨跌会累积假接受，已改为配对检验加复用折减。
- **整库案例名做池新鲜度指纹**：无关新案例会导致池频繁过期；用「issue 号出现在正文」判吸收也会误判未吸收样本，均改为本池逐行 `absorption_rev`。
- **按字数猜测非诊断样本或跨版本直接拒判**：前者误伤简短有效报错，后者属数据质量告警而非判定无效。
- **把 `--stats` 当判定门**：`--stats` 只负责生成读数，恒退出 0；门控统一由 `--gate` 裁决。

## 6 代码与文档入口

| 用途 | 入口 |
|---|---|
| 评测四层总图与 CI 清单 | [eval/README.md](../../eval/README.md)、[docs/guide/eval.md](../guide/eval.md) |
| 评估台与回放校准 | `scripts/eval_arena.py`、`scripts/s2_replay.py`、`scripts/issue_replay_calibration.py`、`scripts/settle_s2_feedback.py` |
| 封存集与回归 | `eval/holdout.yaml`、`scripts/holdout.py`、`scripts/replay_golden.py`、`scripts/kb_rev.py` |
| 综合能力基准与套件 | `scripts/eval_bench/run_task.py`（`run`/`compare`/`rescore`/`suite`）、`eval/suites/`、`scripts/eval_bench/leak_audit.py` |
| 原料包与脱敏检查 | [raw-case-bundle.md](../spec/raw-case-bundle.md)、`scripts/validate_raw_bundle.py`、`scripts/sanitize_scan.py` |
| 自演进协议与编排 | `sleuth.config.yaml`（`evolution.policy`）、`scripts/evolve.py`、`scripts/evolve/loops/`、`scripts/evolve/experiment_session.py` |
| 运行产物与读数状态 | `.s2-replay/arena/`（`pool-val.yaml`、`pool-val-absorbed.yaml`、`impact.yaml`）、[status.md](status.md) |

## 7 外部参考

外部框架的样本规模与标注成本与本仓不同，以下仅列出经过前提适配后的取舍：

| 实践 | 来源 | 本仓采用 | 本仓不采用 |
|---|---|---|---|
| 目标、约束与运营指标三分 | Langfuse | 主指标、约束、硬约束与次要读数分离 | 单一加权总分 |
| Task、Solver、Scorer 分离 | Inspect AI | 执行、评分、判定按函数与 CLI 契约分层 | 独立任务 DSL |
| 离线实验与线上监控分离 | Langfuse | 回放做判定，现场记录只作观测与补样 | 把生产日志直接当基准 |
| 留出集、按来源去重与版本化 | Polyaxon、DSPy | 固定测试集、吸收校验与版本坐标 | 无来源样本入池 |
| 30 条以上样本再做优化 | DSPy | 30 条目标下限、13 条仅作冒烟 | 在小池上强接优化器或机械套 20/80 切分 |
| CI 跑确定性检查、全量定期跑 | Promptfoo | CI 跑结构与零 API 检查，模型基准按需或定期跑 | 每个 PR 跑全量模型评估 |

留出样本严格更优才接受的语义与 SkillOpt、WikiSkill 同源，本仓在此之上增加配对检验与复用折减以控制小样本假接受。
