# RSI 实验工作台

这篇写给要用 RSI 做自演进实验的工程师：怎么选算法、改配置、准备材料、生成执行包、看真实结果、比较多次实验。工作台是本地网页，读 `RSIStore` 与样本库，写配置、recipe、草稿与执行包；它不替代 `scripts/evolve.py` 的执行入口。

![算法与目标](../screenshots/rsi-workspace/01-algorithm.png)

## 1 它解决什么

原先一次实验要在几处来回找：全局配置在 `sleuth.config.yaml`，算法参数在 `config/rsi/recipes/`，样本在 `eval/core/samples/` 与 `.s2-replay/evolve/samples/`，结果在 RSIStore，比较靠手工整理。工作台把这些收进一个页面，并把「这次实验要准备什么」按当前算法算出来，而不是给所有算法同一张表单。

读者不需要先读完全部机制文档。改算法本身、加新算法时再读第 4 节与 `docs/mechanism/evolution-config.md`。

## 2 启动

```bash
python3 scripts/rsi_workspace.py serve --port 8765
```

打开 `http://127.0.0.1:8765/`。服务只绑 `127.0.0.1`，不联网，不需要额外依赖（Python 3 + 本仓已有的 PyYAML）。

- `--root` 指代码与配置所在的检出，默认当前目录。
- `--base` 指运行时目录，默认锚到同一克隆的主检出 `.s2-replay/evolve`（与 `traces/` 的语义一致；从 worktree 启动也读同一份样本与实验记录）。
- 端口被占用时换一个；页面顶部左侧会显示实际使用的检出与记录目录。

截图与操作说明见第 7 节。演示数据与真实记录的区别见第 8 节。

## 3 一次实验怎么走

十个页面就是一条流程，顺序可以来回跳，右侧导航常驻：

| 页面 | 做什么 | 落到哪里 |
|---|---|---|
| 算法与目标 | 选算法；看它支持的目标、参数与动作 | 只改本次草稿 |
| 配置 | 看/改全局配置与算法 recipe；写本次覆盖；看生效值与来源链 | `sleuth.config.yaml`、`config/rsi/recipes/*.yaml`（保存时备份） |
| 种子候选 | 从文件、git 提交、历史候选或内联文本取起点 | 草稿；执行包里的 `seed/` |
| 实验材料 | 按算法动态列出材料与状态；选样本 | 草稿 |
| 数据检查 | 格式、重复、角色重叠、答案与证据、泄露风险 | 只出检查结果，不改样本 |
| 实验约束 | 程序强制 / Agent 遵守 / 人工审核三组约束 | 执行包的 `protocol.md` 与 `AGENT-TASK.md` |
| 执行包 | 生成目录、看阻塞项、复制 Agent 指令 | `.s2-replay/evolve/workspace/packages/<id>/` |
| 实验记录 | 读 RSIStore 的真实实验；逐样本分数、成本、原因 | 只读 |
| 实验对比 | 两到六个实验的条件差异、分数、逐样本、资源与可比性 | 只读 |
| 草稿 | 保存/载入条件；从历史实验复制下一轮 | `.s2-replay/evolve/workspace/drafts/` |

切换算法时，每个算法未保存的 recipe 编辑留在浏览器缓存里；切回来还在。全局配置只有一份编辑缓存。

### 3.1 配置的四个页签

「全局配置」是 `sleuth.config.yaml` 原文，保存前跑 `sleuth_config.load_config` 与 `load_config_policy` 校验；保存时把旧文件备份到运行时目录。「算法配置」是当前 recipe 原文，校验走 `evolve.recipes`。「实验覆盖」只写参数与预算，不进全局配置与 recipe 原文。「生效值与差异」把每一层来源摊开：

```text
搜索循环默认值 · gepa → recipe · gepa-default → 本次实验覆盖 → 生效值
```

合并规则由后端 `scripts/evolve/workspace/config.py` 按 `loop init` 的同一顺序执行，前端不另算一套。

### 3.2 材料状态

每类材料给七件事：用途、是否必需、格式与字段、当前状态、可复用来源、怎么准备、怎么校验。状态只有这几种：

- **已准备**：本次草稿里已经指定。
- **需要人工确认**：程序判不了，例如优化模型能否被驱动会话调用、场景输入是否齐。
- **缺失**：必需但没指定；执行包会把它列进阻塞项。
- **可从已有材料转换**：运行时目录里有历史候选，或样本库里有同类样本。
- **运行中自动生成**：反馈与逐样本结果，不需要提前准备成数据集。
- **当前算法不支持**：对照臂不需要优化模型，就是这一类。

