# 本地实验准备：源码盘点与最小增量清单

状态：已实施，待真机验收。目标是把「实验准备」放回 DSH 实验台，把公共静态页保持为只读展示。
分支 `rsi/migrate-proposal-traceability`，基线 `origin/main` 的 `e7bbbe18`；盘点与范围见下，实施差异见 `CODE-REVIEW-GUIDE.md` 第 16 节。

## 1 实际部署核对

| 项 | 事实 |
|---|---|
| DSH profile | `C:\Users\15344\.dsh\profiles\desktop` |
| 插件链接 | `dsh-rsi-observatory` → 迁移分支 worktree，版本 0.11.0（准备页 + AlphaEvolve/ReAPO） |
| 迁移分支版本 | 面板提交合入前是 0.8.0；`89df8e8b` 后是 0.9.0；准备页提交后是 0.10.0，AlphaEvolve/ReAPO 接入后是 0.11.0 |
| 版本差异来源 | 截图里的 0.9.0 来自面板接入提交，不是原迁移分支 0.8.0；两者不是同一份文件 |
| 插件与公共页关系 | 插件经 host 跑 `scripts/rsi_observatory.py` 读 RSIStore；公共页 `web/rsi-observatory` 只读导出的静态 JSON，两者不共享前端代码 |
| 重启与应用更新 | 重启只重载进程；插件代码要重新安装/链接后才会换产物，host 改动要重启。只关窗口再开新窗口时 host 可能仍是旧进程；实际重载用 `plugin_manager` disable/enable 或彻底退出全部 DSH 进程 |

结论：面板之前缺准备入口是范围遗漏，不是部署问题；原 Workspace 的配置/材料/Seed/Dataset 准备能力被整体排除错了。

## 2 原 Workspace 能力盘点

| 能力 | 原实现 | 原生可复用的部分 | 取舍 |
|---|---|---|---|
| 全局配置读写校验 | `workspace/config.py::global_config/validate_global_text/save_global_text` | `sleuth_config.load_config`、`evolve.policy.load_config_policy` | 保留读/校验/保存，保存前校验与 sha 冲突检测 |
| 算法配置读写校验 | `config.py::algorithm_config/validate_recipe_text/save_recipe_text` | `evolve.recipes.load_recipes`、`loops.param_errors` | 原生算法配置就是 `config/rsi/recipes/*.yaml`；只编辑既有 recipe |
| 算法/Target/Region 选择 | `adapters/catalog.py` 的 descriptor 层 | `loops.registry.loop_table`、`targets.registry.TARGETS`、`regions.REGIONS` | 不移植 descriptor 层；算法下拉直接用 LoopSpec + recipe |
| Seed 选择/预览/截取 | `workspace/seeds.py` | Target/Region 的路径与 `ExperimentSpec.seed_text` | 支持文件、内联文本、行区间与摘要；候选文件从 Region/target 路径发现 |
| Dataset 与角色 | `workspace/datasets.py/dataset.py` | `SampleStore`、`ExperimentSpec.samples` | 只展示原生两类样本库（运行时/core）；其他来源提示先导入 |
| Materials | `workspace/materials.py` | `LoopSpec.required_roles/params`、`TargetSpec.eval_profile` | 按 LoopSpec 与 Spec 校验推导，不建材料注册表 |
| Override/Goal/User Rules | Workspace draft 字段 | `ExperimentSpec` 的 params/budget/seed；goal/rules 进任务指导 | goal/rules 只进 brief 与 protocol，不进 Spec |
| Effective Config | `config.py::effective_config` | `get_loop` 默认、recipe、policy.experiment.loops、override | 保留分层来源与差异展示 |
| Protocol | `workspace/protocol.py` | TargetSpec、policy、evaluator | 保留三类约束条目 |
| 实验配置包 | `workspace/package.py` | `ExperimentSpec`、seed 切片、样本摘要、manifest | 只保留「生成实验配置包」一次写；不恢复 Package 生命周期 |

Package 里真正必需的：draft→ExperimentSpec 编译、Seed 冻结与摘要、样本摘要、配置快照、Protocol/AGENT-TASK、清单摘要。
不需要：Package 恢复/重跑/派生/导入导出/迁移/锁与历史。恢复与重跑由 `experiment arms` 状态文件与 RSIStore 承担。

## 3 最小增量

新增 `scripts/rsi_prep.py`（1354 行，含 10 个动作与校验辅助）作为本地准备桥，动作：
`bootstrap`、`read`（global/recipe/pipelines/seed/sample）、`validate`、`save`、`seed-files`、`seed-slice`、`effective`、`materials`、`protocol`、`generate`。
所有写操作限制在：`sleuth.config.yaml`、既有 `config/rsi/recipes/<id>.yaml`、运行时 `.s2-replay/evolve/workspace/{prep,backups,locks}`。

改 `dsh-plugins/dsh-rsi-observatory/host/index.js`（约 +70 行）：新增一个 `rsi-prep` RPC，把 payload 写临时文件后调用 `scripts/rsi_prep.py <action>`；不改现有 list/detail。

改 `dsh-plugins/dsh-rsi-observatory/lib/client.js`（新增约 1000 行）：左栏新增「准备」模式，五段式页面：
1. 算法与目标（Loop/Recipe/Target/Region/名称/Goal/User Rules/对照臂）
2. 配置（全局 / 算法 recipe / 实验覆盖 / 生效值）
3. 种子（文件/内联、预览、行截取、摘要）
4. 样本（角色页签、样本表、搜索、预览、绑定）
5. 检查与生成（材料状态、Protocol、生成配置与命令）

不改公共页 `web/rsi-observatory`；公共页仍只读导出 JSON。

## 4 验收

- GEPA：选 gepa + recipe + skill/diagnose.routing_hints + Seed + eval 样本，看配置/生效值/材料/Protocol，生成 `experiment.yaml`、`seed.txt`、`policy.yaml`、`protocol.md`、`AGENT-TASK.md`、`effective-config.json`、`manifest.json` 与命令。
- 确定性链路：用生成的 spec 驱动 `ExperimentSession`（测试 scorer，不调模型），写搜索记录，Observatory/导出能读到。
- 权限：保存只接受两个配置路径；越界路径、非 YAML、sha 冲突拒绝；公共页无写入口。
- 实际重装插件并重启 DSH 后做界面验收。

## 5 已知边界

- 原生没有 Workspace 的算法 descriptor 与材料声明，材料状态由 LoopSpec/Spec 推导，粒度更粗。
- 只编辑既有 recipe，不新建 recipe；新建 recipe 走仓库文件与 PR。
- 只支持单臂 GEPA 或「GEPA + baseline 对照」；自定义多臂留在 `experiment arms` 的 spec 手写路径。
- 其他数据来源（trace/case/ixn）不直接当 Dataset；先经 `evolve sample` 导入 SampleStore。
- 面板的查看与准备都绑定 `config.repo` 检出的 `.s2-replay/evolve`；这与 `exec_log_path` 的「主检出锚点」不同，是有意的本地工作区边界。换检出或合并后，旧实验配置包与本地搜索记录不会自动合并，需要重跑或复制 store。
