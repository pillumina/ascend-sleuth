# 实验台（dsh-rsi-observatory）

DSH 插件：左侧栏一个「实验台」图标，主区一整页。顶部四个入口：

| Tab | 做什么 |
|---|---|
| 实验 | 运行概览、新建与探索、Trace 归因、运行与验证四个分区。运行概览显示已登记实验的状态、待执行动作和审批控制；其余分区生成探索与验证执行包、导入归因任务、查看实验记录与对比。 |
| 提案与交付 | 提案一览、组合预览、改动对比、提案详情、生成提案五个分区；版本来自记录里的提案快照，不按时间推断父子关系。 |
| 分析 | 跨实验比较与帕累托分析，共用「运行与验证」的对比视图。 |
| 资源 | 样本、算法与本地执行包清单；可把执行包恢复到对应分区。 |

页面不提供首页、侧栏视图切换或重复入口。

## 数据来源

- 实验、搜索记录与提案快照只从 RSIStore 读（`scripts/rsi_observatory.py`）。
- 配置、样本、种子、执行包与验证准备只经 `scripts/rsi_prep.py`。
- 配置保存只写 `sleuth.config.yaml` 与既有的 `config/rsi/recipes/*.yaml`；改表单保存会重排 YAML，原注释不保留，需要保留注释时用原文模式。
- 探索与验证执行包写运行时 `.s2-replay/evolve/workspace/{prep,validation,proposals,attributions}`。
- 导入 Agent 写回的提案时，`rsi_prep.py` 复用 `proposal_from_draft` 的 draft 契约，向 RSIStore 追加一条 `proposal` 事件；不直接改仓库文件。归因结果与执行包仍是本机运行时件。
- 不写 `knowledge/`、`postmortems/`、`traces/` 或公共静态页。

## 页面与数据契约

### 实验运行概览

- 运行列表来自实验执行包登记的 `run.json`，显示执行方式、运行状态与待执行动作。状态区分等待审批、已暂停、待执行、等待下一动作、已完成，以及已结束但未登记搜索记录。
- 半自动启动会新建 Agent 会话并自动提交运行指令，会话标识写入运行登记；列表显示会话状态与待审批、待回答等输入，可「打开会话」。手动模式不自动创建会话。当前 DSH 缺少会话接口时，启动退回填入草稿的旧方式。
- 等待审批的运行可「批准当前动作」；未结束的运行可暂停或恢复。审批绑定当前动作摘要，动作变化后旧审批不能沿用。
- 运行列表每 5 秒刷新一次。读取运行状态失败时保留原有列表，运行控制失败在页内显示原因。
- 实验动作仍由执行会话调用 `experiment arms` 的逐动作命令或 `experiment arms drive` 调用外部执行命令推进，页面不直接执行动作。

### 新建与探索

- 表单：实验名称（留空时自动生成短名）、优化对象、修改范围、算法（搜索循环或 recipe）、每个样本角色、初始版本（从可用文件读取全文或直接编辑）、实验目标、可选对照臂。
- 参数来自 loops 默认、recipe 与全局策略；表单只改本次实验的覆盖项。
- 生成后得到执行包目录、短名、唯一 ID 与一条完整指令。指令可新建对话填入，也可复制。
- 执行包列表可恢复草稿或重新打开指令；旧的 AlphaEvolve 策略包只显示指令，不再编辑。
- 「最近产出的 Trace」显示搜索记录的短名、ID 与停止原因；旧记录没有短名时退回 `purpose` / `component`。
- 从归因建议进入时，表单带入归因结果 `id/snapshotId/sourceId`、建议的目标与修改范围、问题、建议和预期影响，并读取该区域唯一可用的初始版本供确认；该区域有多个或没有可用文件时提示用户选择或手动填写。样本仍由用户选择，Trace 只作为归因证据，不会自动进入评估样本。页面同时提示搜索评分不能替代独立验证。

### Trace 归因