样本角色按算法声明出现：GEPA 只有 `eval`，SkillOpt 要 `train` + `dev`，LOO 要 `audit`，ReAPO 要固定 `train` 加独立 `eval`。工作台不会为所有算法显示同一组角色。

### 3.3 执行包

包目录包含：

```text
package.yaml            实验身份、算法、材料、阻塞项、摘要
experiment.yaml         ExperimentSpec（仅 loop 家族）
effective-config.json   生效值与覆盖链
protocol.md             三组约束
materials.json          材料状态
dataset-checks.json     数据检查结果
samples.json            样本 id、角色与文件路径
seed/                   种子内容与 seed.json
config/                 全局配置与 recipe 快照
AGENT-TASK.md           交给 Agent 的任务与结果回写要求
results.template.json   逐样本结果模板
run.md                  执行步骤
```

`experiment.yaml` 里 control 与 candidate 用同一组评估样本；`AGENT-TASK.md` 给出从仓库根执行的 `experiment arms init/next/apply/result` 命令，以及回写命令：

```bash
python3 scripts/rsi_workspace.py record --file results.json
```

`record` 用 `experiments.validate_experiment` 校验后写 RSIStore；逐样本只收 0/1，`baseline` 与 `candidate` 必须评同一组样本。没测到的值写 `null` 或省略，不要填 0。

`ready: false` 的包不要交给 Agent：先照 `blocking` 补齐。

## 4 算法适配层

算法不是前端里的一串分支。每个算法由两处数据描述：

1. **注册表**：`scripts/evolve/loops/registry.py` 的 `LoopSpec`，加 `config/rsi/recipes/*.yaml` 的 recipe。自动发现有 `LoopSpec` 的算法，能力、参数名、样本角色、动作、状态恢复、预算口径都从它读。
2. **声明文件**：`config/rsi/algorithms/<id>.yaml`。补参数含义、材料要求、预算语义与不支持的能力。没有声明文件也能发现，只是描述较粗。

声明文件的结构：

```yaml
schema: rsi-algorithm-v1
id: gepa
family: loop            # loop | policy
loop: gepa              # loop 家族必填
recipe: gepa-default
targets: [skill, knowledge, tooling, harness]
param_docs:
  population: {type: integer, description: 候选池上限}
material_docs:
  eval: {required: true, description: 每个候选都在同一组样本上评分}
budget:
  defaults: {target_runs: 12}
  semantics: {target_runs: 每个候选 × 每条样本算一次}
unsupported: [不规定反思提示词怎么写]
```

- `family: loop` 的算法由 `loop` / `experiment arms` 通用驱动推进。
- `family: policy` 的算法没有 `LoopSpec`（AlphaEvolve 走 `ProposalLoop` 与它自己的入口）。声明里写 `policy`、参数、`materials` 与 `execution`；工作台不会把它塞进 `experiment arms`，执行包只给它的入口命令。
- `material_docs` 可以覆盖自动生成的材料，也可以补新类型（ReAPO 的 `feedback_mode`、AlphaEvolve 的 `correctness_check`）。
- `capabilities.requiresSamples: false` 表示这类算法的样本由场景提供，执行包不强制选样本库样本。

工作台里没有按算法名的分支。加算法时改的是声明文件与算法分支自己的注册项，不改 `scripts/evolve/workspace/`。

### 4.1 已验证的接入

- **ReAPO**（`rsi/reapo-integration`）：有 `LoopSpec` 与 `reapo-default` recipe，自动发现；声明文件补 `train` 固定角色、独立 `eval`、`feedback_mode`、`optimizer_model`、`rollback_policy`。执行包能生成，`experiment arms init/next` 能取到第一个动作。接入中发现并修了两处实验层限制（对照臂被算进训练集、对照臂的 eval 角色被判为搜索输入），改动在验证分支上。
- **AlphaEvolve**（`codex/alphaevolve-native`）：没有 `LoopSpec`，用 `family: policy` 声明；材料列初始程序、场景评测器、正确性检查、目标分、特征维度、独立复评样本、提案模型与反馈；执行入口是 `experiments/alphaevolve_demo.py --record` 或 `experiment search --policy alphaevolve`。已有 6 条离线记录能被工作台读取与比较。

两个验证分支由算法分支合并 `rsi/experiment-workspace` 得到，没有把算法分支合进开发分支。

