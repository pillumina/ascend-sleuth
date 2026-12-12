# 实验台（dsh-rsi-observatory）

DSH 插件：左侧栏一个「实验台」图标，主区一整页。它读取受控实验、算法试跑与运行登记，提供
本地实验准备、样本与算法资源入口，并支持从历史记录里选两条做横向对比。

- **查看只读**：实验、试跑与事件只从 RSIStore 读；运行登记与 state 只读实验配置包里的文件。
- **准备写在授权检出内**：只写 `sleuth.config.yaml`、既有 `config/rsi/recipes/*.yaml`
  与运行时 `.s2-replay/evolve/workspace/{prep,backups,locks,validation,attributions}`。不写 `knowledge/`、`proposals/`、
  `traces/`，也不写公共静态页。
- **数据只来自 RSIStore 与实验配置包**：host 经 shell 跑 `scripts/rsi_observatory.py` 与
  `scripts/rsi_prep.py`；插件不读 `rsi-events.jsonl`，也不读 `proposals.jsonl` /
  `conclusions.jsonl` / `experiments.jsonl` 这些投影。
- **独立安装**：装在 DSH profile 里，与本仓其它面板包分开登记，卸载即消失。

## 页面

| 区域 | 内容 |
|---|---|
| 开始 | 默认页。按实验人员的问题给入口（有 Trace 想知道改哪里、已知道改什么、找材料、看过程、看 Proposal、比较、从历史版本继续），每个入口落到下面某个视图；下方列最近四条运行 |
| 归因分析 | 归因是可选前置步骤。Trace 列表带 header 里已记录的来源与版本（`kb_rev`、dirty、model、平台、框架、负载类型），可信程度按 #670 的三档标注（现场核过 / 工程师说过 / 推断），缺的写未记录。「用已记录的归因分析」只读 trace 里的 attribution 事件；没有事件时交给 Agent：生成任务卡、新建会话填入，Agent 把 `rsi.apply_attribution` 形状的 JSON 写到运行时 inbox，页面「导入 Agent 结果」时复用同一校验并重核 trace 摘要。结果卡先用中文解释发生了什么、建议怎么改、希望有什么帮助及还不能确定什么；区域代号、文件、完整建议与引文核对细节折叠查看，Agent 结果标「需要人复核」。旧结果保留原文，可重新分析生成通俗解释；「用这个区域新建实验」把区域与归因引用带进新建实验，生成时校验并把归因材料写进 manifest |
| 运行记录 | 顶部整宽「运行记录」区块：标题带条数，筛选「全部 / 算法试跑 / 验证实验 / 进行中」放在标题行；下面四列表（类型 / 记录 / 结果 / 时间），一行一条，纵向滚动，点行看详情。标题右侧「?」展开算法试跑、验证实验、进行中与证据不足的术语说明；模式 tab、筛选 chip、记录类型与对比选择器带悬停说明。算法试跑给运行身份、停止原因、primary score 与 candidate 数；验证实验给提案号、target 与判定；进行中给算法、阶段、current arm、当前动作、决策数与开始时间，预算写成文字上限 |
| 进行中 | 来自实验配置包里的运行登记（执行实验的 Agent 跑 `arms init` 写入 state 路径与实验配置包 id），Agent 跑完 `arms result` 写记录后自动转为算法试跑；面板只读状态，不驱动状态机 |
| 验证实验 | 从算法试跑选来源记录与 candidate，优先从搜索 state 读候选正文；读不到时按页内指引粘贴，并用 sha256 与 `text_digest` 比对。页面先按长度与目标文件比例区分“完整替换文本 / 搜索短提示”：完整文本走自动 proposal（`old_text` 取来源提交的目标文件，用户确认后生成）；短提示不直接当补丁，而是生成扩写任务，让 Agent 读目标文件写出完整 `proposal.json`，页面再读回展示 diff 并让用户确认。之后选 evaluation active 样本、输出目录，judge / runner / policy 可留空，生成 `validation.json` 与指令，再用「新建会话并填入指令」交给 Agent 跑 `experiment flow`。面板不直接执行 runner 或 judge |
| 概览 | 最上方是改动摘要卡：改了哪些文件的哪一段（取自 Diff 的 hunk 与上下文标题）、依据、预期收益（标「未经验证」）与实际评估（只取已记录判定）；其后是判定摘要、七阶段派生视图、判定卡（原因、配对 b/c/n、p 值、alpha_eff、成本、约束）、来源与评分（评分定义、来源三元组、PR 快照、未记录项）、执行与回滚 |
| 算法试跑 | 演进过程：每个实验臂按 parent 画候选谱系，方块是逐样本得分，标最终最优 / Pareto / 当前活动候选，给选择器、生成阶段、预算用量与停止原因；搜索后额外评估单独一行，样本参与过搜索时明说不独立。Pareto、接受次数、额外评估等指标可展开「是什么 / 怎么算 / 为什么重要 / 如何影响选择」。其后是「这次实验能信几分」：材料、知识库版本、算法、模型、评分定义、种子、改动、结论逐项标已记录 / 部分 / 未记录。候选明细表与原始阶段字段折叠 |
| 事件 | `history()` 的事件流，按 kind 过滤，点开看原始 `data`（长字符串按 4KB 截断） |
| 对比 | 「能否判断差异显著」：只有两条验证记录、评分定义一致、逐样本集合与内容摘要一致时才给配对差值的置信区间（0/1 评分再给单侧精确 McNemar p），否则列出不能判断的原因；结果表每个指标可展开说明。选两条历史记录（算法试跑或验证实验）做横向比较。条件表按算法、配置参数、Seed、数据集、实验材料、约束与评分判定分组，优先读各自的实验配置包，没有实验配置包时回退到事件里的 `spec_snapshot` / `config_snapshot`；不同项加深底色，来源标「实验配置包快照 / 记录快照 / 未记录」。结果表复用 RSI 已登记的指标与记录读数（Score、Case Hit、Root Cause、Fix、Safety、Routing、Follow-ups、tokens、调用次数、耗时、配对 b/c/n 等），给原始值与差值、变化率；柱状图画两次读数，折线图画共同样本分数与 candidate 得分序列。缺失或不可比的指标单独列出，不推算 |
| 新建实验 | 五步：算法与目标、配置、种子、样本、检查与生成。顶部「从实验配置包恢复」列出最近 10 个本地实验配置包；应用只还原草稿，不自动生成。算法下拉分「搜索循环」与「非原生策略」；原生循环生成 `experiment.yaml`、`seed.txt`、`policy.yaml`、`protocol.md`、`AGENT-TASK.md`、`effective-config.json`、`manifest.json`，非原生策略只生成独立任务卡与场景文件，不生成 `ExperimentSpec`。生成后只给一条完整执行指令：可新建对话 Session 并填入其输入框，也可复制；页面不再提供建实验状态、取下一个动作、回写 evaluate/reflect/merge/optimize 结果等逐步按钮 |
| 资源管理 | 样本一览（id、用途/状态、来源库，可预览）、算法一览（搜索循环 + proposal policy；AlphaEvolve 标 `proposal policy / non-native`）与实验配置包一览（id、类型、创建时间、算法/策略、target、状态；可看概览或应用到新建实验）；「接入样本」生成 `sample` 命令、「接入算法」生成给 agent 的任务卡，都只填入输入框，不写库、不改代码 |