- Trace 列表来自 `workbench_attribution.catalog`，带 header 里已记录的模型、平台、框架、负载类型与归因可信程度。缺失写未记录。
- Trace 列表同时显示生产者、结构与 schema、事件级执行会话、续接会话、修订记录数、事实旁路数量，以及后台报告状态。`report: off` 是轻量模式，不等于失败；`stale` / `failed` 与实验判定分开显示。事实旁路文件不默认加载，修订记录不当成历史文件存档。
- 生成任务后，Agent 把结果写到运行时 `workspace/attributions/inbox/`；页面导入时复用 `rsi.apply_attribution` 形状校验并重核 trace 摘要。
- 结果先显示中文解释，区域代号、完整建议、引文核验与证据折叠。引文核验只说明原文匹配，不代表因果成立；引文和材料可按当时摘要进入 Trace 上下文，摘要已变化的记录拒绝打开原文。
- 导入的 Agent 结果标「Agent 推断，需要人复核」。
- 每条归因建议提供「按建议创建探索实验」，带入归因来源、目标、修改范围与实验目标，并读取对应区域唯一可用的初始版本；来源、目标、区域不可用或缺少初始版本时显示具体原因，多个可用文件时由用户选择，不套用其他区域的初始版本或默认值。
- Trace 选择列表每页 5 条并复用现有分页组件；翻页只改变可见行，跨页勾选保留，按钮旁显示全部页面的总选中数，生成任务提交全部已选 Trace 的 ID 与摘要。刷新 Trace 列表后保留仍存在且摘要未变的选择；已删除或摘要变化的条目取消原选择并提示重新确认版本。历史归因结果仍保持每页 2 条。

### 提案与交付

- 提案名称取 Summary 第一行，列表同时显示改动摘要（文件与增删行数）。
- 版本来自 `proposal` / `experiment` 事件里的提案快照，按记录顺序编号；只有记录里写了 `parent` 才显示父版本，不从时间推断。
- 改动对比默认显示该版本记录的 Baseline→当前补丁（不重新计算）；选另一条记录版本时复用 `proposal-compare`。
- 提案详情显示 Summary、预期、风险、回滚、来源证据与已记录的验证结果；原记录有假设等字段时一并只读展示，缺失写未记录。关联验证事件可从记录行进入实验详情，关联归因可从来源进入归因结果。
- 生成提案任务后，把指令交给 Agent；Agent 写出 `proposal.json` 后回页面导入。生成任务时可指定已有提案作为父版本。
- 「生成提案」默认从已登记的搜索候选生成：选择候选后自动带入目标与修改范围，名称和补充要求可留空，Agent 根据原始候选确定修改方案。候选缺少正文哈希或搜索登记时提示补齐来源；原文读取失败会阻止生成，不退回手工任务。手工提出改动时再填写名称、范围与改动要求。
- 提案详情的「派生新提案」使用已有提案作为来源，自动沿用父提案的目标与修改范围，补充要求可留空。任务指令引用父提案快照，Agent 先核对已有修改与证据再确定方案；缺少必要材料或修改依据时报告原因，不生成无依据的提案。
- 「创建 PR」先读取本地 Git 跟踪分支、推送远端与远端默认分支，允许修改目标仓库、目标分支和来源远端；无法确定的目标留空。页面只生成任务，不调用 GitHub 或要求填写 PR 标题、正文。复制指令或新建对话后，由 Agent 读取固定提案、原补丁和匹配的实验记录，检查平台认证与目标基线，自动撰写标题、正文并创建 Draft PR / MR。目标不限于 upstream；实际提交与关联能力取决于对应平台可用的工具。
- Agent 任务要求先查重；需要修改补丁时派生新提案并重新验证。基线变化但补丁仍可直接应用时，正文必须标注新基线未验证，不能沿用旧验证结论。原提案及实验记录保留。
- 「组合预览」为每个提案选定固定版本，在指定目标 Commit 的临时 Git 索引中应用补丁，显示整体与逐提案 Diff；重复补丁或应用冲突会被拒绝。
- 组合验证复用现有 pilot、Runner 和配对判定，记录整体判定、b/c/n 与质量变化。交付预览固定目标仓库、来源远端、验证记录和补丁清单；确认后创建一个 Draft PR，关联同一 PR 的全部固定版本。目标分支在创建期间变化时，组合验证不适用于实际基线，页面提示与 PR 正文会标注。