## 5 读取与写入边界

工作台读：

- `sleuth.config.yaml`、`config/rsi/recipes/*.yaml`、`config/rsi/algorithms/*.yaml`
- 样本库：`.s2-replay/evolve/samples/` 与 `eval/core/samples/`
- 实验记录：`open_store()`，默认 `.s2-replay/evolve/rsi-events.jsonl`
- 运行时目录里的历史候选（`selected.py`、`candidate.patch`、`result.json`）

工作台写：

- 全局配置与 recipe 原文（保存时先备份旧内容）
- 草稿：`.s2-replay/evolve/workspace/drafts/`
- 执行包：`.s2-replay/evolve/workspace/packages/`
- 备份：`.s2-replay/evolve/workspace/backups/`
- 结果回写：只经 `record` 调 `RSIStore.record_experiment`

不写 `knowledge/`、`postmortems/`、`proposals/`、`traces/`，也不改样本文件与评分器。服务的请求体上限 4 MB，只绑本机；路径逃出检出的读写会被拒。

## 6 比较口径

比较页只做确定性整理，不判断哪个算法更好。先看「可比性」再看分数：

- 优化对象、评测面不同 → 不可直接比较。
- 样本集不完全相同 → 配对表只覆盖交集，分数差混入样本构成差异。
- 缺逐样本分数 → 不生成配对表，只比总体分与资源。
- 没声明目标变量 → 无法区分研究变量与意外变化。
- 预算或随机种子没记录 → 标为需人工确认，不补 0。
- 不同算法的 `target_runs` 不等价，不能只按轮数或执行次数判定预算公平。

逐样本分数只收 0/1（RSIStore 的 schema）。总体分是逐样本通过率的均值；配对检验只数方向不一致的样本对。柱状图给总体分，折线图给按共同样本序号累计的净改善，表格给逐样本对照。

## 7 验证与截图

```bash
python3 -m unittest tests.self_evolution.test_workspace \
  tests.self_evolution.test_rsi_observatory -v
python3 scripts/rsi_workspace.py bootstrap --json
python3 scripts/rsi_offline_probe.py --json
node scripts/rsi_workspace_shots.mjs
```

- `test_workspace`：算法发现、覆盖优先级、材料状态、数据检查、种子、执行包、写回与比较。
- `test_rsi_observatory`：只读桥的算法与逐样本字段。
- `rsi_offline_probe.py`：GEPA 与对照在固定求和场景上的真实执行；`--record` 写回两条实验记录（`EX-OFFLINE-CONTROL-SUM`、`EX-OFFLINE-GEPA-SUM`），用于验证逐样本读数与比较。
- `rsi_workspace_shots.mjs`：用 Chrome DevTools Protocol 驱动真实页面，产出 `docs/screenshots/rsi-workspace/` 下 14 张操作截图与 `manifest.json`。

截图对应的操作：

1. 切换算法：`01-algorithm`。
2. 查看/编辑全局配置与算法配置：`02`、`03`。
3. 修改实验覆盖：`04`。
4. 生效值与差异：`05`。
5. 选种子：`06`。
6. 不同算法的材料要求：`07`（GEPA 的 `eval` 与 SkillOpt 的 `train/dev` 不同）。
7. 材料检查与数据检查：`07`、`08`。
8. 生成执行包：`10`。
9. 真实运行结果：`11`。
10. 比较多个实验：`12`、`13`。
11. 从历史实验创建草稿：`11` 页的「从这条生成草稿」，结果在 `14`。

## 8 集成验证分支：六个算法

`rsi/workspace-integration-demo` 从 `rsi/experiment-workspace` 出发，分别合并 ReAPO 与 AlphaEvolve 的验证分支。同一份工作台发现 Baseline、GEPA、LOO、SkillOpt、ReAPO、AlphaEvolve；后两者与主线算法走同一张算法表，没有为某个算法加页面。

![六个算法](../screenshots/rsi-workspace-integration/01-algorithm.png)

ReAPO 用 `reapo-default` recipe，参数与 `train`/`eval` 材料在配置页与材料页可改；执行包生成后 `experiment arms init/next` 能取到动作。AlphaEvolve 没有 recipe，配置页读它声明的场景文件 `config/rsi/algorithms/scenarios/alphaevolve-sum.yaml`，可改表达式、训练/复评输入、分箱与预算。

![AlphaEvolve 配置](../screenshots/rsi-workspace-integration-alphaevolve/03-config-recipe.png)

