# RSI 工作台重构进度

状态：五 Tab 版已实现，待人工验收

本文件供实现与验收人员续接任务，记录当前完成程度与下一步入口。只需使用工作台时不必阅读。交付到 stfdtj 的 `rsi/workbench-ia`，不合入 main。

## 目标

面向实验人员的本地工作台：只保留五个顶部入口——探索实验、归因分析、提案管理、验证实验、资源管理。复用 Owner 已有的归因、提案、验证数据契约；删除首页、重复入口与大段说明；所有验收使用真实运行时数据。

## 当前实现

- 顶部只有五个 Tab，没有首页与侧栏视图切换。
- 探索实验：对象、区域、算法、样本角色、种子文件、目标与对照臂 → 生成可恢复、可复用的执行包；执行包带短名与唯一 ID；完成后可新建对话填入完整指令。
- 归因分析：选至少一条 Trace → 生成 Agent 任务 → Agent 写回 JSON → 导入历史；引文核验只报原文匹配。此页不生成 Proposal。
- 提案管理：提案一览、改动对比、提案详情、生成提案四个子 Tab。版本来自记录里的提案快照，按记录顺序编号；只有记录写出的 `parent` 才显示，不从时间推断。默认对比 Baseline（记录补丁），可选另一版本。
- 生成提案：填名称、改动要求、目标与区域，可关联已有归因结果；同名再次生成复用提案编号并记为下一版本。Agent 写回 `proposal.json` 后页面导入，追加一条 RSIStore `proposal` 事件。
- 验证实验：从已有 Proposal 选版本；配置评估样本、judge、runner、输出目录；评分与硬约束只读展示；不出现 Seed 或搜索算法。生成 `proposal.json`（flow 能读的 draft）、`proposal-record.json` 与 `validation.json`，指令带 `--proposal-id` 复用原提案编号，验证结果挂回同一提案版本树。
- 配置管理：探索实验内读取全局配置与既有 recipe，字段表单展示实际值与默认值，带「是什么 / 作用 / 修改影响」悬停说明；支持校验、保存、sha 冲突检测与备份。
- 资源管理：样本、算法、探索与验证执行包清单；可跳回对应 Tab 恢复。

## 数据与边界

- 只读数据经 `scripts/rsi_observatory.py` 从 RSIStore 取；新增 `proposals` / `proposal` 两个只读命令。
- 准备数据经 `scripts/rsi_prep.py`；新增 `proposal-task` / `proposal-tasks` / `proposal-import`、`validation-package` / `validation-packages` / `validation-package-load`。
- 导入提案复用 `proposal_from_draft` 的 draft 契约；追加 `proposal` 事件，不改仓库文件。
- 配置只写 `sleuth.config.yaml` 与既有 `config/rsi/recipes/*.yaml`；表单保存会重排 YAML、不保留注释。
- 不写 `knowledge/`、`postmortems/`、`traces/` 或公共静态页。

## 验收

2026-12-12 在本机真实运行时数据上跑通：

| 流程 | 实际动作 | 结果 |
|---|---|---|
| 五 Tab | 首屏与逐个切换 | 五个入口齐全，无首页 |
| 探索执行包 | 读取真实执行包列表与配置 | 短名、唯一 ID、恢复与配置字段正常 |
| 归因 | 读取 4 条真实 Trace 与历史结果 | 历史结果带可信程度；任务入口可用 |
| 提案版本 | 打开两版提案，点版本节点 | 版本树不推断父子关系；默认 Baseline 补丁 |
| 提案详情 | 打开真实提案 | Summary、Decision、来源与未记录项正常 |
| 验证执行包 | 选真实提案与评估样本，生成新包 | 生成成功；新建对话填入 `experiment flow` 指令 |
| 资源管理 | 样本、算法与两类执行包 | 清单与恢复入口正常 |

端到端冒烟入口：`node dsh-plugins/dsh-rsi-observatory/test/workbench-smoke-run.mjs`。它在临时检出生成探索执行包、两版提案、一条 Trace 归因与评估样本，再启动 `dev/serve.mjs`，用最小 React 替身跑真实客户端组件并模拟点击；不依赖客户记录，也不替代真实浏览器排版检查。

## 未完成与阻塞

- 真实 `experiment flow` 执行需要诊断模型、runner 与 judge；本机只验证到执行包与指令，没有跑真实评测。
- 从 Proposal 版本派生探索实验仍未开放；`rsi_prep.generate` 只校验 `parentCandidate`。
- 旧记录普遍缺评分定义、模型与样本内容摘要；页面写未记录，不补填。
- 真实 DSH 桌面版的最终视觉与鼠标交互仍需人工过一遍；本机用组件冒烟与 dev 替身验收。
- DSH 插件的宿主、客户端单测与临时检出冒烟已接入 `kb-checks.yml` 的 `panel-checks`。

## 相关命令

```
python -m unittest tests.self_evolution.test_rsi_observatory tests.self_evolution.test_rsi_prep -v
node dsh-plugins/dsh-rsi-observatory/test/host.test.mjs
node dsh-plugins/dsh-rsi-observatory/test/client.test.mjs
node dsh-plugins/dsh-rsi-observatory/test/workbench-smoke-run.mjs
node dsh-plugins/dsh-rsi-observatory/dev/serve.mjs --port 8777
```