### 运行与验证

- 从已有 Proposal 选版本，显示候选正文是否齐全；没有 `candidate` 的提案不能生成执行包。
- 选择 purpose=evaluation 的样本；test/holdout 与 core regression 不进入验证。
- 评分与硬约束来自仓库策略，只读展示；页面不修改评分标准。Seed、搜索算法等探索参数不出现。
- 执行包写 `proposal.json`（`experiment flow` 能读的 draft）、`proposal-record.json`（提案记录快照）、`validation.json` 与 `AGENT-TASK.md`；指令带 `--proposal-id` 复用原提案编号，结果回写后挂回同一提案的版本树。Agent 只产出验证结果，不生成新提案。
- 「实验记录」合并探索与验证历史，按 eventId 定位一次结果；可筛选两类记录。bootstrap 或样本准备失败时仍可查看已记录历史；运行中或待写记录的运行单独列出，不进入结果比较。
- 「实验详情」先给类型、判定或停止原因、主要分数与缺口；阶段、事件历史、可信度、评分定义、样本版本、判定文件与 Proposal 语义按需展开。`validation.sample_digests` 映射为实验时样本内容摘要，当前样本摘要与文件字节摘要单独展示；摘要变化后不把当前内容称为历史版本。test/holdout 的 expected、rubric 与含答案摘要不返回。判定文件只按事件记录的位置、目录范围和摘要打开，摘要缺失、越界或变化时只显示已有摘要。
- 「实验对比」调用 `rsi-compare`，先显示可比性结论，再展示统计判断、主要指标、逐项条件与逐样本结果；不会为了展示放宽原统计或判定检查。
- 对比内的「帕累托（多实验）」最多选择 20 条记录，比较两个数值指标（默认主读数与诊断 Token）。只接受方向明确的 high/low 指标；`pass`、未知方向、null、布尔、NaN、无穷值和缺值都拒绝作坐标。只在一个可比的正式验证组内计算，搜索记录与 `exploratory=true` 记录显示排除原因；前沿、被支配关系和排除项都只是观测分析，不表示显著、accept 或可以交付，也不改变原 Decision。

### 资源

- 样本只读清单，可预览输入与期望字段。
- 算法列出搜索循环、recipe 与提案策略；页面不新建算法。
- 探索与验证执行包可从资源跳回对应分区恢复。

### 配置管理

在「实验 → 新建与探索 → 配置管理」读取全局配置与既有 recipe：

- 字段表单展示实际值与默认值；每个字段带「是什么 / 作用 / 修改影响」悬停说明。
- 支持校验、保存与冲突检测（文件在打开后被改过时拒绝覆盖）；保存前会备份。
- 可切到原文模式；改表单后保存会重排 YAML 且不保留注释。

## 安装与本地开发

安装：

```
plugin_manager install_bundle(target: "<本目录绝对路径>")
```

或桌面版自带 CLI：

```
<DSH 安装目录>/runtime/cli/bin/dsh plugin --profile desktop add "<本目录绝对路径>"
```

本包已作为 link 安装到当前 profile；改客户端源码后 bump `package.json` 的 `version`，重新启用 bundle 或刷新页面。host 半的新增 RPC 路由在进程启动时装载，必要时重启 DSH Desktop。

不装 DSH 也能在浏览器里跑真实 host 与 Python 桥：

```
node dsh-plugins/dsh-rsi-observatory/dev/serve.mjs --port 8765
```

替身复用 `host/index.js` 的 `apply()` 与同一组桥脚本，只把 shell / webServer 换成 Node 实现；数据读写都在本检出的 `.s2-replay/evolve`。替身页面的 React 从 CDN 取；离线环境请用真实 DSH 宿主验收。

## 验证

