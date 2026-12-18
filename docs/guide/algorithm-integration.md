# 算法接入

本文写给要把论文或外部实现接进 evolve experiment 的维护者。标准先约束搜索循环；提案选择策略与旧 proposal generator 只写边界，不硬套同一套接口。

## 1 先分类

| 类型 | 判断 | 接入点 |
|---|---|---|
| 搜索循环 | 能拆成动作、状态、停止条件，由驱动会话执行 | `scripts/evolve/loops/<名>.py` + `LoopSpec` + recipe |
| 提案选择策略 | 只对已有候选做选择，不推进搜索状态 | `ProposalEngine` 的 `choose`，接 `experiment search --policy` |
| 旧 proposal generator | 只生成 `Patch`，供旧提案路径使用 | `scripts/evolve/algorithms/` 的 `propose()` |
| 特殊算法 | 只能整段 `run()`，或状态无法序列化/恢复 | 降级为独立场景或适配脚本，标 `non-native`，不伪装成 `LoopSpec` |

分类错了会出现两种问题：注册了但 CLI/准备页看不到，或硬塞进 `experiment arms` 但根本不能驱动。

## 2 搜索循环的必交项

搜索循环接入完成，以下六项缺一不可。

### 2.1 实现循环

新增 `scripts/evolve/loops/<名>.py`，满足 `loops/contract.py` 的 `SearchLoop` 协议：

- `next_action()` 返回动作 dict，`{"kind": "stop", ...}` 结束；
- `apply(action, result)` 回写结果；
- `result()` 给最终读数；
- `to_dict()` 与 `from_dict()` 负责存盘与恢复，`from_dict` 挂到 `LoopSpec.restore`。

循环不调用模型、不写知识文件；它只产出动作，由驱动侧执行。候选用 `Snapshot`，预算用 `Budget`，决策记录用 `DecisionLog`，用量用 `Measurements`，不要自建一套。

### 2.2 注册 `LoopSpec`

在 `scripts/evolve/loops/registry.py` 增加一条 `LoopSpec` 并放进 `LOOPS`：

- `id`、`version`、`kind`（`search|audit|control`）；
- `targets`：允许的 target；
- `required_roles`：只能取 `train/dev/eval/audit/feedback`，禁止 `test`；
- `fixed_roles`：不能被 arm 重映射的角色，必须是 `required_roles` 的子集；
- `actions`：每个动作的 `kind`、`actor`（`target|worker|judge`）、`required`、`description`；`stop` 不用登记；
- `factory(cfg)`、`params` 默认值、`description`、`state_schema`、`restore`。

`state_schema` 不能与其他循环重名；状态文件缺 `loop` 外壳时靠它反查循环。

#### 为每个参数登记说明

在同一条 `LoopSpec` 中填写 `param_help`。工作台通过 `bootstrap.loops[].paramHelp` 按算法 ID 和参数名取说明。新增算法无需修改前端文案表，配方只覆盖值。下面以 GEPA 的一个参数为例。

```python
params={"population": 4},
param_help={
    "population": _help(
        label="候选总数上限",
        description="正整数，包含初始版本 C0。",
        impact="调大可尝试更多版本，预算耗尽时仍会提前停止。",
        unit="个候选，正整数",
        example="设为 4 时最多再生成 3 个候选。",
    ),
},
```

- `label` 写中文名称。界面会自动附上英文参数名。
- `description` 说明参数控制什么、参与哪个动作。数值的范围、是否包含边界与整数要求写在 `unit`。
- `unit` 写单位与合法取值。枚举型参数写“枚举值”或“枚举节点名”，布尔型写 `true` / `false` 的含义；不要把单位只藏在 `description` 的句子里。
- `impact` 解释调整后对搜索、耗时、成本或停止条件的影响。仅记录、不参与决策的值也要说明。
- `example` 给出一个合法取值及可核对的结果，例如比例、计数、触发阈值如何作用。仅写“例如：5”不算完成。
- 枚举型参数在 `values` 中逐项写选项值到中文解释的映射。默认字符串必须是其中一个键；默认列表的每一项也都必须有解释。自由文本参数（例如模型名）设 `freeform=True`，否则以 `values` 列出允许值。

注册时 `LoopSpec.validate()` 要求说明与参数逐项对应，`label`、`description`、`impact` 必填；填写 `unit`、`example`、`values` 或 `freeform` 时校验类型与非空。旧的自定义循环只写三段说明仍可注册，但不能像内置循环一样通过完整度报告。

内置的六个循环在导入时还会运行 `param_help_gaps(spec)`。它按 `params` 的真实默认值逐项检查 `label`、`description`、`impact`、`unit`、`example`，并检查默认枚举和默认列表项是否有解释；缺口形如 `gepa.population.unit`、`gepa.select_stage.values.default`、`reapo.optimizer_model.values`，存在任何缺口就不注册。工作台把同一份 `bootstrap.loops[].paramHelp` 与 `params` 交给前端：字段提示由实参、默认值与配方值生成，`paramHelpCoverage()` 再对收到的实参逐项报告缺字段、空枚举解释或未解释的默认值。浏览器验收从真实引导枚举出的搜索表单实参，逐个打开提示核对；当前四个可选算法共 37 项，注册表测试另检查全部内置循环 40 项（含普通搜索表单不可选的 LOO 3 项）。自动检查只保证结构齐全、默认值有解释；术语是否准确、分配默认值的含义与停止边界是否写对，仍需接入者对照算法实现和测试。预算上限的检查项登记在工作台的 `BUDGET_CHECKS`，没有登记的循环会明确显示“不在内置检查表”，不能沿用其他算法的说明。

