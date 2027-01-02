# 评测操作指南（改动前后的检查与回放）

本文面向修改 `skills/`、路由表、`knowledge/` 或评测脚本的贡献者与审阅人。只使用诊断能力、不改仓库的人不必读。

本文只讲**操作与判定流程**（改了哪里、跑什么检查、怎么读数、何时更新样例）。体系机制与公式见 [evaluation.md](../mechanism/evaluation.md)，目录资产与 CI 门禁唯一清单见 [eval/README.md](../../eval/README.md)。

## 1 先选层：改了什么，去哪测

| 我要测什么 | 对应层 | 入口 |
|---|---|---|
| 改 `skills/`、路由或 `knowledge/`，防已有场景退化 | L1 固定回归样例 | 本文（`eval/golden/` + `eval/scorecard.yaml`） |
| 评估一次策略实验对诊断质量的提升 | L2A 配对评估台 | [evaluation.md](../mechanism/evaluation.md) + `scripts/eval_arena.py` |
| 按能力切片做外部对照（纯模型 / 仅知识库 / 完整诊断） | L2B 能力评测包 | [eval/bench/README.md](../../eval/bench/README.md) + `scripts/eval_bench/run_task.py` |
| 把真实脱敏故障打包并转为评测原料 | 原料链 | [raw-case-bundle.md](../spec/raw-case-bundle.md) + `scripts/validate_raw_bundle.py` |
| 验收多轮追问与改判交互 | 交互回放（已冻结） | [interaction-replay.md](../mechanism/interaction-replay.md) + `scripts/interaction_replay.py` |

## 2 固定回归样例的边界与判据来源

### 样例怎么来，边界在哪

`eval/golden/` 存放 28 个固定回归样例（27 条真实投影加 1 条构造示例 `example.fixture.yaml`）。它们用于防止已有能力退化，不代表完整准确率上限。

真实样例来自生产回流，可通过 `python3 scripts/replay_trace.py --emit-fixtures` 从已解决且用户确认的 trace 生成候选骨架，脱敏并补齐断言后再入池。

### 判据来源分层（自投影风险）

固定回归样例的期望输出大多来自「当时命中的 case」，而那条 case 又沉淀自同一条 trace。只看总命中数，分不清「检索没退化」与「诊断本身是对的」。

仓库在 `eval/truth-sources.yaml` 为 27 条真实样例标注了判据来源三档（`example.fixture.yaml` 豁免），完整定义见 [eval/README.md](../../eval/README.md) 第 6 节：

- `external-pr`：对上外部修复 PR 或已核实根因，可用于正确性结论与回归结论。
- `user-confirmed`：有现场工程师确认解决，可用于回归结论，正确性属间接证据。
- `hit-only`：只有「当时命中」观测，只证明检索没退化，不能用来宣称诊断正确。

新增固定回归样例时必须在 `eval/truth-sources.yaml` 同步标档并写明依据，缺外部证据时按宁低勿高标 `hit-only`。`python3 scripts/eval_scorecard.py --check` 对缺标、非法档位和观测记录不一致报红，但机器不判断档位标得对不对。

## 3 门禁分级：改哪里测哪里

CI 只跑确定性结构与新鲜度校验（完整清单见 [eval/README.md](../../eval/README.md)），不执行调用模型的回放。调用模型的回放按受影响面分级执行，当前机制强度为「约定」：

| 改动类型 | 必跑检查 | 说明 |
|---|---|---|
| 纯文案、格式或注释调整 | 静态校验即可 | 不必跑模型回放 |
| 改检索、路由或 case 匹配 | 改前/改后对口固定回归样例 + `gate_diff.py` | 至少覆盖受影响命名空间，附前后对照 |
| 改追问逻辑或交互节奏 | 交互面对口样本（2–3 条） | 验证该追问时追问、信息已全时不乱问 |
| 改输出模板或答复契约 | 改前/改后同题盲辨对照 | 附对比结论，防止格式退化 |
| 改排序或候选筛选算法 | `scripts/rank_candidates.py` 基线对照 | 必须与生产检索管线同构 |