```
python -m unittest tests.self_evolution.test_rsi_observatory tests.self_evolution.test_rsi_prep \
  tests.self_evolution.test_workbench_attribution tests.self_evolution.test_workbench_views -v
node dsh-plugins/dsh-rsi-observatory/test/host.test.mjs
node dsh-plugins/dsh-rsi-observatory/test/client.test.mjs
node dsh-plugins/dsh-rsi-observatory/test/workbench-smoke-run.mjs
python scripts/rsi_observatory.py proposals --json
python scripts/rsi_observatory.py proposal --proposal <P-id> --json
python scripts/rsi_prep.py bootstrap --base .s2-replay/evolve
```

浏览器里的排版、亮暗主题与真实宿主交互仍要在真机看一次；测试覆盖加载、注册、首屏文本、纯函数与失败路径。冒烟入口在临时检出生成最小运行数据，不写入客户记录；宿主、客户端单测与冒烟都随 `kb-checks.yml` 的 `panel-checks` 运行。冒烟场景覆盖验证记录与详情、样本和判定文件摘要校验、双实验对比、帕累托方向与排除原因，以及归因建议跳转、Trace 分页与刷新对账；单元测试另外覆盖旧记录、缺失数据、版本变化、指标方向、不可比实验与访问限制。

## 已知限制

- 真实验证执行仍需要 runner、judge 与诊断模型；页面只生成执行包与指令，不直接跑评测。
- 全自动执行尚未在页面开放：需要部署方提供目标评估器与优化 Worker 命令，并持续调用 `experiment arms drive` 推进已初始化的实验；页面当前可观察、审批、暂停和恢复运行，并在半自动启动时创建会话。
- 历史记录缺少固定基线和已核验 Git 补丁时只读展示；请从原建议重新生成实际修改。
- 版本树只展示记录里的快照与显式 `parent`，不推断派生关系；旧记录没有 `parent` 时显示未记录。
- 旧搜索记录没有 `trace_name` 时用 `purpose` / `component` 作短名；不会回填新名称。
- 保存配置会重排 YAML 并丢注释；需要保留注释时用原文模式只改值。
- 执行包恢复只在当前检出有效；换检出或换 `repo` 后旧包不会自动合并。
- 旧 `validation-save` / `validation-task` 动作保留给历史调用；新页面使用 `validation-package` 系列。
- 远端样本池、远端扩展接口与在线评估只保留接口设计，不在本插件实现连接、认证、同步或存储。
- 判定文件与样本只提供按事件摘要和目录范围校验的预览；不保存完整历史文件存档，也不提供代码编辑器或动态评分插件机制。
- 判定文件摘要按现有保守口径参与帕累托可比性；它包含本次判定结果，摘要不同的记录会被排除，区分协议身份与结果身份需另行评审。


## Proposal 修改产物契约

正式 Proposal 绑定固定 Base Commit 和实际 Git Patch。改动内容变化后产生不同编号；从已有提案发起任务时保存父提案编号。归因建议和算法搜索的文本候选仍可作为输入，只有实际生成修改并通过 Git 校验后才注册为正式 Proposal。

设计依据是 `docs/spec/design-principles.md` 的原则二、七、八、十和十一：用结构保存修改身份，能从补丁重现和回退，实验结果可核对，缺失字段保留未知。

### 检查发现与修改后的数据流