AlphaEvolve 的执行包把场景文件复制进 `config/`，运行命令是它自己的入口：

```bash
python3 experiments/alphaevolve_demo.py --scenario <包>/config/alphaevolve-sum.yaml --record --label <草稿 id>
```

`--scenario`、`--arm`、`--label` 是对原入口的最小扩展：只把输入与标签变成参数，选择仍由 `ProposalLoop` 与 `AlphaEvolvePolicy` 完成。一次实际执行写回了 `EX-P-OFFLINE-6c92102f9f50`，标题前缀 `alpha-workspace-run ·` 与历史导入的 `离线求和对照（…）` 区分；逐样本 1/1/1，估算运算次数 61 → 9，成本维度与历史记录并排可见。

## 9 已知限制

- **逐样本分数只支持 0/1**。RSIStore 的 `per_sample` 校验只收 0/1；连续分数只能在总体分或成本维度里表达。
- **事件里通常没有参数与预算**。旧记录没有 `budget` / `seed`，比较页把它们标为需人工确认，不做推测。新的执行包会在回写模板里要求填这两项。
- **起点候选不在实验记录里**。事件记了候选 artifact，没有记基线内容；比较两个实验的改善幅度前，要从执行包的 `seed/` 或 git 提交核对它们是否从同一版本出发，比较页把这一项标为需人工确认。
- **AlphaEvolve 没有 recipe**。它的配置在场景文件 `config/rsi/algorithms/scenarios/alphaevolve-sum.yaml` 与入口脚本里；配置页可改场景，但仍由它自己的 `ProposalLoop` 执行，不写进 `experiment arms`。
- **执行包不自动执行**。首版只导出目录与命令，由现有 CLI 或 Agent 执行；没有 Web 调度器。
- **ReAPO 的完整评分运行未做**。验证跑到 `experiment arms init/next` 为止；完整运行需要判分模型与样本执行，未在本轮消耗。
- **离线探针不是知识库改进**。`EX-OFFLINE-*` 是固定求和场景的确定性执行记录，标题以「离线探针」开头，结论为 `insufficient`；真实实验记录仍以 RSIStore 里其余记录为准。
- **工作台不替代 DSH 插件页**。原「实验台」面板保持只读；本页的「实验记录 / 实验对比」是同一份 RSIStore 的更完整读数与比较，不写记录。
- **配置保存没有多人锁**。保存带 sha 校验，检出被别人改过时拒绝覆盖；同一份文件同时用编辑器改仍可能冲突。

## 10 在另一台机器上从零开始

```bash
git clone --branch rsi/workspace-integration-demo https://github.com/stfdtj/ascend-sleuth.git
cd ascend-sleuth
python3 -m pip install -r requirements.txt
python3 scripts/rsi_workspace_demo_data.py
python3 scripts/rsi_workspace.py serve --port 8765
```

打开 `http://127.0.0.1:8765/`。`rsi_workspace_demo_data.py` 只写运行时目录 `.s2-replay/evolve/samples/`，创建 `VAL-RSI-01..04` 四条合成样本，供 ReAPO 演示选 `train`/`eval`；它不是知识库数据，删掉运行时目录即可重来。

首次实验建议：

1. 算法页选 GEPA，看参数与材料要求；配置页看全局配置与 `gepa-default` recipe。
2. 种子页选 `skills/diagnose/SKILL.md`；材料页选 3 条 `eval` 样本（`REG-COMMON-*`）。
3. 约束页确认允许/禁止路径与评测面；执行包页生成，复制 Agent 指令。
4. 想跑 AlphaEvolve：算法页选 AlphaEvolve，配置页改 `config/rsi/algorithms/scenarios/alphaevolve-sum.yaml`，执行包页生成后按 `AGENT-TASK.md` 的命令运行，结果标题会带草稿 id。
5. 想走 ReAPO：先跑 `scripts/rsi_workspace_demo_data.py`，算法页选 ReAPO，材料页把 `VAL-RSI-01/02` 放 `train`、`VAL-RSI-03/04` 放 `eval`，生成执行包后用 `experiment arms init/next` 取动作。

工作台的实验记录与比较只读 RSIStore（`.s2-replay/evolve/rsi-events.jsonl`）；新机器没有这份文件时列表为空，跑一次带 `--record` 的执行或导入历史后才有内容。运行时目录不进 git。

## 11 一致性、来源与数据浏览（review 修复）

