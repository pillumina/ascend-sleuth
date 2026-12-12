# 实验台（dsh-rsi-observatory）

DSH 插件：左侧栏一个「实验台」图标，主区一整页。页面只有五个顶部入口：

| Tab | 做什么 |
|---|---|
| 探索实验 | 选对象、区域、算法、样本与初始版本，生成可保存、恢复、复用的探索执行包；用新对话把完整指令交给 Agent。搜索记录带短名和唯一 ID。 |
| 归因分析 | 选至少一条诊断 Trace，生成归因任务；Agent 写回结构化 JSON 后导入。历史结果可读，不在这一页生成 Proposal。 |
| 提案管理 | 提案一览、改动对比、提案详情、生成提案四个子 Tab；版本来自记录里的提案快照，不按时间推断父子关系。 |
| 验证实验 | 从已有 Proposal 生成验证执行包；配置评估样本、judge、runner、输出目录。不要求 Seed 或搜索算法。 |
| 资源管理 | 样本、算法与本地执行包清单；可把执行包恢复到对应 Tab。 |

页面不提供首页、侧栏视图切换或重复入口。

## 数据来源

- 实验、搜索记录与提案快照只从 RSIStore 读（`scripts/rsi_observatory.py`）。
- 配置、样本、种子、执行包与验证准备只经 `scripts/rsi_prep.py`。
- 配置保存只写 `sleuth.config.yaml` 与既有的 `config/rsi/recipes/*.yaml`；改表单保存会重排 YAML，原注释不保留，需要保留注释时用原文模式。
- 探索与验证执行包写运行时 `.s2-replay/evolve/workspace/{prep,validation,proposals,attributions}`。
- 导入 Agent 写回的提案时，`rsi_prep.py` 复用 `proposal_from_draft` 的 draft 契约，向 RSIStore 追加一条 `proposal` 事件；不直接改仓库文件。归因结果与执行包仍是本机运行时件。
- 不写 `knowledge/`、`postmortems/`、`traces/` 或公共静态页。

## 页面与数据契约

### 探索实验

- 表单：实验名称（留空时自动生成短名）、优化对象、修改范围、算法（搜索循环或 recipe）、每个样本角色、初始版本（从可用文件读取全文或直接编辑）、实验目标、可选对照臂。
- 参数来自 loops 默认、recipe 与全局策略；表单只改本次实验的覆盖项。
- 生成后得到执行包目录、短名、唯一 ID 与一条完整指令。指令可新建对话填入，也可复制。
- 执行包列表可恢复草稿或重新打开指令；旧的 AlphaEvolve 策略包只显示指令，不再编辑。
- 「最近产出的 Trace」显示搜索记录的短名、ID 与停止原因；旧记录没有短名时退回 `purpose` / `component`。

### 归因分析

- Trace 列表来自 `workbench_attribution.catalog`，带 header 里已记录的模型、平台、框架、负载类型与归因可信程度。缺失写未记录。
- 生成任务后，Agent 把结果写到运行时 `workspace/attributions/inbox/`；页面导入时复用 `rsi.apply_attribution` 形状校验并重核 trace 摘要。
- 结果先显示中文解释，区域代号、完整建议、引文核验与证据折叠。引文核验只说明原文匹配，不代表因果成立。
- 导入的 Agent 结果标「Agent 推断，需要人复核」。

### 提案管理

- 提案名称取 Summary 第一行，列表同时显示改动摘要（文件与增删行数）。
- 版本来自 `proposal` / `experiment` 事件里的提案快照，按记录顺序编号；只有记录里写了 `parent` 才显示父版本，不从时间推断。
- 改动对比默认显示该版本记录的 Baseline→当前补丁（不重新计算）；选另一条记录版本时复用 `proposal-compare`。
- 提案详情显示 Summary、Decision、来源证据与已记录的验证结果；缺失字段写未记录。
- 生成提案时填写名称、改动要求、目标与区域，可关联已有归因结果；同名再次生成会复用提案编号，导入后成为新版本。Agent 写出 `proposal.json` 后，页面导入。

### 验证实验

- 从已有 Proposal 选版本，显示候选正文是否齐全；没有 `candidate` 的提案不能生成执行包。
- 选择 purpose=evaluation 的样本；test/holdout 与 core regression 不进入验证。
- 评分与硬约束来自仓库策略，只读展示；页面不修改评分标准。Seed、搜索算法等探索参数不出现。
- 执行包写 `proposal.json`（`experiment flow` 能读的 draft）、`proposal-record.json`（提案记录快照）、`validation.json` 与 `AGENT-TASK.md`；指令带 `--proposal-id` 复用原提案编号，结果回写后挂回同一提案的版本树。Agent 只产出验证结果，不生成新提案。

### 资源管理

- 样本只读清单，可预览输入与期望字段。
- 算法列出搜索循环、recipe 与提案策略；页面不新建算法。
- 探索与验证执行包可从资源管理跳回对应 Tab 恢复。

### 配置管理

在「探索实验 → 配置管理」读取全局配置与既有 recipe：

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
python scripts/rsi_observatory.py proposals --json
python scripts/rsi_observatory.py proposal --proposal <P-id> --json
python scripts/rsi_prep.py bootstrap --base .s2-replay/evolve
```

浏览器里的排版、亮暗主题与真实宿主交互仍要在真机看一次；测试覆盖加载、注册、首屏文本、纯函数与失败路径。

## 已知限制

- 真实验证执行仍需要 runner、judge 与诊断模型；页面只生成执行包与指令，不直接跑评测。
- 提案没有完整 `candidate` 时只能查看，不能生成验证执行包；需要 Agent 先补候选正文。
- 版本树只展示记录里的快照与显式 `parent`，不推断派生关系；旧记录没有 `parent` 时显示未记录。
- 旧搜索记录没有 `trace_name` 时用 `purpose` / `component` 作短名；不会回填新名称。
- 保存配置会重排 YAML 并丢注释；需要保留注释时用原文模式只改值。
- 执行包恢复只在当前检出有效；换检出或换 `repo` 后旧包不会自动合并。
- 旧 `validation-save` / `validation-task` 动作保留给历史调用；新页面使用 `validation-package` 系列。
