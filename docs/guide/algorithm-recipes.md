# 搜索算法 recipe

本文写给要换演进算法或调算法参数的工程师。recipe 是一个命名的完整包：搜索循环、参数、预算和样本角色都写在一个文件里。用户只在 `sleuth.config.yaml` 选名字；要调参数或派生新算法，改 recipe 文件。

## 1 选哪一个

| recipe | 搜索循环 | 什么时候用 | 需要的样本角色 | 默认预算 |
|---|---|---|---|---|
| `control` | baseline | 先拿基线读数，或核对样本与 judge 能否跑通 | `eval` | 4 次目标执行 |
| `gepa-default` | GEPA | 只有一组评估样本，先跑候选池搜索 | `eval` | 12 次目标执行 |
| `reapo-default` | ReAPO | 由优化代理分析训练反馈、编辑和回退 | `train` | 12 次目标执行、24 次优化模型调用 |
| `rrsi-default` | RRSI | 有训练样本，担心改动只拟合训练集 | `train` | 40 次目标执行、24 次 worker 调用 |
| `skillopt-fast` | SkillOpt 快更新 | 有 train/dev 划分，目标是稳定小步提升 | `train` 与 `dev` | 30 次目标执行、12 次 worker 调用 |

recipe 只管搜索循环与参数。六点节点组合仍由 `config/rsi/pipelines.yaml` 的预设决定，两者不互相替代。

## 2 怎么选

在 `sleuth.config.yaml` 改一行：

```yaml
evolution:
  policy:
    experiment:
      recipe: skillopt-fast
```

`recipe` 的值等于 `config/rsi/recipes/` 下的文件名去掉 `.yaml`。不用 `recipe` 时，才用 `experiment.loop` 直接指定算法。

实验 spec 里也可以按组选：

```yaml
arms:
  - name: candidate
    recipe: skillopt-fast
  - name: control
    recipe: control
```

实验 spec 存在时，`arms[].recipe` 优先于 `experiment.recipe`。

## 3 调参数

参数写在你选中的 recipe 文件里，注释就在参数旁边：

```text
config/rsi/recipes/skillopt-fast.yaml
```

例如把 `batch_size` 从 4 调到 2，直接改这个文件。不要改 `sleuth.config.yaml` 来放算法参数，那个文件只负责选 recipe。

要临时覆盖、不想改 recipe，可以在实验 spec 的组里写同名字段：

```yaml
arms:
  - name: candidate
    recipe: skillopt-fast
    params: {batch_size: 2}
    budget: {target_runs: 20}
```

`params` 与 `budget` 按字段合并，spec 的显式值优先；recipe 里没写的字段继续用循环默认。

## 4 复制一份新 recipe

1. 复制一个现有文件，例如 `skillopt-fast.yaml` 复制成 `skillopt-small.yaml`。
2. 文件里的 `id` 可省略（会自动取文件名）；若保留旧 `id`，改成 `skillopt-small`。
3. 改 `params`、`budget`、`description`、`use_when`，保留 `loop`。
4. 在 `sleuth.config.yaml` 把 `recipe` 改成 `skillopt-small`。

新文件随仓库提交，评审时能看到算法与预算的变化。不要只改 `id` 不改文件名，加载会报错。

## 5 校验与边界

- `loop`、`description`、`use_when`、`roles`、`source` 必填；`params` 与 `budget` 可为空。`id` 可省略（取文件名），写了必须与文件名一致；`version` 可省略（取 1）。
- `roles` 必须与该循环要求的样本角色集合一致，不能多也不能少；`params` 的键必须在该循环的 `LoopSpec.params` 里；`budget` 只收 `target_runs`、`worker_calls`、`tokens`，值必须是正整数或 null。
- 加载失败会给出文件名与字段；用户不需要跑校验命令，配置加载或实验启动时会报。
- 用户不通过命令行管理 recipe；改配置与 recipe 文件即可。`experiment.loop` / `experiment.loops` 是专家逃生口，日常不用。

## 6 运行 ReAPO 与 GEPA 对照

ReAPO（ReAct Agents for Prompt Optimization）分析失败或低分样本，找出共同原因，根据反馈修改提示词，再重新测试。模型可以查看分数、失败反馈，以及允许读取的预期结果、实际输出和执行记录；改差时可重新使用以前的版本。最后返回已完成测试且均分最高的版本。

本仓的 `feedback_mode` 决定模型能读到什么：`scores` 只给分数，`feedback` 再给文字反馈，`full` 还允许读取预期结果、实际输出和执行记录。只有分数时，模型看得到哪些样本得分低，却读不到具体失败原因。样本角色与访问限制仍按下面的准备要求执行。

### 准备样本与模型

