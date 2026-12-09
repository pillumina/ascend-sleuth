# 实验台（dsh-rsi-observatory）

DSH 插件：左侧栏一个「实验台」图标，主区一整页。它读取受控实验、算法试跑与运行登记，并提供
本地实验准备、样本与算法资源入口。

- **查看只读**：实验、试跑与事件只从 RSIStore 读；运行登记与 state 只读准备包里的文件。
- **准备写在授权检出内**：只写 `sleuth.config.yaml`、既有 `config/rsi/recipes/*.yaml`
  与运行时 `.s2-replay/evolve/workspace/{prep,backups,locks}`。不写 `knowledge/`、`proposals/`、
  `traces/`，也不写公共静态页。
- **数据只来自 RSIStore 与准备包**：host 经 shell 跑 `scripts/rsi_observatory.py` 与
  `scripts/rsi_prep.py`；插件不读 `rsi-events.jsonl`，也不读 `proposals.jsonl` /
  `conclusions.jsonl` / `experiments.jsonl` 这些投影。
- **独立安装**：装在 DSH profile 里，与本仓其它面板包分开登记，卸载即消失。

## 页面

| 区域 | 内容 |
|---|---|
| 运行记录 | 一个列表，筛选「全部 / 算法试跑 / 验证实验 / 进行中」。算法试跑给运行身份、停止原因、primary score 与 candidate 数；验证实验给提案号、target 与判定；进行中给算法、阶段、current arm、下一步动作、决策数与开始时间，预算写成文字上限 |
| 进行中 | 来自准备包里的运行登记（`arms init` 写入 state 路径与准备包 id），跑完 `arms result` 写记录后自动转为算法试跑 |
| 概览 | 判定摘要、七阶段派生视图、判定卡（原因、配对 b/c/n、p 值、alpha_eff、成本、约束）、来源与评分（评分定义、来源三元组、PR 快照、未记录项）、执行与回滚 |
| 算法试跑 | 停止原因、candidate pool（arm、parent candidate、均分、文本摘要）、数据集与消耗；不显示判定卡 |
| 事件 | `history()` 的事件流，按 kind 过滤，点开看原始 `data`（长字符串按 4KB 截断） |
| 新建实验 | 五步：算法与目标、配置、种子、样本、检查与生成。顶部「从准备包恢复」列出最近 10 个本地包；应用只还原草稿，不自动生成。算法下拉分「搜索循环」与「非原生策略」；原生循环生成 `experiment.yaml`、`seed.txt`、`policy.yaml`、`protocol.md`、`AGENT-TASK.md`、`effective-config.json`、`manifest.json`，非原生策略只生成独立命令与任务卡，不生成 `ExperimentSpec`。每条命令可一键填入输入框 |
| 资源管理 | 样本一览（id、用途/状态、来源库，可预览）、算法一览（搜索循环 + proposal policy；AlphaEvolve 标 `proposal policy / non-native`）与准备包一览（id、类型、创建时间、算法/策略、target、状态；可看概览或应用到新建实验）；「接入样本」生成 `sample` 命令、「接入算法」生成给 agent 的任务卡，都只填入输入框，不写库、不改代码 |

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

- host 只注册 `/rsi-observatory` 的 prefix RPC 路由，客户端只调用 `rsi-list`、`rsi-detail` 与 `rsi-prep`。
- 查看桥脚本只接受 `list` 与 `detail`，`experimentId` 在 host 先按
  `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$` 校验，再以固定参数拼进命令行。
- 准备动作在 host 先过白名单（`bootstrap` / `read` / `validate` / `save` / `seed-files` /
  `seed-slice` / `effective` / `materials` / `protocol` / `generate` / `runs`），payload 写临时文件后交给
  `scripts/rsi_prep.py`，不把多行配置拼进命令行。
- 保存只接受 `sleuth.config.yaml` 与已存在的 recipe 文件；服务端校验、sha 冲突检测与备份都在
  `scripts/rsi_prep.py` 里，host 不做第二套校验。
- 不写 `knowledge/`、`postmortems/`、`proposals/`、`traces/`，也不写 store 与公共静态页。

## 验证

```
python3 -m unittest tests.self_evolution.test_rsi_observatory tests.self_evolution.test_rsi_prep -v
node dsh-plugins/dsh-rsi-observatory/test/host.test.mjs
node dsh-plugins/dsh-rsi-observatory/test/client.test.mjs
python3 scripts/rsi_observatory.py list --json
python3 scripts/rsi_prep.py bootstrap
```

