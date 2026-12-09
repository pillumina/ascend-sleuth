---
name: integrate-algorithm
description: >
  把一个论文或参考实现里的搜索算法接入本仓的 evolve experiment：读论文与实现、
  写循环模块、在注册表登记、写 recipe、同步测试与文档，直到该算法出现在准备页的
  算法下拉里。用户说「接入这个算法 / 把这个论文的算法接进来 / 让它在算法下拉里
  可选」时用。需要能改仓库文件并跑测试的会话。
---

# Integrate-Algorithm（接入搜索算法）

本 skill 把一个搜索算法接到 `scripts/evolve/loops/` 的循环层。循环层描述一次搜索怎么走：产出哪些动作、需要哪些样本角色、按什么停。六个 stage 点（归因、选区域、选候选、提案、逐样本评分、配对判定）描述一次改动怎么做。两者正交，接入搜索算法不改 stage。

## 触发

- 用户给一个算法名或论文链接，说「接入这个算法」。
- 用户说「把这个论文的算法接进来」。
- 用户说「让它在算法下拉里可选」。下拉指准备页生成实验包时的算法选择。

## 从论文到实现

先读明白，再写代码。顺序固定：

1. 读论文里的算法步骤与超参：一个迭代单元是什么，每步产出什么，按什么条件停。
2. 找官方或参考实现。用代码核对步骤名、默认值与停止条件。论文与实现不一致时按实现写，差异记进该循环的 `description`。
3. 映射到本仓的动作模型。现有动作 `kind` 是 `evaluate`（actor 为 `target`，跑样本得分）、`reflect`、`optimize`、`merge`（actor 为 `worker`，把材料交给 subagent 产出文本或下一步）。能对上的用现有 `kind`。对不上的新 `kind` 要写进 `LoopSpec.actions`，同时声明 `actor` 与 `required` 字段。
4. 映射完成后再写代码。

实现不了的步骤在该循环的 `description` 与 recipe 的 `use_when` 里写明不支持。动作只来自论文与参考实现里核对过的步骤。

## 要改的地方

八处。这八处改完，算法才会出现在下拉里。

1. 新增 `scripts/evolve/loops/<名>.py`：循环本体。按 `scripts/evolve/loops/contract.py` 的 `SearchLoop` 协议给类属性 `id`，实现 `next_action()`（返回动作 dict，`{"kind": "stop", ...}` 结束）、`apply(action, result)`（回写结果）、`result()`（最终读数）、`to_dict()` 与 `from_dict()`（存盘与恢复，`from_dict` 挂在 `LoopSpec.restore`）。
2. `scripts/evolve/loops/registry.py`：加一条 `LoopSpec` 常量。把它写进 `LOOPS` 字典。字段是 `id`、`version`、`kind`、`targets`、`required_roles`、`actions`、`factory`、`params`、`description`、`state_schema`、`restore`、`fixed_roles`。
   `kind` 取 `search`、`audit`、`control`；`required_roles` 取 `train`、`dev`、`eval`、`audit`、`feedback`。`actions` 用 `ActionSpec(kind, actor, required, description)`，`actor` 取 `target`、`worker`、`judge`。`factory` 收一个 dict；公共键有 `seed_text`、`data`（样本角色到 id 列表）、`target`、`component`、`decision_log`、`run_id` 与预算 `target_runs`、`worker_calls`、`tokens`，其余键来自 `params`。
   `state_schema` 要与 `to_dict()` 写出的字符串一致，且不能与其它循环重名：状态文件缺 `loop` 外壳时按它反查循环。校验在 `contract.py` 的 `LoopSpec.validate()`：`targets` 非空、`fixed_roles` 是 `required_roles` 的子集、动作 `kind` 不重复。动作外壳另由 `validate_action()` 校验。`stop` 不用登记，其它 `kind` 必须在 `actions` 里，`required` 的键要出现在动作里。
3. `scripts/evolve/loops/__init__.py`：import 新的 `LoopSpec` 常量，加进 `__all__`。
4. 新增 `config/rsi/recipes/<名>.yaml`：`roles` 的键集合等于该循环的 `required_roles`，多一个少一个都报错；`fixed_roles` 里的角色不能改映射。`params` 的键在该循环的 `LoopSpec.params` 里。`budget` 只收 `target_runs`、`worker_calls`、`tokens`，值取正整数或 `null`。`id` 等于文件名，`loop` 写循环 id，`description`、`use_when`、`source` 必填。参数注释写在参数同一行，照 `config/rsi/recipes/skillopt-fast.yaml` 的写法。
5. `tests/self_evolution/test_loop_contract.py`：给新循环加断言：出现在 `loop_ids()`、`get_loop(...).validate()` 通过、`restore_loop()` 能往返。
6. `tests/self_evolution/test_recipes.py`：`test_shipped_recipes_load` 对 recipe 名单做精确断言，新增 recipe 要同步改那一行。
7. `docs/guide/algorithm-recipes.md` 第 1 节的表：加一行，写 recipe、搜索循环、什么时候用、样本角色、默认预算。`test_guide_lists_every_recipe` 要求每个 recipe 名出现在这篇里。
8. 需要 stage 节点时才动这两处：`scripts/evolve/stages.py` 加 `StageSpec`，`config/rsi/pipelines.yaml` 加预设。纯搜索循环不改这两个文件。

## 验收

三条全过才算接入完成。

1. 该循环出现在 `loop_ids()`：

```bash
python scripts/evolve.py loop list
```

输出里有新循环的 id。`loop show` 与 `loop init` 的 `--loop` 取值也来自 `loop_ids()`。

2. recipe 校验通过。`--recipe` 只在 `sleuth.config.yaml` 或实验 spec 指名时被加载。直接校验 recipe 用测试：

```bash
python -m unittest tests.self_evolution.test_recipes -q
```

3. 两个测试文件全绿：

```bash
python -m unittest tests.self_evolution.test_loop_contract tests.self_evolution.test_recipes -q
```

跑通确认：准备页的算法下拉来自 `scripts/rsi_prep.py` 的 `action_bootstrap()`。它遍历 `loop_ids()`，每个 id 由 `get_loop()` 取规格。跑一遍：

```bash
python scripts/rsi_prep.py bootstrap
```

输出的 `loops` 里有新循环、`recipes` 里有新 recipe、`warnings` 是空数组，下拉里就能选到它。

## 边界

- 不动 `knowledge/`、`proposals/`、`traces/`。算法接入只改代码、配置、测试与文档。
- 不改 `scripts/rsi_prep.py` 的写权限。准备页保存 recipe 走 `recipe_path()`，文件不存在时报 `E_NOT_FOUND`。
- 新 recipe 走仓库文件与 PR。准备页只能保存已存在的 recipe 文件，不能新建。

## 收尾

报告写明新增或改动的文件清单、三条验收命令的输出、该循环与论文不一致的地方。算法能在下拉里选到之后，跑一轮实验验证它按预期停，再合入。