### 交互面对口样本

改动诊断追问条件、止步条件或澄清话术时，从已冻结的交互回放池或对口固定回归样例中抽 2–3 条多轮场景。按 [interaction-replay.md](../mechanism/interaction-replay.md) 跑改前与改后对比，确认没有缺关键信息就下结论，也没有信息已齐却多余追问。

## 4 改动前后的操作步骤

### 4.1 L1 固定回归对照与记账

1. **生成回放输入**：跑 `python3 scripts/replay_golden.py --prepare`，在 `.replay-input/` 生成脱敏输入。
2. **跑改前基线与改后侧**：在同一模型与同一批对口样例上分别跑完诊断，结果存入本地 `.s2-replay/gates/<面>-baseline/` 与 `<面>-after/`（不入 git）。
3. **自动比对回归**：跑 `python3 scripts/gate_diff.py --base <面>-baseline --after <面>-after`（可选 `--expected <面>.expected.yaml`）。退出码 0 表示无回归，非 0 表示命中退化或结果缺失。汇总报告可用 `python3 scripts/replay_golden.py --collect --report <out.md>`。
4. **同步观测记录**：回放结果有变化时，更新对应样例文件头注中的「回放结果」行，再运行 `python3 scripts/eval_scorecard.py --build` 重建 `eval/scorecard.yaml` 并随样例一并提交。不要手工编辑 `eval/scorecard.yaml` 里的哈希或读数。

### 4.2 L2B 能力评测包与离线重评

能力评测包共 4 套 260 题（`inference-v1` 90、`expert-qa-v1` 96、`pr-lookup-v1` 60、`field-scene-v1` 14），统一经 `scripts/eval_bench/run_task.py` 调度：

- **批量对照与预检**：按套件 YAML 运行 `python3 scripts/eval_bench/run_task.py suite eval/suites/inference-mini-compare.yaml --dry-run`（别名 `--preflight-only`），零模型费用校验题集、预算和对照键配对，去掉 `--dry-run` 才真正执行。字段说明见 [eval/suites/README.md](../../eval/suites/README.md)。
- **单组运行与双组对照**：单组用 `run_task.py run`，双组比较用 `run_task.py compare --baseline <dir> --candidate <dir>`。比较键已拆开知识库版本与运行器版本；跨运行器版本比较需显式加 `--allow-different-runner`，否则退出码 2。
- **零费用离线重评**：修改了证据纪律、流程合规或用量口径后，对已有运行目录跑 `python3 scripts/eval_bench/run_task.py rescore <源目录> --out-dir <新目录>`，只重算这三项确定性维度，原样承接原生正确性判定。

改到 `eval/bench/` 或 `scripts/eval_bench/` 时，本地先跑四套数据集校验（其中 `inference-v1` 与 `field-scene-v1` 重叠审计已按案例主体字段收窄，不再把正文顺带引用的 issue 号误判为覆盖）：

```bash
python3 eval/bench/inference-v1/scripts/score_objective.py check-dataset
python3 eval/bench/pr-lookup-v1/scripts/validate_dataset.py
python3 eval/bench/expert-qa-v1/scripts/validate_dataset.py
python3 eval/bench/field-scene-v1/scripts/validate_dataset.py --check
```

## 5 怎么看懂四类核心读数

以下快照数字截至 2027-01-02，实际使用一律以现算命令输出为准。

### 5.1 观测记录与分档读数

运行 `python3 scripts/eval_scorecard.py --list` 查看全量与分档命中，运行 `--check` 做一致性校验（对应 CI 的 `eval-scorecard` 门禁）：