| 原有路径与问题 | 修改后的行为 |
|---|---|
| `proposals.py` 接受任意非空 Diff；任务要求只写 JSON，不修改仓库 | 工作台任务固定基线并创建隔离 worktree；导入从实际 Git 修改生成补丁，空改动或失败回复不注册 |
| `proposal_engine.py` 把单文件正文放进 `artifact.diff`，Archive 追加评分和执行状态 | 保留搜索内部 Candidate；正式对象只存摘要、来源、证据、父提案和固定补丁，实验状态归实验记录 |
| `candidate.py` 使用单文件替换；`git diff` 漏掉新文件 | 复用临时 Git index，完整采集 staged、unstaged、新增、删除和重命名；不改变 Agent 的 index |
| `flow.py` 执行时重写 Proposal Diff，Baseline 使用当前检出 | 从固定补丁产生 Candidate，Baseline 与 Candidate 分别在固定提交的隔离 worktree 中运行；执行后核对两边版本与内容 |
| `experiment_spec.py` / `experiment_session.py` 用来组合搜索算法 | 保留原搜索接口；已有 Proposal 直接走原 `pilot` / `flow` 对照验证，不重新选搜索算法 |
| Archive、实验快照和 RSIStore 重复保存修改与评分 | 正式对象与正式实验只写 RSIStore；实验引用 Proposal 编号、基线和补丁哈希，读取时关联原对象。旧 JSONL 搜索归档仍可读 |
| PR 只关联 head SHA，无法判断是否仍适用原实验 | 用本地 PR commit 的 Git tree 对照固定补丁产物；不匹配时显示原验证不适用，本地缺 commit 时显示未知 |
| EV Card 与实验通过 `card` / `ev_card` 关联 | 保留现有审计与授权入口，不新增第二份 EV Card 或审批状态机 |

```text
人工需求 / 归因建议 / 算法文本候选
  → Agent 任务 + 固定 Base Commit + 隔离 worktree
  → 实际修改 + 语法/范围检查 + 配套单测
  → 完整 Git Patch + SHA256 → 不可覆盖的 Proposal
                                     ├─ 原 pilot/flow → 多次独立实验记录
                                     └─ Patch 导出 → 隔离分支命令 → Draft PR 说明
```

`artifact` 保存 `base_rev`、`diff`、`sha256` 与基础检查结果。文件列表和修改行数从 Diff 读取，不另存一份。编号后缀由固定提交与补丁哈希生成；导入符号基线、哈希不符、无法应用或越界的补丁会失败。完整 Diff 默认折叠，详情还列出父子关系、基础检查、实验和 PR。

普通修改继续遵守 `REGIONS` 与 target 的原路径规则、文件类型及体积上限。配套测试只允许区域显式登记的 `test_paths`；当前 `tooling.source_fetch` 允许 `tests/test_src_fetch.py`、`tests/test_source_catalog.py` 和 `tests/test_src_fetch_scenarios.py`。这三个例外用于代码与测试一并交付，不开放整个测试目录，也不允许修改评分器或封存样本。其他区域如需新增配套测试，需先评审并登记具体路径。

### 生成与验证

1. 在「提案与交付 → 生成提案」填写需求和修改区域；选择归因结果或父提案都是可选项。
2. 把生成的任务交给 Agent。Agent 阅读任务中的证据和历史改进记录，在指定 worktree 修改并写回说明 JSON。Agent 失败时写出原因；页面不会把失败当作可验证对象。
3. 导入结果。导入器从 Git 生成补丁，在固定基线检查能否应用、路径权限和语法；修改了登记的测试文件时，在另一份隔离 worktree 执行测试，再核对测试没有改写修改产物。
4. 在详情查看摘要，按需展开完整 Diff 和基础检查；在「运行与验证」选择固定 Proposal 与评估样本，填写 runner、judge 与验收策略。模型、环境、重复次数与验收说明放在折叠区。
5. 执行生成的命令。重复运行使用不同输出目录，独立保存逐样本结果、样本哈希、执行预算、模型与环境输入及修改身份。这里复用原二元评分与配对判据；验收说明供审查，机器门限由原 policy 决定。模型或环境是否实际落实由执行 Agent 核对，不能从填写字段推断。
6. 刷新或重启页面。Proposal 与关联实验来自持久事件流；不会用新一次评分覆盖旧结果。

正式验证不修改补丁。执行 Agent 改写了 Baseline 或 Candidate 时拒绝记录验证结论。复用 Baseline 输出时必须有与固定提交一致的 `baseline.json`，缺失版本证明的旧缓存不能使用。仅作 `--dry-run` 预检时必须使用不同输出目录，不能直接复用预检已创建的目录正式执行。

### 导出与 PR

详情的「导出补丁与手动关联 PR」保留原始补丁、审查说明和隔离分支命令作为备用入口。导出的命令不会自动执行。主入口「创建 PR」读取本地目标配置并生成 Agent 指令；用户发送指令后由 Agent 检查、撰写文案并执行提交。没有实验时说明标注尚未实验验证；有实验时列出验证次数，并要求审查具体结论，不把有记录解释成通过。

