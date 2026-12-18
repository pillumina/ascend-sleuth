---
name: evolve-drive
description: >
  驱动自演进搜索循环、多组对照实验或留一效用审计：读取搜索循环注册表与实验描述
  文件，在「取动作 → subagent 执行 → 回写状态」之间推进，直到预算耗尽或达到停止
  条件。用户说「跑一轮自演进实验 / 用 GEPA 或 SkillOpt 跑这个 skill 的实验 /
  继续上一轮实验 / 跑一次多组对照实验 / 审计知识冗余 / 哪些 case 或条目可以删」时用。
  需要能起 subagent 的会话。
---

# RSI-Drive（搜索循环与组合实验驱动）

本 skill 不按算法写分支。它读取搜索循环注册表和实验描述文件（spec），把搜索循环产出的动作分派给 subagent，再执行结果回写到状态文件。

算法的差异在 `scripts/evolve/loops/` 与 `config/rsi/pipelines.yaml`。流水线预设只决定六个节点（归因、选点、选候选、提案、judge、门禁）；搜索循环决定批次、epoch、候选池与审计怎么走。

## 前置

1. 查看搜索循环与它要求的样本角色、动作：

```bash
python3 scripts/evolve.py loop list
python3 scripts/evolve.py loop show --loop <搜索循环名>
```

当前登记 GEPA、ReAPO、LOO（留一审计）、baseline（对照）与 SkillOpt（快更新）。需要节点组合时另看 `python3 scripts/sleuth_config.py --pipelines`；搜索循环与预设互不替代。
未给 `--loop` 或 `--recipe` 时读 `evolution.policy.experiment.recipe`；recipe 的 `params` 与 `budget` 作为默认，CLI 或 spec 的显式值覆盖。参数与说明在 `config/rsi/recipes/<名>.yaml`。

2. 状态与决策记录锚到主检出的运行时件，使用绝对路径：

```bash
STATE=$(python3 scripts/shared_dir.py evolve | tail -1)/<实验名>/state.json
DECISIONS=$(python3 scripts/shared_dir.py evolve | tail -1)/<实验名>/decisions.jsonl
```

`tail -1` 取路径行；命令输出前面还有说明行。

## 单搜索循环

建立状态：

```bash
python3 scripts/evolve.py loop init --loop <搜索循环名> --state "$STATE" \
  --config <配置.yaml> --records "$DECISIONS"
```

配置是 YAML：`seed_text` 或 `seed_file`；`data` 按搜索循环要求的样本角色给 id 列表；`params` 放搜索循环参数；`target_runs` 与 `worker_calls` 是预算。角色要求随循环不同：GEPA 与 baseline 要 `eval`，ReAPO 要 `train`，SkillOpt 要 `train` 与 `dev`，LOO 要 `audit`。

每轮执行三步。

1. 取动作：

```bash
python3 scripts/evolve.py loop next --state "$STATE"
```

2. 按动作的 `actor` 分派 subagent。

- `target`：按样本输入运行动作里的 `skill`，按评分标准打分，回写 `score` 与 `feedback`。
  - GEPA：`evaluate` 一次一个样本。
  - ReAPO：`evaluate` 一次跑一个训练样本。回传 `action_id` 与 `score`。按 `feedback_mode` 提供已脱敏的训练反馈。完整模式还可传文本字段 `expected`、`actual` 与 `trace`。
  - SkillOpt：`evaluate` 带 `phase`；`train` 用当前批次，`dev` 用全量验证集。
  - LOO：`evaluate` 带 `unit_id` 与 `variant`；按动作原值回写。
- `worker`：按动作给的材料写提案。GEPA 的 `reflect` 用失败样例；SkillOpt 的 `reflect` 用 `group`（成功或失败）与 `items`，`merge` 用 `proposals`。需要 target 边界时先跑 `experiment request --target <t> --component <区>`，把 prompt 规则一并交给 subagent。只给完成该动作所需的材料，不要给整份状态或历史。
  - ReAPO 的 `optimize` 按动作中的 `model` 分派。给优化模型动作与本臂的优化对话，文件、终端和网络工具保持关闭。模型返回一个 `tool` 及其参数。让运行时执行该工具，下一个动作会带回结果。

3. 回写：

```bash
python3 scripts/evolve.py loop apply --state "$STATE" --kind evaluate \
  --score <0..1> --feedback "<失败反馈>" --tokens <本次执行的实际 token 数>
python3 scripts/evolve.py loop apply --state "$STATE" --kind reflect \
  --text-file <提案文本>
python3 scripts/evolve.py loop apply --state "$STATE" --kind merge \
  --text-file <合并后的文本>
```