- **生效值进入执行**：执行包的 arm 参数与预算取 `effective_config` 的合并结果，不再只写覆盖项；recipe 用草稿选择的 recipe。AlphaEvolve 的场景文件按 `execution.paramMap` 合并覆盖（`max_evaluations → budget`、`dimensions → dimensions`），执行入口读合并后的快照。
- **包与运行分离**：`draftId` 是草稿，`packageId = draftId + 输入摘要`，`runId` 在记录时生成。输入不变时同一包可复用；输入变化生成新包，不覆盖旧包。包清单含 seed / 配置 / 样本 / HEAD / effective / policy 的摘要。
- **记录绑定**：`rsi_workspace.py record --origin execution|manual|import|probe`；`execution` 必须给存在的 `--package` 并校验清单摘要，`manual/import/probe` 必须给 `--evidence`。来源、runId、packageId、packageDigest 写进记录；AlphaEvolve 入口带 `--origin execution --package-id` 时同样校验包。
- **历史复用**：新执行的输入快照随记录保存；从实验生成草稿会恢复 recipe、seed、样本角色、参数与预算。旧记录没有快照时标 `recovered: false` 并提示缺什么，不猜。
- **本地 HTTP**：只接受本机 Host；POST 必须是 `application/json`；页面从 `<meta name="rsi-token">` 取一次性 token 放 `X-RSI-Token`；带 `Origin` 时必须与当前端口一致；`GET /api/*` 返回 405；静态页带 CSP 与 nosniff。
- **Pipeline**：`Pipeline` 页面读 `sleuth_config` 的 pipeline 解析与 `evolve.stages` 注册表，展示六个 stage 的实现、执行者、输入输出、消费者与预设；不执行 stage。
- **数据来源**：材料页四个页签——算法需求与绑定、数据来源、角色说明、数据流。数据来源列出路径、存在性、文件/有效数、格式、结构、消费者、是否用于 RSI 与兼容性；可查看真实样本原始视图与暴露边界。角色说明区分物理位置、治理用途与算法消费角色。数据流按当前算法声明生成，不套统一模板。

审查复现与验证命令：

```bash
python3 -m unittest tests.self_evolution.test_workspace_review -v
python3 -m unittest tests.self_evolution.test_workspace tests.self_evolution.test_architecture -v
```

## 12 候选追踪与 PR 交付（Proposal Traceability）

实验详情新增“候选与交付”区域，读侧不执行算法、不调用模型、不联网刷新。

![候选树与节点详情](../screenshots/rsi-workspace-changes/02-change-detail.png)

- **节点身份**：`runId/arm/nativeKind/nativeId`。原生 ID 原样保留；Parent 只在同一运行内解析，跨运行不猜。Archive 同一 ID 的多条快照保留在 `snapshots`，最新一条作详情；`coverage` 只表示本次能读到的记录，不代表算法曾产生的全部候选。
- **来源适配**：`ProposalArchive`（`proposals*.jsonl`）、GEPA/SkillOpt/ReAPO 的 `state.json`、RSIStore 的 proposal 事件、AlphaEvolve 归档。`baseline` 没有优化 Proposal、`LOO` 是消融审计，不伪造发布候选。State 种群可能被裁剪、SkillOpt rejected memory 有上限，节点上标 `history_may_be_bounded`。
- **字段**：原始 ID、Parent、目标、文件、摘要、预期、证据、Base Rev、搜索状态、Gate 判定、评分（连续值原样保留）、逐项反馈、回归、成本、原始记录 Diff 与捕获状态。缺失字段为 `null`，并写入 `gaps`；不用当前工作树补历史内容。
- **Diff**：只有拿到完整前后内容才计算 Parent Diff 与 Seed 累计 Diff；原始 patch 单独展示并标 `captured` / `declared`。支持新增、删除、二进制、模式与超大内容截断；并排视图按行对齐。没有父/种/内容时返回不可用与原因。
- **PR 关联**：`delivery link` 要显式给 `repo` 与 PR number，按节点绑定；`delivery refresh` 只调用 GitHub 只读 API，查询 PR、分页文件、Review、当前 head 的 check-runs，并把快照写入 RSIStore 的 `archive` 事件。查询失败保留最后成功快照并标 `stale`。不按标题、分支名或时间猜关联。
- **一致性**：候选完整内容摘要与 PR head 文件内容一致才算 `verified`；PR base 或 head 变化标 `revalidate`；额外文件标 `pr_extra_files`；内容不一致标 `error`；未取到内容标 `manual`。Review/CI 只统计绑定到当前 head 的记录，旧 head 通过不算当前通过。squash/rebase 用内容比较，不靠 SHA；patch-id 只作辅助。合入后验证没有数据时显示“未记录”。
- **四种状态分开**：搜索 `status`、Gate `decision`、发布授权（当前没有记录）、平台 `state/merged`。Gate accept 不显示成发布授权或 PR approval。
- **接口**：`experiments/changes`、`experiments/changes/detail`、`experiments/changes/diff`、`experiments/changes/delivery`、`delivery/link`、`delivery/refresh`。CLI 为 `rsi_workspace.py changes ...` 与 `delivery show|link|refresh`。路径只来自运行绑定，不接受任意本地文件。
- **Observatory**：detail 返回同一读侧的 `changes` 摘要与缓存 PR 状态，不联网、不写记录。