- 截至 2027-01-02 现算：28 条条目中有观测 26（命中第一 18／前三 21／未命中 5），未记录 2，待复核 0。
- 按判据来源分档：`external-pr` 9（第一 6／前三 7）、`user-confirmed` 0、`hit-only` 18（第一 12／前三 14），`example.fixture.yaml` 豁免。

### 5.2 按负载类型覆盖与词法证据

运行 `python3 scripts/eval_workload_type_coverage.py` 检查不同负载类型和故障性质的样例覆盖，CI 同款检查命令为：

```bash
python3 scripts/eval_workload_type_coverage.py --check --require-workload-type training --require-workload-type inference
python3 scripts/eval_workload_type_coverage.py --nature-evidence
```

- 截至 2027-01-02 现算：`training` 覆盖 2/54，`inference` 覆盖 22/131；词法证据分母 26 条里有 10 条靠词法命中期望性质，其余靠语义兜底。
- `--nature-evidence` 已同步改为按 case 声明的 `compat.framework` 反查检索面，不再把框架名硬拼成目录名。格级缺口可用 `--check --check-cells` 审计。

### 5.3 排序与筛选改动的同构评测

改动排序或候选筛选逻辑时，必须用与生产检索同构的评估脚本对照改前与改后：

```bash
python3 scripts/rank_candidates.py --write-baseline   # 改前写入 .s2-replay/rank-baseline.yaml
python3 scripts/rank_candidates.py --compare-baseline # 改后比对：0 正常 / 1 变差 / 2 不可比
python3 scripts/rank_candidates.py --eval             # 查看当前全集对照
```

写入与比对必须保持相同的 `--top` 窗口；基线文件落在本地 `.s2-replay/`，不提交进仓库。

### 5.4 封存对照集（holdout）

`eval/holdout.yaml` 当前封存 11 条固定回归样例（覆盖 6 个格子，另有 12 个有 case 但缺样例的格子分布在 `common`、`hardware`、`training`）。

- 校验完整性：`python3 scripts/holdout.py --check`（对应 CI 的 `holdout-integrity` 强制门禁）；查看名单与缺口：`python3 scripts/holdout.py --list`。
- 确需重封存时由维护者运行 `python3 scripts/holdout.py --reseal --id <样例文件名>`（或 `--all`），且 PR 必须显式打 `holdout-change` 标签。

## 6 出错了怎么办

### 记录的时效性

回放结果与 scorecard 读数只代表**当时那次提交与模型**的观测，不等于当前主干表现。如果对应 case 正文改动导致哈希变化，`eval_scorecard.py --check` 会把该条目记入「待复核」提醒重跑，而不是静默沿用旧读数。

### 常见失败与排查

- **`eval_scorecard.py --check` 报缺标或哈希不一致**：检查是否忘了给新样例在 `eval/truth-sources.yaml` 补档位，或者改了样例后未重跑 `--build`。
- **`rank_candidates.py --compare-baseline` 退出码 2**：说明改前/改后样例集或 `--top` 参数不可比，在当前基线重跑 `--write-baseline` 后再比。
- **`run_task.py compare` 退出码 2**：检查两组是否混用了不同 `kb_source_commit`、`runner_commit` 或预算参数；仅跨运行器版本核对时加 `--allow-different-runner`。
- **`sanitize_scan.py` 命中敏感信息**：说明样例或评测目录里留有未脱敏的内网地址、路径或凭据，清理后重跑 `python3 scripts/sanitize_scan.py` 归零。

## 7 怎么退回去与延伸入口

- **回退**：发现改动导致 L1 回归或排序退化时，直接撤销对应提交并重跑 `eval_scorecard.py --check` 与 `holdout.py --check` 恢复基线。
- **相关入口**：提 PR 与门控全流程见 [git-workflow.md](git-workflow.md)；指标采集与排序分见 [metrics.md](metrics.md)；L2A 评估台与统计口径见 [evaluation.md](../mechanism/evaluation.md)；评测长期路线见 [roadmap.md](../plan/roadmap.md)。