阶段是**派生视图**：验证记录是 `attribute` / `select_region` / `select_candidate` / `propose` /
`execute` / `judge` / `gate` 七段；搜索记录是 `dataset` / `budget` / `candidates` / `stop` 四段。
只有 store 事件里能找到对应字段的才标「有记录」，其余标「无记录」。实验事件没有逐阶段时间，
所以这里不画时间线。

## 数据与失败路径

| 情况 | 界面 |
|---|---|
| store 为空 | 「还没有实验记录」+ 数据源（backend/path）+ 刷新 |
| 没有 shell 服务 | `E_NO_SHELL`：当前宿主不提供命令执行 |
| 找不到含桥脚本的检出 | `E_NO_REPO`：在 `config.repo` 填绝对路径，或从该检出开会话 |
| 没有 Python 3 | `E_NO_PYTHON`：列出试过的 `python3 / python / py -3` |
| 缺 PyYAML | `E_PYTHON_DEPS`：给安装命令 |
| JSONL 有一行坏 / 未知后端 | `E_STORE`：保留路径与 `RecordError` 原文，整页错误态 |
| 找不到某条实验 | `E_NOT_FOUND`（桥脚本退出码 4） |
| 准备脚本失败 | `E_PREP`：保留 stdout/stderr 原文；业务错误在返回 JSON 的 `ok:false` 与 `errors` 里 |