- 单循环配置提供 `seed_text` 或 `seed_file`、可编辑的 `component` 和 `data.train`。只传该区域的原文。部署也可以通过 `evolution.policy.experiment.recipe: reapo-default` 选择算法。
- 对照实验使用 [三组配置](../../examples/rsi-gepa-reapo.yaml)。把示例样本 ID 换成按来源划分的训练集和验证集。Control 只评初始文本。GEPA 与 ReAPO 使用相同训练集和目标执行上限。各组最佳版本冻结后，由同一评分器在验证集上复评。
- 用同一目标模型、评分器和归一化规则执行三组。GEPA 和 ReAPO 使用同一优化模型。ReAPO 的 `optimizer_model` 由执行方读取，空串表示沿用执行方配置。模型支持随机种子时使用配置中的 `seed`。
- 优化代理只收当前动作和本组优化对话。执行方按动作中的样本 ID 提供材料。具名的测试或回归样本、已知封存来源、训练与验证间的已知同源样本会在初始化时被拒绝。直接调用 Python 状态机时，调用方负责样本准入。仓库以外的样本 ID 由执行方确认划分和来源。

### 启动和推进

1. 在仓库根目录执行一条初始化命令。把下列状态目录用于本地运行记录。

```powershell
$RunDir = Join-Path (python scripts/shared_dir.py evolve | Select-Object -Last 1) 'reapo-example'
$State = Join-Path $RunDir 'state.json'
# 单循环需要先准备本地配置文件。
python scripts/evolve.py loop init --recipe reapo-default --state $State --config (Join-Path $RunDir 'search.yaml')
# 组合实验使用另一份状态。示例配置带合成文本，也可传 --seed-file。
$Arms = Join-Path $RunDir 'arms.json'
python scripts/evolve.py experiment arms init --spec examples/rsi-gepa-reapo.yaml --state $Arms
```

单循环配置可写成下面的 YAML。

```yaml
seed_text: "先根据日志确定故障阶段，再用证据核对根因。"
target: skill
component: diagnose.routing_hints
data: {train: [mock-train-a, mock-train-b]}
params: {rounds: 3, failure_limit: 15, feedback_mode: full, rollback_policy: agent}
budget: {target_runs: 12, worker_calls: 24}
```

2. 取动作。组合实验返回 `{arm, loop, action}`，其中 `eval: true` 表示验证复评。

```powershell
python scripts/evolve.py loop next --state $State
python scripts/evolve.py experiment arms next --state $Arms
```

3. 把动作结果存为 JSON，选择对应的命令回写。ReAPO 的结果文件须带动作的 `action_id`。

```powershell
$Reply = Join-Path $RunDir 'reply.json'
python scripts/evolve.py loop apply --state $State --result-file $Reply
python scripts/evolve.py experiment arms apply --state $Arms --result-file $Reply
```

| 动作 | 结果文件 |
|---|---|
| `evaluate` | 执行指定文本和样本，用现有评分器返回 `score`。ReAPO 可另带文本字段 `feedback`、`expected`、`actual` 和 `trace`。只传经过脱敏的训练证据。 |
| `optimize` | 把动作交给优化模型。模型返回一个 `tool` 及其参数，例如 `{"action_id":"<动作原值>","tool":"trace","sample_id":"mock-train-a"}`。 |
| GEPA 的 `reflect` | 回传 `text`。对照配置使两种算法都使用同一来源的失败说明文本。 |

ReAPO 的工具包括 `inspect`、`scores`、`failures`、`trace`、`revise`、`evaluate`、`budget`、`rollback` 与 `finish`。工具参数和当前观察随 `optimize` 发出。`revise` 需要替换文本和简短理由。使用训练证据总结可复用的检查方法，避免把案例的标准答案写进提示词。

4. 收到 `stop` 后读取结果。

```powershell
python scripts/evolve.py loop result --state $State
python scripts/evolve.py experiment arms result --state $Arms
```

### 检查配置和读数

| 设置 | 含义 |
|---|---|
| `rounds` | 最多创建多少次修订。回退保留历史，已创建的版本仍占一轮。 |
| `budget.target_runs` | 初始评估及后续评估的样本执行上限。剩余额度须足够跑完整组。 |
| `budget.worker_calls` | 优化模型调用上限。每个工具决定占一次调用。 |
| `failure_limit` | 最低分失败样本的展示上限。失败指得分小于 1。 |
| `feedback_mode` | `scores` 只保留分数。`feedback` 加失败说明。`full` 还可查看提交的期望、实际和轨迹。轨迹只对已列出的训练失败样本可查。 |
| `rollback_policy` | `agent` 由代理决定何时回退到已评估的祖先版本。`on_regression` 另在均分低于父版本时自动回退。 |

对照实验结果中，记录各组初始分、`best_score`、`eval_score` 和候选历史。ReAPO 直接返回 `initial_score`，GEPA 可从 `seed` 的样本均分得出，Control 的初始分等于 `best_score`。

每次回写可带 `usage: {tokens: 120, api_cost_usd: 0.01, elapsed_ms: 500}`。从 `measurements` 与 `eval_measurements` 分别读取优化和复评的执行次数、优化模型调用数、用量与墙钟时间。结合 `usage_coverage` 确认用量覆盖了多少次动作。未上报字段显示为空。`partial_history` 为真时，恢复前的墙钟和用量缺测。

