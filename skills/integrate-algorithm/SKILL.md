---
name: integrate-algorithm
description: >
  把一个论文或参考实现里的搜索算法接入本仓的 evolve experiment：先判断算法类型，
  再写循环模块、注册表、recipe、测试与文档，直到它出现在准备页的算法下拉里。
  用户说「接入这个算法 / 把这个论文的算法接进来 / 让它在算法下拉里可选」时用。
  需要能改仓库文件并跑测试的会话。
---

# Integrate-Algorithm（接入搜索算法）

本 skill 把一个搜索算法接到 `scripts/evolve/loops/` 的循环层。循环层描述一次搜索怎么走：产出哪些动作、需要哪些样本角色、按什么停。六个 stage 点（归因、选区域、选候选、提案、逐样本评分、配对判定）描述一次改动怎么做。两者正交，接入搜索算法不改 stage。

完整标准与验收分级见 `docs/guide/algorithm-integration.md`。本 skill 只给执行步骤；两者冲突时以那份文档为准。

## 1 先分类

| 类型 | 判断 | 去处 |
|---|---|---|
| 搜索循环 | 能拆成动作、状态、停止条件 | `loops/` 的 `LoopSpec` + recipe |
| 提案选择策略 | 只对已有候选做选择 | `ProposalEngine` 的 `choose`，接 `experiment search --policy` |
| 旧 proposal generator | 只生成 `Patch` | `algorithms/` 的 `propose()` |
| 特殊算法 | 只能整段运行，或状态无法恢复 | 独立场景/适配脚本，标 `non-native`，不伪装成 `LoopSpec` |

分类错了会出现两种问题：注册了但 CLI/准备页看不到，或硬塞进 `experiment arms` 但根本不能驱动。

## 2 从论文到动作

1. 读论文里的迭代单元、每步产出、停止条件与超参。
2. 找官方或参考实现，用代码核对步骤名、默认值和停止条件。论文与实现不一致时按实现写，差异记进循环的 `description` 与接入文档。
3. 映射到现有动作：`evaluate`（target 跑样本得分）、`reflect`、`optimize`、`merge`（worker 产出文本或下一步）。能对上的用现有 `kind`；新 `kind` 要写进 `LoopSpec.actions`，同时声明 `actor` 与 `required`。
4. 映射完成后再写代码。实现不了的步骤在 `description` 与 recipe 的 `use_when` 写明不支持。

## 3 要改的地方

1. `scripts/evolve/loops/<名>.py`：循环本体，满足 `SearchLoop` 的 `next_action/apply/result/to_dict/from_dict`；不调用模型、不写知识文件。
2. `scripts/evolve/loops/registry.py`：加一条 `LoopSpec`，写进 `LOOPS`。字段：`id`、`version`、`kind`、`targets`、`required_roles`、`fixed_roles`、`actions`、`factory`、`params`、`param_help`、`description`、`state_schema`、`restore`。
   - 对每个参数用 `_help(label, description, impact, example)` 登记中文名、实际用途和调整影响。数值写明范围、单位和边界，枚举解释各取值。示例可选，优先给出具体数字。详见接入指南 §2.2。
3. `scripts/evolve/loops/__init__.py`：导入新常量并加入 `__all__`。
4. `config/rsi/recipes/<名>.yaml`：`roles` 等于 `required_roles`；`params` 的键属于 `LoopSpec.params`；`budget` 只收 `target_runs/worker_calls/tokens`；`id` 等于文件名，`description/use_when/source` 必填。
5. `tests/self_evolution/test_loop_contract.py`：断言新循环在 `loop_ids()`、`validate()` 通过、`restore_loop()` 往返。
6. `tests/self_evolution/test_recipes.py`：同步 recipe 名单。
7. `docs/guide/algorithm-recipes.md` 第 1 节表：加 recipe 行；`test_guide_lists_every_recipe` 会检查。
8. `docs/guide/algorithm-integration.md`：记录来源 URL、固定 commit、许可证、偏差、预算/用量映射与角色限制。
9. 需要 stage 节点时才改 `scripts/evolve/stages.py` 与 `config/rsi/pipelines.yaml`；纯搜索循环不改。

新增循环在模块顶部加一行：`接入验收见 loops/registry.py 的「接入验收」注释。`

## 4 验收

A 档六项全过才算接入完成：

1. 循环出现在 `loop_ids()`，`LoopSpec.validate()` 通过。
2. recipe 校验通过，roles/params/budget 与循环一致。
3. 确定性 mock 动作测试通过，不调用模型。
4. 准备页可见：算法下拉、recipe、材料检查、生效值、生成包都能走通。逐项核对参数中文名和问号提示，切换算法后同名参数的说明应随之更新。
5. 文档含来源、许可证、预算/用量、角色限制与偏差。
6. 注册完整性测试通过：loop id/state_schema 唯一、每个 search loop 有 recipe、recipe 指向存在循环。

B 档：会改变行为质量的算法，在同一组真实样本与同一 evaluator 上做一次 baseline/candidate 对照。C 档：断点恢复、训练/评测隔离、measurements 覆盖率、失败与停止路径、生产文档全过。B/C 是待办，不阻塞 A 档合入；待办与验收结果同步到实验台对应 issue 与 PR。

## 5 特殊算法

- 只能整段 `run()`、状态无法序列化：做独立场景或适配脚本，标 `non-native`；准备页只生成命令与任务卡，不生成 `ExperimentSpec`。
- 只对已有候选做选择：走 `ProposalEngine` 策略，接 `experiment search --policy`，不当 arms 臂。
- 只生成 `Patch`：走旧 `algorithms/` 入口。
- 多文件、批次、异步：优先用 `Snapshot.files`、动作协议、`--result-file` 扩展，不新建状态机。

不能接入原生的算法要写清“为什么不接、替代入口是什么”，不能伪装成已接入。

## 6 边界

- 不动 `knowledge/`、`proposals/`、`traces/`；算法接入只改代码、配置、测试与文档。
- 不改 `scripts/rsi_prep.py` 的写权限；准备页只能保存已存在的 recipe，不能新建。
- 新 recipe 走仓库文件与 PR。
- 上游来源必须锁 commit 与许可证；没有来源记录不允许合入。

## 7 收尾

报告写明新增/改动文件、三条验收命令输出、上游来源与偏差、B/C 待办。算法能在下拉里选到后，跑一轮实验验证它按预期停，再合入。