已知边界：真实 GEPA 检出只有 baseline control state，没有候选；SkillOpt/ReAPO 没有完整跑完；历史 Alpha 归档有的只有统一 diff、没有完整内容，Parent/Seed Diff 会显示 `content_missing`；PR 关联需要用户给真实 PR，当前没有已关联的实验；合入后专项验证没有存储字段。

验证命令：

```bash
python3 -m unittest tests.self_evolution.test_workspace_changes -v
python3 -m unittest tests.self_evolution.test_workspace tests.self_evolution.test_workspace_review \
  tests.self_evolution.test_architecture tests.self_evolution.test_flow \
  tests.self_evolution.test_rsi_observatory tests.self_evolution.test_rsi_store -v
```

## 13 V2：Seed、Arm 与架构解释

V2 先修“设置了但没被消费”，再开放表单。

- **Seed 选区**：`seed` 支持 `selection.startLine/endLine` 与 `region`；`inspect_seed` 返回选区摘要、完整上下文、整文件标记、Region、Path 许可、`maxText` 与修改范围说明。`materialize_seed` 只写选区内容，执行包 `seed/candidate.*` 与摘要一致。Path 许可只说明 Target 允许路径，不把“能读”升级成“能整文件替换”。
- **Region**：只接受 `REGIONS` 已登记项，且 target_kind 必须匹配；用户只能在 Target/ArtifactRule 内进一步收窄。
- **AlphaEvolve**：求和示例不带自定义 Seed；带自定义 Seed 时 `build_package` 直接报 `E_SEED_UNCONSUMED`，因为当前入口从场景构造初始表达式，不读 Seed 文件。
- **Arms**：实验覆盖页可新增、复制、删除 Arm，设置 name/loop/recipe/params/budget，选择 parallel/sequential 与 Primary Arm；保存后编译为现有 `ExperimentSpec.arms`，不新增执行引擎。未填 Arms 时仍生成默认 control + candidate。
- **随机种子**：仍为实验级共享值；Arm 参数里的 `seed` 不会被当作每 Arm 独立种子。`_start_arm` 始终使用 `spec.seed`。
- **材料浏览**：Dataset Explorer 的来源详情增加真实文件列表与单文件读取；越界、符号链接、敏感来源、超大文件由后端拒绝。
- **理解 RSI**：新增只读页，展示本次草稿的算法/Target/Region/Seed/Arms/角色、概念与源码位置；Pipeline Stage 只在读取到注册表后显示。

![Arms 编辑](../screenshots/rsi-workspace-v2/01-arms.png)

![Seed 选区与 Region](../screenshots/rsi-workspace-v2/02-seed-selection.png)

![理解 RSI](../screenshots/rsi-workspace-v2/03-architecture.png)

真实边界：顺序优化会使用上一 Arm 的 `best_skill`，但只在同一 Loop 家族内；多文件/目录 Seed 尚未接通；AlphaEvolve 真实程序入口未实现；材料详情仍以现有 Dataset Explorer 为主，目录导航不是完整文件管理器。

## 14 执行包生命周期

执行包不再只是生成结果；`packages` 读侧复用 `verify_package`、RSIStore 与包内 `snapshot`，不新建持久化系统。