备用的手动关联入口接受仓库、编号和完整 head commit，需先 fetch 该 commit。Agent 按目标平台查询已有 PR / MR，核对当前 head/base 后返回查看链接。交付记录是已查询版本的快照，不是实时监控。

### 历史记录迁移

历史记录继续可读；缺少真实补丁、基线或哈希时标为未知，不推造版本。旧自然语言建议不能直接验证或交付。可从原建议生成新的任务；旧单文件 Candidate 通过 CLI `experiment flow` 时，会在固定基线的临时 worktree 实际应用、生成并核验补丁，再注册新对象。

删除的旧机制包括：工作台从 `old_text/new_text` 猜造 Diff、实验执行时改写 Diff、正式 Proposal 内覆盖评分和工作区状态、正式实验再写一份 `experiments.jsonl`、验证执行包重复保存同一份 `proposal-record.json`。算法内部的文本 Candidate、搜索循环、旧归档读侧、现有 EV Card 与原实验执行器保留。

### 可操作示例与验收

在新目录运行下面的示例。它创建独立的真实 Git 仓库，给重复读取相同不可变 key 的工具增加有界缓存及对应测试；不配置远端，不创建 PR。

```powershell
python examples/rsi-proposal-demo.py --output C:/temp/rsi-cache-proposal
```

示例通过工作台任务与导入生成 Proposal，实际执行工作台生成的两条验证命令，再导出同一份 Patch。每次重复读取都由 Python 真正执行：Baseline 底层读取两次，Candidate 一次；每条结果据此评分。`result.json` 给出 Proposal 编号、事件库、补丁和交付说明路径。查看历史对象可用：

```powershell
python scripts/rsi_observatory.py proposals --base C:/temp/rsi-cache-proposal/repo/.s2-replay/evolve --json
python scripts/rsi_observatory.py proposal --base C:/temp/rsi-cache-proposal/repo/.s2-replay/evolve --proposal <result.json 中的 proposalId> --json
```

该示例证明 Git 修改、实际执行与记录的一致性，不证明 NPU 或诊断模型上的泛化收益。真实诊断验证仍需提供相应模型、运行环境和已审查评估样本。

`tests/self_evolution/test_proposal_git.py` 使用真实临时 Git 仓库，覆盖人工/归因任务、含新增测试的多文件修改、重命名与删除、Patch 导出与逐文件重现、坏补丁与越界拒绝、两次真实执行、父子关系、固定身份、PR 版本变化、持久化后重新读取，以及工作台命令到 CLI 的完整路径。原算法与实验的回归测试继续运行。


## Diff、main 对比与确认交付

Diff 使用四列表格，共享新旧行号、符号和正文列宽。原组件四个元素只配三列 Grid，正文落入隐式行；现已修正 DOM 与列宽模型。每个文件独立显示路径和增删数，支持折叠，保留缩进和空格，默认不换行且可横向滚动，也可开启自动换行。大量文件时仅默认展开第一个，其余文件在展开时渲染正文，避免整个 main 比较阻塞页面。

「改动对比」提供 Baseline、本地 `refs/heads/main`、远端 main、已配置的上游 main 和其他 Proposal。远端优先采用 `fork`，否则采用 `origin`；上游优先采用 `upstream`，在同时配置 `fork` 与 `origin` 时采用 `origin`。本机其他已配置远端也各自列出 main 引用。下拉框显示实际远端名和提交摘要；这些含义不互换。手动刷新只更新对应远端跟踪引用，不移动本地 main，并记录获取时间；没有历史获取记录时显示未记录。

main 对比从原始固定补丁重建完整候选树，再计算所选 main 到候选树的差异。这份差异可能包含 main 后续演进的反向变化，因此页面同时提供「提案自身改动」与「main 相对提案基线的演进」两个折叠区。另用临时 Git index 检查原补丁能否应用，冲突显示文件和 Git 原因。对比不更改检出、原 Proposal 或已有实验，也不会自动 rebase。