ReAPO 的 `evaluate` 与 `optimize` 用 `--result-file` 回写 JSON，结果带原动作的 `action_id`。训练评分仍用当前实验的评分标准。模型返回的命令只由 ReAPO 运行时解释。

```bash
python3 scripts/evolve.py loop apply --state "$STATE" --result-file <结果文件>
```

动作是 `stop` 时结束，读取结果：

```bash
python3 scripts/evolve.py loop result --state "$STATE"
```

报告写明最优候选与得分、接受与拒绝次数、目标执行与 worker 调用次数、停止原因。SkillOpt 的停止原因可能是 `complete`、`target_runs_budget`、`worker_calls_budget` 或 `max_steps`。

## 多组对照与顺序链

一个 spec 描述多个组或一条链：

```yaml
id: <实验名>
target: skill
component: <可变异区>
composition: parallel        # parallel | sequential
primary_arm: <主组名>          # 进入最终判定的组；多组比较时预先声明，顺序链不填
eval_role: dev               # 每组结束后共同复评的样本角色
seed_text: <seed 文本>
samples:
  train: [<训练样本 id>]
  dev: [<验证样本 id>]
  eval: [<评测样本 id>]
arms:
  - name: <组名>
    loop: skillopt
    roles: {train: train, dev: dev}
    params: {epochs: 2, batch_size: 3}
    budget: {target_runs: 30, worker_calls: 12}
```

```bash
python3 scripts/evolve.py experiment arms init --spec <spec.yaml> --state "$STATE"
python3 scripts/evolve.py experiment arms next --state "$STATE"
python3 scripts/evolve.py experiment arms apply --state "$STATE" --kind evaluate \
  --score <0..1>
python3 scripts/evolve.py experiment arms result --state "$STATE"
```

`next` 通常返回 `{arm, loop, action}`，按 `action.actor` 分派；实验终止时返回 `{"kind": "stop"}`，先判 `kind` 再取 `action`。多组按顺序执行，每组有独立的目标执行预算；一组结束后在 `eval_role` 上复评一次，得到可横向比较的读数。顺序链把前一组的最优快照作文本 seed 交给下一组。

`primary_arm` 在运行前声明，不在测试集上选。组间均分差只作读数；合入前把主组候选生成提案，走 `experiment flow` 或 pilot 的配对门出 `Conclusion`。多组都在同一测试集上比较会累积假接受，不能用 `result` 的均分替代配对结论。

## 持续推进与停止

半自动运行由实验台创建会话并提交指令。进入会话后按 `experiment arms next → 执行动作 → apply → next` 循环推进：

- 每次取动作前重新读取状态；动作完成后立即 `apply`，再取下一动作。
- 长时间执行单个评估动作时，如执行端支持，可调用 `experiment arms heartbeat --state <state>` 刷新运行心跳；该命令不改变 pending、预算或实验状态。
- 不因已经生成一个候选、完成一次评估或拿到一份局部结果就结束会话。
- 实验开始和普通执行动作已经授权，不要为了开始实验、执行某个 arm 或普通动作再次请求用户确认。
- 返回 `paused` 时停止调用并等待用户在实验台恢复；如遇到旧运行的 `waiting_approval` 或确实需要人做决策的情况，在对话中说明并等待用户决定，不在实验台审批。只有找不到可继续的优化方案、需要决定是否停止等真正需要人判断时才询问。
- 只有 `next` 明确返回 `stop`、预算耗尽、时间上限、目标分数、用户停止或执行失败时结束；结束时调用 `arms result` 登记结果。
- 算法自身返回的停止原因（`population`、`perfect_score`、`no_unreflected_pareto`、`worker_calls_budget`、`tokens_budget`、`budget`）都是合法终止，不要为了消耗剩余预算自动重启同一个算法。
- 报告里把实验级停止原因与算法终止原因分开写；`unknown` 或缺失的用量不能当成 0。

## 旧命令组

`gepa` 与 `loo` 两个命令组保留兼容，读旧格式状态文件，协议与上面相同。新实验使用 `loop` 与 `experiment arms`；旧命令组不再新增能力。

## 收尾

搜索循环的产物是候选文本或快照，不是合入。合入走正常知识 PR；审计循环的收缩队列只输出建议。报告给出状态路径、决策记录路径、每组读数与停止原因，供下一轮或评审复核。

断点续跑：状态全在 `$STATE`（单搜索循环另有动作文件），新会话直接从取动作继续。