- **扫描**：列出 `workspace/packages/*` 的真实路径、Package ID、创建时间、算法、Arms、Seed、关联 Runs、完整性。原始包标记 `immutable`。
- **可读名称**：新包在清单写 `experimentName`、`experimentKind`（real/functional）与 `displayName`（日期 · 算法 · 实验名称 · 输入摘要）；历史列表按名称/算法/Package ID 搜索。目录与内部 Package ID 保持稳定，不重命名旧包。
- **完整性**：分别检查 manifest 摘要、`seed/seed.json` 与候选内容摘要、配置快照、样本当前内容、包生成时的 HEAD、Evaluator 摘要。状态为 `reproducible` / `needs_rebind` / `inconsistent` / `blocked`；没有 Runs 不等于不可读，详情里显示 0 个 Runs。
- **读取**：详情返回原始条件、ExperimentSpec、Effective Config、Protocol、样本、材料、命令与 `AGENT-TASK.md`，不执行任何入口。
- **恢复**：从包恢复草稿，即使没有实验记录；Seed 源文件缺失时用包内 `seed/candidate.*` 作为内联内容，并保留 `sourcePackage`。
- **重跑**：复制包到 `workspace/runs/<runId>`，生成 `run.yaml` 与改写过路径的 `RUN-TASK.md`；原包不变。`record_result` 支持显式 `runId`，同一 `runId + packageId + origin` 重试会返回已有记录。
- **派生**：`changes` 用点路径改草稿（如 `override.params.population`），生成新包并写 `provenance.parentPackageId / parentPackageDigest / changedVariables`；原包不改。
- **默认交付**：执行包以本地独立文件夹交付；执行包页提供“从目录导入”，粘贴含 `package.yaml` 的绝对路径，校验清单摘要后复制到统一 `workspace/packages`，不改原目录。
- **ZIP 迁移**：导出/导入放在默认折叠的高级迁移区。导出 zip 带每个文件摘要与源 root/base；导入先校验 `export.yaml` 与包清单，再重映射 root/base、重算清单摘要，生成 `-imported-<digest>` 新包。样本/代码变化仍由完整性检查标出，不静默替换。
- **联动**：`runs` 来自 RSIStore 的 `proposal_snapshot.binding`；实验比较、历史草稿和候选追踪继续使用同一套记录。

```bash
python3 scripts/rsi_workspace.py packages list
python3 scripts/rsi_workspace.py packages detail --id <pkg>
python3 scripts/rsi_workspace.py packages restore --id <pkg>
python3 scripts/rsi_workspace.py packages rerun --id <pkg>
python3 scripts/rsi_workspace.py packages derive --id <pkg> --changes changes.json
python3 scripts/rsi_workspace.py packages export --id <pkg> --path /tmp/pkg.zip
python3 scripts/rsi_workspace.py packages import --path /tmp/pkg.zip
```

已知边界：导出/导入首版只重映射 manifest 的 root/base 与路径，不自动重写所有外部依赖；导入后应看完整性状态并重新绑定。缺少 Evaluator 摘要或 Gate 源码已变化时，状态降为 `needs_rebind`，不再宣称完全可复现。

![执行包生命周期](../screenshots/rsi-workspace-v2/05-packages.png)

## 15 Proposal 追踪独立页

「实验记录」下新增 `Proposal 追踪`。左栏列实验与 Run，中栏按记录里的 Parent 画树（没有 Parent 不补），右栏显示 Candidate/Proposal、评分 Feedback、回归、Parent/Seed/Recorded Diff、Side-by-side/Unified 与 PR 交付。数据仍来自 `workspace/changes.py` 与 changes API，不新建候选系统。

实验详情保留「候选与交付」，并增加跳转；执行包详情的 Runs 可跳实验记录；候选可用作新草稿 Seed；Architecture 页面可跳到真实候选实例。

![Proposal 追踪](../screenshots/rsi-workspace-v2/06-proposals.png)

![Seed Diff](../screenshots/rsi-workspace-v2/07-seed-diff.png)

## 16 从首页完成一次功能验收实验

本教程使用真实 GEPA 状态机，Proposer/Evaluator 使用显式的确定性功能驱动。评分只检查候选中的功能标记数量，不评价诊断质量。结果自动记为 `origin=execution / decision=insufficient`；不产生 Gate accept 或发布授权。

### 准备与启动

从当前开发检出的根目录运行。先设专用运行目录，避免把功能样本放进业务评估记录。PowerShell：

```powershell
$acceptanceBase = 'D:/working/ascend-sleuth/.s2-replay/evolve/workspace-v2-implementation/acceptance'
python scripts/workspace_acceptance.py --base $acceptanceBase
python scripts/rsi_workspace.py serve --port 18898 --base $acceptanceBase
```

Linux 的命令相同，把目录换成本机绝对路径。浏览器打开 `http://127.0.0.1:18898/`。材料准备入口只创建 4 个明确标记的功能样本，不创建候选、实验或结果。执行后应在材料页看见它们的真实绝对路径。