详情的「验证提案」「创建 PR」「派生新提案」直接可见。验证会预选当前固定版本；派生会带入父提案与修改范围。导出补丁、版本信息、基础检查和手动关联放在折叠区。

### 创建 PR 验收步骤

1. 在详情点击「创建 PR」。页面读取本地分支跟踪、推送远端和远端默认分支；不访问 GitHub。无法确定的目标留空，不默认选择 upstream。
2. 从「目标远端」选择当前仓库的任一远端，或填写自定义仓库地址。页面列出全部远端的 fetch、push 地址，并提供本地缓存的分支建议；切换目标远端后带入该远端的默认分支，未知则留空。核对目标分支与来源远端；标题和正文由 Agent 根据最终真实改动生成。选择目标后显示平台能力：适配器是否存在、本机工具或 token 条件是否具备、是否支持原生创建。
3. 点击「生成 PR 指令」，使用「复制指令」或「新建对话并填入指令」。任务保存固定提案、原始补丁、与补丁身份匹配的实验记录快照及目标平台能力。缺少适配器、工具或 token 时仍可生成任务；状态查询条件就绪后再刷新。
4. Agent 检查目标平台认证、权限及已有 PR / MR，获取目标最新基线；需要修改补丁时先生成适配版本并重新验证。原补丁可直接应用但基线不同时，Draft 正文须明确新基线尚未验证。
5. Agent 在隔离工作区提交、推送并创建 Draft PR / MR，返回链接与实际检查结果，按平台能力登记关联。平台工具不可用时报告所缺条件；不能把缺少工具或认证解释为已创建成功。

原 GitHub 预览、确认创建及适配 API 保留，供已有调用兼容；当前页面主入口使用上述 Agent 任务流程。

### 搜索 Candidate 与正式 Proposal

「实验 → 新建与探索 → 最近产出的 Trace → 查看原文」列出原搜索评分。选择「查看原文」核对内容，选择「生成 Proposal」创建现有 Agent 修改任务；在「提案与交付」导入任务结果后，才会注册带固定 Git Patch 的正式 Proposal。候选列表显示已关联提案入口；提案详情的「Candidate 来源」可反查原文、算法、所属实验与运行，以及原搜索评分，并跳回对应候选。正式验证结论仍在关联实验中查看。

来源复用 `source.experiment_id`、`source.run_id`、`source.candidate_id`，增加原文 `text_digest` 和用于消除历史同名运行歧义的 `search_event_id`。原文只从既有搜索 state 读取，评分只从既有搜索记录读取，不在 Proposal 中重复保存。生成任务与导入时均核对原文哈希；来源被替换、目标区域不一致或匹配不唯一时拒绝转换。原文丢失时显示不可用，仍可查看原搜索记录中的算法与评分；历史来源缺少哈希时显示无法核对，不能补造历史证明。

人工及归因提案不需要搜索 Candidate。实验执行的 Candidate 继续从正式 Proposal 的固定 Artifact 派生，允许搜索建议经 Agent 修改为实际代码；原建议哈希与正式补丁哈希各自标识来源和验证对象。没有修改算法循环、算法候选存储或实验执行框架。

### Proposal PR 追踪

工作台与 Copilot 共用 `scripts/platforms/` 的域名适配器及逐条刷新流程，部署侧可在 `ASCEND_SLEUTH_PLATFORM_DIR` 指定的绝对目录补充适配器。私有域名的有效 PR/MR 链接可先登记；没有对应适配器时，该条显示状态未知与缺少适配器，其他记录继续刷新。私有部署需要按实际域名配置适配器，不能仅凭链接路径猜平台。损坏链接的登记错误也单独显示，不中断整批刷新。

#### 仓库外平台适配器