`read()` 是全量读取并逐条校验事件，一行坏就整份读不出；此时不渲染半份数据，避免把缺行读成「没有这条」。

## 安装

```
plugin_manager install_bundle(target: "<本目录绝对路径>")
```

或桌面版自带 CLI：

```
<DSH 安装目录>/runtime/cli/bin/dsh plugin --profile desktop add "<本目录绝对路径>"
```

装完刷新页面；侧栏图标没出现时重启 DSH Desktop（host 半的 RPC 路由在进程启动时装载）。
本包暂不加入 `scripts/lib/panel_desktop.js` 的 `PANEL_PACKAGES`，所以 `panel_install.js --all`
不会装它；要进默认四包之外的安装路，另开改动。

## 配置

`apply(ctx, config)` 读三个可选键，写在 `cordis.patch.yml` 的 `config` 段：

| 键 | 默认 | 用途 |
|---|---|---|
| `repo` | 会话工作区 candidate 里第一个含桥脚本的检出 | 直接指定仓库根；查看与准备都绑定该检出的 `.s2-replay/evolve` |
| `python` | 自动探测 `python3` / `python` / `py -3` | 指定解释器 |
| `cacheTtlMs` | `30000` | 结果复用窗口；界面「刷新」带 `refresh:true` 绕过 |

本包没有导出 `Config` schema，键不做类型校验；取值不合法时按默认值退化。

## 只读边界

- host 只注册 `/rsi-observatory` 的 prefix RPC 路由，客户端只调用 `rsi-list`、`rsi-detail`、
  `rsi-compare` 与 `rsi-prep`。
- 查看桥脚本只接受 `list`、`detail` 与 `compare`，`experimentId` / `experimentA` /
  `experimentB` 在 host 先按 `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$` 校验，再以固定参数拼进命令行；
  两条对比记录必须不同。
- 准备动作在 host 先过白名单（`traces` / `attribute` / `attributions` / `attribution-task` /
  `attribution-import` / `proposal-compare` / `candidate-fork` / `bootstrap` / `read` / `validate` / `save` / `seed-files` /
  `seed-slice` / `effective` / `materials` / `protocol` / `generate` / `preps` / `prep-load` /
  `runs` / `candidate-read` / `validation-save` / `validation-task` / `validation-read` /
  `validation-finalize`），payload 写临时文件后交给
  `scripts/rsi_prep.py`，不把多行配置拼进命令行。
- `candidate-read` 只读搜索 state 与来源提交的目标文件；`validation-save` 只写运行时
  `workspace/validation/<id>/` 的 proposal、validation 与 AGENT-TASK，不执行 runner/judge。
- 保存只接受 `sleuth.config.yaml` 与已存在的 recipe 文件；服务端校验、sha 冲突检测与备份都在
  `scripts/rsi_prep.py` 里，host 不做第二套校验。
- 不写 `knowledge/`、`postmortems/`、`proposals/`、`traces/`，也不写 store 与公共静态页。

## 本地开发与验收

不装 DSH 也能在浏览器里跑真实的 host 与 client：

```
node dsh-plugins/dsh-rsi-observatory/dev/serve.mjs --port 8765
```

替身复用 `host/index.js` 的 `apply()` 与同一组 Python 桥，只把 DSH 的 shell / webServer 换成
Node 实现；数据读写都在本检出的 `.s2-replay/evolve`，所以在 worktree 里起就与主检出隔离。
「新建会话」没有真实 Agent，指令显示在页面右下角，供人工复制。