### 选择 Seed、材料与变量

1. 在「算法与目标」选 GEPA、skill，目标组件填写 `skills/diagnose/SKILL.md`。
2. 在「种子候选」选同名文件。可在原文选中文字后点「将原文选区设为行范围」，或直接填起止行。本教程采用第 1–20 行，Region 选 `diagnose.routing_hints`。点「用这个作为种子」。也可用「内联文本」粘贴内容；更改文本后，采用时会检查当前内容。
3. 在「配置 → 实验覆盖」设共享随机种子 7，新增 A/B 两个 GEPA Arm，population 分别设为 4/8，各自 target_runs 设为 40。Primary Arm 选 B，组合用 parallel，最终复评角色选 dev。
4. 在「实验材料 → 算法需求与绑定」将 `FUNCTIONAL-SEARCH-3/7` 绑定到 eval，将 `FUNCTIONAL-REVIEW-3/7` 绑定到 dev。这里 eval 是 GEPA 搜索样本；dev 是本实验另选的独立复评样本。test/regression 不允许进入这些搜索角色。
5. 在「数据来源」点「运行时样本队列」，查看绝对路径、用途、格式和限制。点「查看真实样本」可看内容。功能样本不能作为业务 Ground Truth。
6. 在「生效值与差异」确认编译值 A=4、B=8、seed=7、两臂预算=40。编译器与执行包共用实现。
7. 在「实验约束」查看 Target 路径、选区及 Policy。路径、大小和文本语法进入执行校验；Region 的语义限制仍需执行 Agent/人工评审。

### 生成并完整执行

在「执行包」点「生成执行包」。就绪后复制「从终端完整执行」中的命令。命令包含当前检出、运行目录和包 ID；应使用页面中的实际值。

```powershell
python scripts/rsi_workspace.py run --package <实际包ID> --driver functional --root <当前检出绝对路径> --base <运行目录绝对路径> --json
```

此命令创建独立 Run，依次调用现有 `ExperimentSession.next_action/apply`，保存原生状态及动作，完成后自动回写。无需手填 `results.template.json`。业务模型仍使用原有 `experiment arms init/next/apply/result` 驱动，不使用 functional 评分器。

运行返回 `runId`、`experimentId`、`runPath`。包在 `<base>/workspace/packages/<packageId>`，Run 在 `<base>/workspace/runs/<runId>`；样本在 `<base>/samples`，记录在 `<base>/rsi-events.jsonl`。`state.json` 保存每臂原生候选；`actions.json` 保存动作及输出；`results.json` 由状态生成。恢复及回写会重放功能动作，校验结果身份、配置、预算和评分。

### 查看结果、恢复及派生

1. 打开「Proposal 追踪」，选择返回的实验。A 应有 seed→c1→c2→c3，B 应有 seed→c1→…→c7；节点数含初始 Seed。
2. 选 B/c3，核对 Parent=c2、SEARCH-3=1、SEARCH-7=0，Feedback 中 generation=3。Parent Diff 是本次新增标记；Seed Diff 是累计 3 个标记。可切 Unified/Side-by-side。
3. 打开「执行包管理」，选择原包。「恢复为草稿」会使用包内冻结文本及条件，不重新读取当前 Seed 文件。有效配置仍为 4/8、共享 seed=7。
4. 回原包点「派生新包」，只将 B population 从 8 改为 6。待提交及实际差异都应只有 `arms.1.params.population: 8 → 6`。原包与旧 Run 绑定不变。
5. 点「生成独立 Run」只准备副本；按显示的 `--run` 命令执行，才会产生完成状态。同一 Run 重试复用结果；再次以 `--package` 执行创建新的独立 Run。
6. 有两次完成实验后，在「实验对比」选择记录，查看逐样本评分及条件差异。确定性程序生成对比；解释不替代测量。

### 边界与排错

包完整性包含实际文件集合、样本、RSI Python 依赖和配置。代码版本或依赖变化时显示 `needs_rebind`；内容变化显示 `inconsistent`。原包继续可读，但不能直接重跑。缺失记录显示未记录，不能按时间或标题补造 PR、Diff 或评分。

AlphaEvolve 自定义程序 Seed 仍报 `E_SEED_UNCONSUMED`；多文件 Seed 未开放。完整材料仓库、Web 调度器和自动 PR 操作不在此次范围。Architecture Explorer 的消费者说明及停止条件还有补充空间，详见根目录 `REVIEW_LEDGER.md`。