正式测试和回归沿用 [独立阶段](../mechanism/evaluation.md#332-评估集怎么被使用)。记录测试集分数和回归结果，未执行的项记为未测。先声明主臂。冻结候选后，将 `best_skill` 写入提案的声明区域，再用 `experiment flow --proposal` 进入现场配对验收。现场配对使用训练集外的样本。验证集分数仅供对照读数，测试集分数不回传给优化端。共享同一批样本、模型和评分器可以减少比较中的变量。两种算法读取失败反馈的时机仍不同。

用 `python -m unittest tests.self_evolution.test_reapo` 可复跑合成走查。该走查验证工具调用和数据隔离，只能用来判断功能是否跑通。

### 恢复与回退

中断后用同一状态文件再取动作。待回写的 ReAPO 动作保留原 ID。执行方应复用已有结果，或在不可恢复时回写带 ID 的 `error`，避免重复执行同一次模型调用。一个状态文件由一个执行方推进。

无法生成有效改动时可调用 `finish`，结果会回到最佳完整评估版本。若用到 `budget.tokens`，成功动作须上报 `usage.tokens`。运行时给出剩余量，阻止超额后的新动作。单次调用的 token 上限由实际执行方按剩余额度控制。

### 与论文的差异

[ReAPO 论文](https://arxiv.org/html/2611.36061v1)的第 3 节、算法 1 和附录 B、H、I、J、L 描述了 ReAct 工具交互、单路径、训练集选择和回退。Sleuth 保留这些要素，使用现有动作协议和评分器。运行时固定先评初始版本，且只允许编辑一个声明的文本区域。训练样本按全量评估，验证复评单列，测试与回归沿用现有验收流程。

论文记录了单路径丢失互补行为和放大早期错误的情况。回退可以恢复旧文本，无法合并多个版本的长处。本文的 GEPA 指 Sleuth 的逐样本 Pareto 支配实现。论文比较的是上游 GEPA 的验证集前沿与抽样实现，不能从这份配置直接复现论文结果。

## 7 运行 RRSI

RRSI（Regularized Recursive Self-Improvement of Agent Harnesses，代理外壳的正则化递归自我改进）按论文算法 1 与算法 2 组织一轮搜索。一轮的顺序是提出候选、筛查泄漏、逐样本评估、按门限选择。

### 来源

| 项 | 值 |
|---|---|
| 论文 | [arXiv:2609.24972](https://arxiv.org/abs/2609.24972)，算法 1、算法 2、附录 D 与 E.1 |
| 参考实现 | https://github.com/google-research/rrsi，固定 commit `be50316e1db05914068a973f322770ef08ed7ba1` |
| 许可证 | Apache-2.0 |
| 本仓实现 | [scripts/evolve/loops/rrsi.py](../../scripts/evolve/loops/rrsi.py) |

退火预算用论文式 (4)，与参考实现 `rrsi/schedule.py` 的 `edit_budget` 同一公式。选择规则按论文算法 2 与 `rrsi/selection.py`：噪声带下限、成本允许量、带内加权三项都要过。默认超参取参考实现 `rrsi/config.py`（β0 0.10、β1 40、w_s 100、w_c 15、w_n 0.5、z 2.0）；论文表 5 的 δ 与 β1 按各自基准校准，不能直接照搬。论文与实现冲突时以实现为准。

### 预算与用量

- `budget.target_runs` 计 seed 的重复评估次数与「候选数 × 样本数」，每轮按整组预留，剩余额度不够一轮就停。
- `budget.worker_calls` 计提案与筛查，每轮为候选数的两倍。
- `evaluate` 回写 `tokens` 后，循环把它当成本读数算 ΔC；不上报时 ΔC 按 0 计，成本规则只看分数。
- 停因：`complete`（跑满 `rounds`）、`target_runs_budget`、`worker_calls_budget`、`tokens_budget`。

### 角色限制

循环只读 `train`，并把它固定在 `train`：同一组样本既供提案反馈又供选择，这是论文 evolve set 的用法。测试与回归样本不进循环；候选冻结后仍按现有验收流程复评。

### 与论文的偏差

- 候选每个样本评一次；重复评估只用于 seed 校准 δ，不用于候选。
- δ 由重复评 seed 的标准差乘 √2 得出；`noise_trials` 为 1 时退回 `noise_band` 参数，论文用 bootstrap。
- 现任分数沿用上一次选择的读数，不每轮重跑。
- 泄漏筛查是 `screen` 动作，由 judge 读候选改动判断；筛查不过直接丢弃，没有「退回提案修改」的修复轮。
- 编辑组件由提案声明，必须落在 `components` 词表内。参考实现会从 diff 文本反推组件，本仓不反推。
- 探索槽是给提案的指令；循环记录候选是否命中未试过的组件，不据此拒绝候选。
- 论文的按域检查 `DomainGuard` 未实现；准入只由噪声带下限与成本规则决定。