## 验证

```
python3 -m unittest tests.self_evolution.test_rsi_observatory tests.self_evolution.test_rsi_prep \
  tests.self_evolution.test_workbench_attribution tests.self_evolution.test_workbench_views -v
node dsh-plugins/dsh-rsi-observatory/test/host.test.mjs
node dsh-plugins/dsh-rsi-observatory/test/client.test.mjs
python3 scripts/rsi_observatory.py list --json
python3 scripts/rsi_observatory.py compare --experiment <A> --experiment <B> --json
python3 scripts/rsi_prep.py bootstrap
```

前三条不需要 DSH；后三条在真实仓库上跑一次，确认本机 store、对比桥、配置与准备桥可用。浏览器里的
排版、亮暗主题与交互仍要在真机看一眼，测试只覆盖加载、注册、渲染文本与失败路径。

## 版本迭代

没有构建步骤：`lib/client.js` 就是客户端源码，`host/index.js` 就是 host 源码。改源码后 bump
`package.json` 的 `version`，按原路重装；同版本重装不会换产物。

## 已知限制

- 第一版不做 candidate 交接：界面上没有「验证 candidate」入口，交接命令仍由实验配置包的 `AGENT-TASK.md` 给出；验证明细里把内嵌的改动显示为「改动内容」（diff、预期、风险、回滚）。
- 验证页的候选正文不是每条记录都有：搜索记录只存 `text_digest`，部分循环的 state 有 `candidates[].text`；读不到时页面要求粘贴，并按摘要阻断不一致的内容。`old_text` 目前只对 skill 区域或唯一的单文件区域自动取来源提交的文件；其它区域会报错，不猜文件。
- 候选正文可能是搜索短提示而不是完整替换文本（例如 `better routing text`）。页面按长度比例分类：短提示不直接生成 proposal，而是生成扩写任务，由 Agent 写 `proposal.json`；页面读回并让用户确认后，才生成验证指令。扩写候选记为 `derivedFromHint`，不沿用原 `text_digest`。
- 验证页仍由 Agent 执行 `experiment flow`：页面只生成 proposal/validation/指令，不直接跑 runner/judge；judge/runner/policy 未填时由 Agent 在会话里补。
- 面板不驱动实验状态机：不提供「建实验状态」「取下一个动作」「回写 evaluate/reflect」等按钮；底层 `experiment arms init/next/apply/result` 仍保留，由新建对话里的 Agent 执行。生成实验配置包后只提供「新建会话并填入指令」和「复制完整指令」；按实验配置包所在目录匹配已注册工作区，找不到时只复制，不把会话建到错误目录；没有 `uiWorkspace` 服务时同样退回复制，不把指令写进当前会话。
- 进行中的运行靠实验配置包里的 `run.json` 登记；直接手写 spec 起的运行（不经实验配置包）不会出现在列表里。
- 逐样本成绩来自验证记录的 `baseline.per_sample` / `candidate.per_sample`；旧记录没有这两个字段时
  只显示已有字段，不做 baseline 表。
- 搜索记录只含 candidate pool、停止原因、预算与消耗，不含逐样本评分；它和验证记录分开列出，不合并成一次
  结论。旧记录没有 `phase` 时按验证记录显示。
- 验证记录现在带独立 `run_id`；旧记录可能复用 `experiment_id`，页面用 `event_id` 区分行，并在
  `gaps` 里标 `id_collision`。
- 事件里嵌着完整 proposal，`artifact.diff` 可能很大；桥脚本把单字符串截到 4000 字符并标
  `truncated`，详情页没有分页。
- 对比的条件优先读当前检出 `.s2-replay/evolve/workspace/prep/<实验 id>/` 的同名实验配置包；包不在时
  回退到事件里的 `spec_snapshot` / `config_snapshot`，再缺就标「未记录」。实验配置包的文件摘要与
  `manifest.json` 不一致时仍展示实验配置包内文件，但把 `prep_integrity` 标出来；实验配置包 spec 与事件
  `spec_snapshot` 的条件字段不一致时标 `spec_snapshot`，条件仍优先展示实验配置包内容。