没有参数的循环可省略 `param_help`。校验不替代对算法实现的核对；只改说明时应同时打开“枚举解释”和“配方未覆盖”两类提示，确认默认来源与实际配方一致。

### 2.3 写 recipe

新增 `config/rsi/recipes/<名>.yaml`：

- `id` 等于文件名，`loop` 指向注册的循环；
- `roles` 的键集合必须等于该循环的 `required_roles`，不能多也不能少；
- `params` 的键必须属于 `LoopSpec.params`；
- `budget` 只收 `target_runs`、`worker_calls`、`tokens`，值为正整数或 `null`；
- `description`、`use_when`、`source` 必填；参数注释写在参数同一行。

校验由 `recipes.py` 的 `load_recipes()` 完成，不另写一套解析器。

### 2.4 驱动与动作

通用入口是 `loop init/next/apply/result`，组合实验是 `experiment arms`。配置固定为 `seed_text/seed_file`、`data`、`params`、`budget`；未知参数会被拒绝。

动作回写统一支持：

- `evaluate`：`--score`、`--feedback`，可选 `--tokens`；
- `reflect/merge`：`--text-file`；
- 自定义动作（例如 ReAPO 的 `optimize`）：`--result-file`，结果文件里带动作需要的字段。

不要为单个算法新增一套 apply 命令；扩展 `action_result` 的通用字段即可。

### 2.5 准备页可见

准备页的算法下拉来自 `scripts/rsi_prep.py` 的 `action_bootstrap()`：它遍历 `loop_ids()` 与 `load_recipes()`，不维护第二份算法名单。接入后确认：

- 新循环出现在下拉里；
- 新 recipe 可选中；
- 材料检查能按 `required_roles` 显示缺失项；
- 生效值、协议、生成包都能走通。

非原生策略也出现在同一个下拉，但标注 `non-native`，选中后只生成独立命令和任务卡，不生成 `ExperimentSpec`。

### 2.6 文档与来源

接入文档至少写清：

- 上游仓库 URL、固定 commit、许可证；
- 哪些规则来自论文、哪些来自实现，二者冲突时以哪份为准；
- 算法语义与原生的偏差、不支持的能力、预算/用量映射；
- 样本角色限制与隔离要求。

只写“参考了某论文”不算来源记录。没有固定 commit 与许可证，不允许合入。

## 3 验收分级

### A：准入门槛

- `LoopSpec` 实现与注册通过。检查每个参数的中文名称和问号提示，切换算法后同名参数应显示当前算法的说明；
- recipe 校验通过；
- 确定性 mock 动作测试通过；
- 准备页可见；
- 文档含来源、预算/用量、角色、偏差；
- 注册完整性测试通过：loop id/state_schema 唯一、每个 search loop 有 recipe、recipe 指向的 loop 存在。

### B：真实基线对照

会改变行为质量的算法，在同一组真实样本与同一 evaluator 上至少跑一次 baseline/candidate，记录逐样本与汇总。合成数据或纯 mock 不算 B。

### C：生产加固

准备长期运行时才要求：断点恢复、训练/评测隔离、measurements 用量覆盖、失败与停止路径、生产文档五项全过。B 与 C 是待办，不阻塞 A 档合入。

## 4 特殊算法

特殊算法不是“随便加个 if”，而是按缺的层次分流：

- 能拆动作、能恢复：仍走 `LoopSpec`；
- 只能整段运行：做独立场景/适配脚本，标 `non-native`，准备页只生成命令与任务卡；
- 只选择候选：走 `ProposalEngine` 策略；
- 只生成 Patch：走旧 `algorithms/` 入口；
- 多文件、批次、异步：优先用现有 `Snapshot.files`、动作协议、`--result-file` 扩展，不新建状态机。
- AlphaEvolve 的最小场景形状见 `examples/alphaevolve-scenario.json`；候选的 `draft` 必须能被 `experiment search` 消费。

不能接入原生的算法要明确写出“为什么不接、替代入口是什么”，不能伪装成已接入。

## 5 落点与待办

- 循环模块、注册表、recipe、测试与文档是 A 档交付物。
- 每个算法的来源、固定 commit、许可证与偏差记录写在 `docs/guide/algorithm-recipes.md` 的对应算法节；本文只定要求，不另存一份。
- B/C 待办先写在 `loops/registry.py` 的接入验收注释里；每个算法模块顶部留一行指向它。
- 实验台对应的 issue 与 PR 同步进展；实现完成后再把 B/C 验收结果写回，不在多处复制正文。
- 接入 skill 与本文冲突时，以本文为准；skill 只保留可执行步骤，不重复解释。

## 6 相关文件

- `scripts/evolve/loops/contract.py`：循环协议、`LoopSpec`、`ActionSpec`。
- `scripts/evolve/loops/registry.py`：唯一循环注册表。
- `scripts/evolve/recipes.py`：recipe 校验。
- `scripts/evolve/cli/loop.py`：单循环驱动与配置校验。
- `scripts/evolve/cli/arms.py`：组合实验驱动。
- `scripts/rsi_prep.py`：准备页数据与生成包。
- `skills/integrate-algorithm/SKILL.md`：给 agent 的执行步骤。