前三条不需要 DSH；后两条在真实仓库上跑一次，确认本机 store、配置与准备桥可用。浏览器里的排版、
亮暗主题与交互仍要在真机看一眼，测试只覆盖加载、注册、渲染文本与失败路径。

## 版本迭代

没有构建步骤：`lib/client.js` 就是客户端源码，`host/index.js` 就是 host 源码。改源码后 bump
`package.json` 的 `version`，按原路重装；同版本重装不会换产物。

## 已知限制

- 第一版不做 candidate 交接：界面上没有「验证 candidate」入口，交接命令仍由准备包的 `AGENT-TASK.md` 给出；验证明细里把内嵌的改动显示为「改动内容」（diff、预期、风险、回滚）。
- 进行中的运行靠准备包里的 `run.json` 登记；直接手写 spec 起的运行（不经准备包）不会出现在列表里。
- 逐样本成绩来自验证记录的 `baseline.per_sample` / `candidate.per_sample`；旧记录没有这两个字段时
  只显示已有字段，不做 baseline 表。
- 搜索记录只含 candidate pool、停止原因、预算与消耗，不含逐样本评分；它和验证记录分开列出，不合并成一次
  结论。旧记录没有 `phase` 时按验证记录显示。
- 验证记录现在带独立 `run_id`；旧记录可能复用 `experiment_id`，页面用 `event_id` 区分行，并在
  `gaps` 里标 `id_collision`。
- 事件里嵌着完整 proposal，`artifact.diff` 可能很大；桥脚本把单字符串截到 4000 字符并标
  `truncated`，详情页没有分页。
- 准备页生成单 arm（可选加 baseline）`ExperimentSpec`；自定义 multi-arm 仍要手写 spec。
- 搜索循环包含 baseline/gepa/loo/skillopt/reapo；主算法下拉只列 `kind=search` 的循环，baseline 只作 control arm，LOO 审计暂不进入新建实验。AlphaEvolve 是提案搜索策略，不是 arms 的 arm，准备页把它列在「非原生策略」组，选中后只生成 `experiment search --policy alphaevolve` 命令与任务卡。
- 只编辑既有 recipe，不新建 recipe；新 recipe 走仓库文件与 PR。
- 材料状态按 LoopSpec 与 Spec 校验推导，不是 Workspace 的算法材料声明，粒度更粗。
- 样本与算法在资源管理页只读：样本导入走 `evolve sample` 命令，算法接入按 `skills/integrate-algorithm` 改代码；页面只生成命令与任务卡。
- 样本文件不存 train/dev/eval，角色是实验级绑定；资源管理页不按角色筛选。
- 交接命令的 `--samples` 是样本文件路径；pilot 只接受 `purpose: evaluation`，core 里的 regression 样本不能直接交接。
- 生成包写当前检出的运行时目录；换检出或换 `repo` 后，旧准备包的记录不会自动合并。
- 准备包列表只扫当前检出的 `.s2-replay/evolve/workspace/prep/`；损坏或缺文件的包会列出但不可应用。
- 应用准备包只还原草稿并生成新的实验名（`<旧 id>-reuse-<YYYYMMDD-HHMM>`），不自动生成、不开跑；旧包的 goal/userRules 若没写进 manifest，载入后为空。
- AlphaEvolve 的 policy 包与 experiment 包同列；应用后还原 `scenarioPath` 与策略，生成新的任务卡，不走 `ExperimentSpec`。

## 界面目标

- 信息层级：实验标题说明“哪条 candidate、解决哪个问题”；摘要先给结论、样本、成本、回滚，再展开七个实验环节。试跑页只讲 candidate 与停止原因，不出现判定卡或逐样本表。进行中页只讲阶段、current arm、下一步与预算上限。
- 数据准确：逐样本表显示问题标题、独立评审的判定标准和baseline/candidate 变化，使用 `table`/`caption`/`scope`；长 diff 默认折叠，显示文件数与增删行数。
- 响应式：主布局按容器宽度在 860px 切单列，在 560px 把逐样本表改为堆叠卡片。
- 可读性：数字使用 tabular-nums；时间、耗时、tokens 按人读单位显示；不使用只对作者有意义的缩写。
- 可访问性：焦点环、键盘可滚动表格、语义化表头、`prefers-reduced-motion` 下不加过渡。
- 视觉：浅色/深色都使用 DSH 主题变量；卡片、侧栏、状态 pill 统一圆角与细边框。

已知边界：视觉在静态预览与 client 测试里检查，真实宿主仍需重启后逐屏看；旧记录没有逐样本分数时只显示已有字段。