- 对比差值只是 B − A，变化率按 |A| 计算；评分定义、判定文件或阶段不一致时，差值只作算术参考，
  可比性由 `comparability.checks` 列出。成本、token、调用次数按各自记录口径展示，不换算成同一预算。
- 逐样本折线只画共同样本，candidate 折线按各自记录顺序画，两者都不补点、不对齐迭代。
- 准备页生成单 arm（可选加 baseline）`ExperimentSpec`；自定义 multi-arm 仍要手写 spec。
- 搜索循环包含 baseline/gepa/loo/skillopt/reapo；主算法下拉只列 `kind=search` 的循环，baseline 只作 control arm，LOO 审计暂不进入新建实验。AlphaEvolve 是提案搜索策略，不是 arms 的 arm，准备页把它列在「非原生策略」组，选中后只生成任务卡、场景文件与一条完整执行指令。
- 只编辑既有 recipe，不新建 recipe；新 recipe 走仓库文件与 PR。
- 材料状态按 LoopSpec 与 Spec 校验推导，不是 Workspace 的算法材料声明，粒度更粗。
- 样本与算法在资源管理页只读：样本导入走 `evolve sample` 命令，算法接入按 `skills/integrate-algorithm` 改代码；页面只生成命令与任务卡。
- 样本文件不存 train/dev/eval，角色是实验级绑定；资源管理页不按角色筛选。
- 交接命令的 `--samples` 是样本文件路径；pilot 只接受 `purpose: evaluation`，core 里的 regression 样本不能直接交接。
- 生成实验配置包写当前检出的运行时目录；换检出或换 `repo` 后，旧实验配置包的记录不会自动合并。
- 实验配置包列表只扫当前检出的 `.s2-replay/evolve/workspace/prep/`；损坏或缺文件的实验配置包会列出但不可应用。
- 应用实验配置包只还原草稿并生成新的实验名（`<旧 id>-reuse-<YYYYMMDD-HHMM>`），不自动生成、不开跑；旧实验配置包的 goal/userRules 若没写进 manifest，载入后为空。
- AlphaEvolve 的策略型与实验型实验配置包同列；应用后还原 `scenarioPath` 与策略，生成新的任务卡，不走 `ExperimentSpec`。

## 界面目标

- 信息层级：实验标题说明“哪条 candidate、解决哪个问题”；摘要先给结论、样本、成本、回滚，再展开七个实验环节。试跑页只讲 candidate 与停止原因，不出现判定卡或逐样本表。进行中页只讲阶段、current arm、下一步与预算上限。对比页先给两条记录的身份与快照来源，再按条件组、结果指标、图表、缺失项展开。
- 执行入口：实验配置包生成后只给一条完整执行指令，主按钮「新建会话并填入指令」、次按钮「复制完整指令」；不出现「建实验状态」「取下一个动作」「回写 evaluate」等逐步按钮。进行中页只读状态，不提供下一步命令。
- 数据准确（对比）：条件值来自各自实验配置包或事件快照；缺失值写「未记录」，不按当前配置补；差值标方向，变化率在 A 为 0 时留空；图表缺一侧就不画那一根柱或那一段线。
- 数据准确：逐样本表显示问题标题、独立评审的判定标准和baseline/candidate 变化，使用 `table`/`caption`/`scope`；长 diff 默认折叠，显示文件数与增删行数。
- 响应式：主布局按容器宽度在 860px 切单列；运行记录表在 860px 以下改为两行式行、不再横向滚动；560px 把逐样本表改为堆叠卡片。
- 可读性：数字使用 tabular-nums；时间、耗时、tokens 按人读单位显示；不使用只对作者有意义的缩写。
- 可访问性：焦点环、键盘可滚动表格、语义化表头、`prefers-reduced-motion` 下不加过渡。
- 视觉：浅色/深色都使用 DSH 主题变量；卡片、侧栏、状态 pill 统一圆角与细边框。

已知边界：视觉在静态预览与 client 测试里检查，真实宿主仍需重启后逐屏看；旧记录没有逐样本分数时只显示已有字段。