把 `ASCEND_SLEUTH_PLATFORM_DIR` 设为部署机器上的绝对目录，目录第一层放与 `scripts/platforms/` 同契约的 `.yaml` 或 `.py` 文件。加载只读该目录第一层，不递归、不自动发现站点；未设置时与内置目录行为一致。外部项与内置项 ID 或域名冲突时保留内置项，冲突项标为不可用并显示原因；单个损坏清单不影响其他平台。外部 HTTP YAML 只允许 HTTPS，重定向限制在同源；Python 适配器是受信任的本地部署代码，不能从 MR 内容或任务输出自动加载。

能力分三层显示：适配器存在且清单可用、本机工具或 token 条件已具备、实际认证与权限已验证。`status_supported` 表示第一层，`status_ready` 表示第二层，`native_delivery_supported` 首期只对受支持的 GitHub 路径为真，`agent_delivery_supported` 对任意远端为真。缺工具或 token 时显示缺失条件，仍可生成 Agent 任务；没有适配器时保留链接与历史状态。旧的 `proposal-pr-preview` / `proposal-pr-create` 对非原生平台返回 Agent 降级结果，不进入 GitHub CLI。

安装后可用 `python3 scripts/pr_status.py --root . --list-platforms` 核对加载结果，再用 `--selftest <id>` 检查适配器自检；这两步不访问网络。部署侧 Python 适配器用参数数组启动已安装的 CLI，不把 token 写入参数、任务快照或公共配置。

创建 PR 成功时自动登记到现有 PR 台账；详情的备用入口也可关联 GitHub、GitLab 等已配置平台的 PR/MR 链接，不需要手填 Head Commit。提案一览显示 PR 状态，支持状态过滤和批量刷新；详情的「PR 追踪」显示历史 PR、Review、CI 与刷新按钮。展开后查看目标分支、冲突、查询时间、Head/Base 和对应的固定 Proposal，关联按钮可反查提案。

实时平台信息只写既有 `postmortems/inbox/.groom/pr-state.json`。其中 `prs` 保持原草稿语义，`tracked_prs` 按平台、host、仓库和 PR 编号登记非草稿引用；Proposal 不进入 groom 草稿队列。RSIStore 的交付事件只保留关联键、固定 Proposal 引用、当时的交付 Head/Base 等审查事实，不在每次刷新时追加实时状态副本。同一 PR 被多个 Proposal 或草稿引用时，共用一次平台查询；URL 大小写、HTTP/HTTPS 与查询参数别名不重复查询。

`pr_status --check-all` 与手动刷新复用同一查询批次、并发上限、平台适配器和 CAS 写入。后台接入 Copilot 已有知识库检查定时器，跟随既有提醒开关、间隔和权限配置；离线配置与关闭检查时不启动后台 PR 网络查询。只加载 RSI 插件时仍可手动刷新，不另装定时器。GitHub 适配器扩展 Draft、Review、CI、冲突与 Head/Base；其他平台未提供的字段显示未知。查询失败保留已确认值和最后成功时间，单独显示错误与本次尝试时间。

刷新会从平台 Commit 读取实际 Git 修改，在临时索引中检查固定补丁；不切换分支、不 rebase、不覆盖文件。缺少本地提交时只从明确关联的本地远端或唯一匹配 PR 主机与仓库路径的已配置克隆地址获取；找不到唯一地址时保留平台状态并单独标注补丁一致性尚未确认，不拼造 HTTPS 地址。PR 已合入时复用先前核对的比较基线，避免重复应用补丁造成误判。代码一致、当前目标基线等于原固定基线、Head 完整文件树等于实验 Candidate 且存在对应实验记录时，原结论才仍适用。Head 只有提交元信息变化时不会误判代码变化；代码变化、新基线或证据不足分别提示重新验证、新基线尚未验证或尚未确认。Merged 和 CI 通过均不会生成实验验证通过结论。

验收使用真实临时 Git 仓库检查补丁、分支、main 演进、合并、Head 变化和版本一致性；外部适配器加载、冲突隔离、能力字段、Agent 降级、Git 地址来源与凭据脱敏也由临时目录和隔离响应覆盖，没有创建业务测试 PR。开发宿主可用 `--root <临时仓库>` 指定隔离数据目录，页面仍加载同一客户端与 Host 桥。
