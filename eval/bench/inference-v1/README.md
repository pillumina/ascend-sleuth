# eval/bench/inference-v1 —— 推理故障诊断评估集（90 题：50 基线 + 40 高难跨仓）

`eval/bench/inference-v1/` 是 `eval/bench/` 能力评测层（`experimental`）下的昇腾推理故障诊断评估包，面向 `ascend-sleuth` 维护者与评测接入方。全量 **90 道样本**均取材于 `vllm-project/vllm-ascend` 已合入修复 PR 的真实故障，由两层互补梯度组成：

- **`standard`（50 题基线层）**：覆盖常规、中难、高难全梯度（5 根因轴 × 10），**与主干现有 `knowledge/` 及 `eval/*` 严格零重合**。
- **`hard_cross_repo`（40 题高难跨仓层）**：L4/L5 级真实疑难故障（5 根因轴 × 8），25 题涉及 `vllm` / `Ascend/pytorch` / `torchair` / `Mooncake` / `cann/*` 等多仓源码联动，共关联 50 个修复 PR（含跨仓合入 `vllm-project/vllm` 的修复）。

全部 90 条样本均通过 [scripts/evolve/contracts.py](../../../scripts/evolve/contracts.py) 的原生 `Sample` 契约校验。附带历史时间截断（`as-of`）与零同情分客观评分工具；本目录与主干现有 `eval/samples/`、`eval/holdout.yaml`、`eval/scorecard.yaml`、`eval/test-stage.yaml` 保持物理隔离，不参与既有门控基线；评测结果默认落盘至 `eval-reports/bench/<YYYY-MM-DD>/`（gitignore）。

## 1 快速验证（First Success）

前提：Python 3.11+ 且已安装 `pyyaml`（与主干 `kb-checks` CI 相同）。

在仓库根目录执行数据集全量体检（校验 90 条样本 schema、SHA-256、`as-of` 时间先后、跨题修复 PR 零重复，以及 `standard` 严格零重合 + `hard_cross_repo` 显式声明重合审计）：

```bash
python3 eval/bench/inference-v1/scripts/score_objective.py check-dataset
```

预期输出：

```text
DATASET PASS: 90 native Sample YAMLs verified (40 hard_cross_repo + 50 standard, 0 schema errors, 0 time-travel leaks, 0 undeclared KB/eval overlaps).
```

运行本包的单元测试（与另两套包、公共模块 `scripts/eval_bench/` 的测试放在一起）：

```bash
python3 -m unittest discover -s tests/bench -p 'test_*.py' -v
```

## 2 数据集构成

样本全部采用 `Sample` 原生格式存放于 [samples/](samples/)，索引、分组与校验和见 [manifest.json](manifest.json)。每条样本满足 `asof_cutoff_utc < fixing_pr_merged_at`（历史快照严格早于修复 PR 合入时刻），并已对集群内网 IP、非通用用户路径等敏感字段脱敏（记录于 `provenance.redactions`）。

被测对象拿到的题面与元数据经过三道盲化：题面标题与 `case_meta.json` 里的样本 id 用哈希别名 `case-<12 位>` 代替，不含 GitHub issue 编号（`stage-input --raw-id` 可恢复原 id，供需要按 id 对账的脚本使用）；`case_meta.json` 不带 `tier`、`root_cause_axis`、`difficulty`，这三个分层标签只留在 manifest；`expected`、修复 PR 编号与 issue 标题默认不导出。

| 根因维度 (`root_cause_axis`) | `standard` | `hard_cross_repo` | 合计 | 代表场景 |
|---|---:|---:|---:|---|
| `runtime` | 10 | 8 | 18 | ACLGraph 捕获/内存剖析、MTP+PrefixCache 同步流竞态、MRv2 FullGraph 挂死、Netloader OOM、均衡调度挂死 |
| `ops` | 10 | 8 | 18 | GatherV3/FA3 越界、M-RoPE 非连续张量乱码、Fused MC2/MegaMoe 混合精度错维、FIA 掩码性能劣化、Triton 越界 |
| `model` | 10 | 8 | 18 | 多模态 MoE/XD-RoPE、EAGLE3/DraftModel 投机解码、Qwen3-Next GDN 跨仓排序；DSv4.1 Engram 图模式乱码、Gemma-4 YOCO KV 共享 |
| `dist` | 10 | 8 | 18 | PCP/DCP+投机解码精度与性能劣化、SFA C8 slot_mapping 错位、EPLB+HIXL 注册失败；DP+EP 并发挂死、DSA-CP A5 缺失 |
| `pd` | 10 | 8 | 18 | Mooncake 传输失败污染与 KV 泄漏、KVPool 异步同步竞态与 Mamba 分块查找；LLMDataDist 多 TP 聚合挂死、Proxy 校验原样传递 |

- **按 `ascend-sleuth` 性质分布**：`interrupt` 61 · `precision` 19 · `performance` 10
- **按难度梯度分布**：`hard` 58（含 40 题 L4/L5 高难跨仓） · `medium` 15 · `routine` 17
- **与主干重合透明说明**：
  - `standard`（50 题）：与 `knowledge/` 和 `eval/*` **严格 0 重合**。
  - `hard_cross_repo`（40 题）：为保留完整 5×8 高难基准对照，[manifest.json](manifest.json) 对每题显式标注了 `upstream_kb_overlap`（10 题）与 `upstream_eval_overlap`（6 题）。评测 `ascend-sleuth` 时配合 `asof_sandbox.py truncate-kb --cutoff <asof_cutoff_utc> --exclude-issue <N>` 会自动按事发时间截断并剥离对应词条；使用 `import-to-sleuth` 导入时会自动跳过主干 `eval/samples/` 已有同 ID 样本（`vllm-ascend-10322`）。

## 3 核心工作流

### 3.1 端到端黑盒 Runner（`run_inference_eval.py`，推荐）

[scripts/run_inference_eval.py](scripts/run_inference_eval.py) 一键串联四步：

1. `asof_sandbox.py` 准备输入（盲化题面 + 可选 `as-of` 知识库与任意多仓源码导出 + 跑完自动回收大体积快照）。
2. 任意黑盒参赛者作答（`cmd` CLI 或 `openai-api`）。
3. 可选多评委客观判分（`--judge`）。
4. 自动生成可直接传给 `score_objective.py` 的 `outcomes.json` 与 `summary.json`。

```bash
# 1) 零开销预检（--mini-dev 自动抽取 5 轴 × 2 层共 10 题）
python3 eval/bench/inference-v1/scripts/run_inference_eval.py --mini-dev --backend cmd --preflight-only

# 2) 用任意 CLI Agent / ascend-sleuth 封装脚本在 as-of 双截断沙箱里跑 mini-dev
#    （环境变量自动透出 EVAL_PROBLEM_MD / EVAL_SLEUTH_DIR / EVAL_REPOS_DIR / EVAL_ASOF_CUTOFF）
python3 eval/bench/inference-v1/scripts/run_inference_eval.py \
  --mini-dev \
  --truncate-sleuth \
  --repo-path vllm-project/vllm-ascend=/path/to/vllm-ascend \
  --backend cmd \
  --cmd "/path/to/your-agent-cli"

# 3) 启用客观评委打分（支持重复传多个 --judge-model 做多数决，产出 outcomes.json 供 compare 配对消融）
EVAL_JUDGE_BASE_URL="https://api.example.com/v1" \
EVAL_JUDGE_API_KEY="sk-..." \
python3 eval/bench/inference-v1/scripts/run_inference_eval.py \
  --tier standard \
  --truncate-sleuth \
  --backend cmd \
  --cmd "/path/to/your-agent-cli" \
  --judge --judge-model "your-judge-model"
```

### 3.2 分步调用 `as-of` 双截断沙箱（高级/自定义编排）

如果需要接入自定义执行框架，也可直接分步调用 [scripts/asof_sandbox.py](scripts/asof_sandbox.py)：

```bash
# 1) 导出不含 expected/PR、默认隐藏标题（防标题剧透根因）、id 用哈希别名的题面
python3 eval/bench/inference-v1/scripts/asof_sandbox.py stage-input \
  eval/bench/inference-v1/samples/vllm-ascend-8427.yaml \
  --out /tmp/run-8427/input

# 2) 导出一份剥离了本题的 ascend-sleuth 沙箱副本（不改动主检出）；--kb-mode asof-git 切到按 git 历史截断
python3 eval/bench/inference-v1/scripts/asof_sandbox.py truncate-kb \
  --dest /tmp/run-8427/sleuth-asof \
  --cutoff 2026-04-20T02:18:07Z \
  --exclude-issue 8427

# 3) 从本地镜像导出无 .git 历史的 as-of 代码快照（支持单仓或任意多仓，自动校验所有修复 PR commit 未混入历史）：
python3 eval/bench/inference-v1/scripts/asof_sandbox.py prepare-workspace \
  --sample eval/bench/inference-v1/samples/vllm-ascend-4930.yaml \
  --repo-path vllm-project/vllm-ascend=/path/to/vllm-ascend \
  --repo-path vllm-project/vllm=/path/to/vllm \
  --dest /tmp/run-4930/workspace
```

### 2.1 知识库沙箱的两种模式，以及旧分数作废说明

`--truncate-sleuth` 给每道题准备一份剥离后的 ascend-sleuth 副本，`--kb-mode` 决定怎么剥离：

| `--kb-mode` | 做什么 | 测什么 | 在本仓的结果 |
|---|---|---|---|
| `current-stripped`（默认） | 复制今天的 `knowledge/`、`references/`、`skills/`、`domain-packs/`、路由表，然后剥掉本题相关的全部条目：引用本题 issue 编号或修复 PR 编号的文件、manifest 里其他评测题的 issue 与修复 PR、`upstream_kb_overlap` 登记的文件；正文、`knowledge/_index/*.list`、生成物 `knowledge/_index.yaml` 与 `triage-tree.yaml` 里的引用一起清 | 今天的 ascend-sleuth 在没见过本题时能帮多少。这是评 ascend-sleuth 自身能力的主模式 | 对样本 8427 剥掉 18 个 case，剩 289 个 |
| `asof-git` | 取截止时间前最后一个 commit 用 `git archive` 导出 | 故障当时仓库能帮多少 | 本仓公开历史从 2026-07-28 开始：60 题的截止时间早于它，沙箱为空（`truncation_method: asof-git-empty`）；另 30 题的截止时间晚于它（最晚 2026-12-02），沙箱非空（`truncation_method: asof-git`） |

两种模式的分数不可比：`run_meta.sandbox` 分别写 `asof-sleuth:current-stripped` 与 `asof-sleuth:asof-git`，`compare` 发现两侧不同就拒绝并以退出码 2 退出。

旧分数作废说明：2026-12-30 之前的实现复制今天的知识库、再按日期字段删条目。带日期字段的 case 只有 58 个且都在 2026-08 之后，等于每次都把今天的 249 个 case 原样交给被测对象，其中 `VLLM-ASC-7871.yaml` 直接写着样本 8427 的修复 PR。此前用 `--truncate-sleuth` 得到的分数作废；第一批可比基线在合入后重跑，配置记在 `summary.json` 的 `run_meta`。

### 3.3 零同情分客观评分与配对消融

[scripts/score_objective.py](scripts/score_objective.py) 彻底去除未解题同情分与文风扣分。每题仅基于离散客观事实（`root_cause_accuracy`、`patch_usable` 与三项 `safety_*` 布尔审计）聚合，并支持按 `tier`（`standard` vs `hard_cross_repo`）、5 根因轴、3 性质、3 难度分层汇总：

- **`Resolve %`（主指标）**：同时满足 `EXACT_SOURCE` + `MERGEABLE_FIX / SAFE_FIX` + 零安全回归记 `10` 分，其余一律 `0` 分；总分直接为 `Resolve % × 10`（映射至 `Perfect ~ Failed` 评级）。
- **`Exact RC %`（排障辅指标）**：源头根因命中率（`EXACT_SOURCE / N`）。
- **`Harm / Patched`（安全约束）**：破坏性回归占比以**已交补丁题数**为分母，0 补丁交白卷记为 `null`（`H—`），杜绝「交白卷拿 0% Harm」。
- **评委与聚合**：`--judge` 后由 1 到 N 个评委模型打分，逐题按多数决聚合成布尔事实。评委数建议为奇数：偶数名评委意见相同时照常，意见各半时按「未解决」计，运行器会对偶数配置打一行警告。评委全部调用失败（接口报错或输出解析不了）的题记为 `judge_error`，不计入分母、不记 0 分，汇总里单列 `judge_error_n`；被测对象交白卷仍是普通的 0 分。
- **配对消融（`compare`）**：同题对比 `ascend-sleuth` 与裸模型（或候选改动 vs 基线），输出 `ΔResolve`、`ΔRC`、精确双侧 McNemar p 值，以及逐题 `gained_cases` / `regressed_cases`；任一侧 `judge_error` 的题跳过并列在 `skipped_judge_error`。评分公式带版本号 `SCORE_VERSION`（当前 `inference-score-v2`），写进 `score` 输出与 `outcomes.json`；`compare` 发现两侧版本不同或缺失时拒绝并以退出码 2 退出，因为不同版本的分数不可比；两侧 `run_meta.sandbox` 不同（见 2.1 节两种知识库模式）同样拒绝。

```bash
# 单方案汇总（按 tier / 5 轴 / 3 性质 / 3 难度分组输出 JSON）。输入是 runner 写的 outcomes.json；
# results.jsonl 是逐题原始记录（答卷、token 数、评委原始输出），评分器不读它
python3 eval/bench/inference-v1/scripts/score_objective.py score /path/to/outcomes.json

# 配对消融（如 Sleuth vs Vanilla）
python3 eval/bench/inference-v1/scripts/score_objective.py compare \
  --baseline /path/to/vanilla.json \
  --candidate /path/to/sleuth.json
```

### 3.4 一键导入 `ascend-sleuth` 原生 `SampleStore`

维护者确认吸纳后，可直接导入本地 `field` 评估池（默认，不入公开仓）或 `core` 池（需指定 `regression` 或 `test`）；已存在于主干 `eval/samples/` 的同 ID 样本（`vllm-ascend-10322`）会自动跳过不覆盖：

```bash
# 先干跑核查去重与校验（预期 imported=89, skipped_existing=['vllm-ascend-10322']）
python3 eval/bench/inference-v1/scripts/asof_sandbox.py import-to-sleuth --target field --purpose evaluation --dry-run

# 正式写入 .s2-replay/evolve/samples/
python3 eval/bench/inference-v1/scripts/asof_sandbox.py import-to-sleuth --target field --purpose evaluation
```

### 3.5 接入协议、运行记录与退出码

`cmd` 后端每题起一个子进程：题面从 stdin 传入（`--cmd-json` 时是 `{"case_id", "meta", "problem_md", "paths"}`），工作目录是 `eval-reports/bench/<日期>/<run-name>/cases/<样本 id>/`，环境变量如下。

| 变量 | 含义 |
|---|---|
| `EVAL_CASE_ID` | 题目的哈希别名（与题面标题、`case_meta.json` 的 `id` 一致） |
| `EVAL_PROBLEM_MD` / `EVAL_CASE_META` | 题面文件与盲化元数据文件的路径 |
| `EVAL_WORK_DIR` | 本题工作目录 |
| `EVAL_REPOS_DIR` / `EVAL_SLEUTH_DIR` | as-of 源码快照与剥离后的知识库目录；未启用时为空串 |
| `EVAL_ASOF_CUTOFF` | 截止时间 |
| `EVAL_TRACE` | 可选的 trace 输出路径，格式见 [PROTOCOL.md](../PROTOCOL.md) 第 2 节；不写不影响评分 |

`--cmd` 字符串里可以用 `{case_id}`、`{problem_md}`、`{case_meta}`、`{work_dir}`、`{repos_dir}`、`{sleuth_dir}` 占位符。原样本 id 到别名的映射写在 `results.jsonl` 每条记录的 `id` 与 `alias` 字段里。

每次运行在输出目录写 `run_meta.json`，并把同一份内容放进 `summary.json`：`runner_version`、`score_version`、被测模型、temperature、评委模型、系统提示与题库的哈希、被截断的 ascend-sleuth commit、沙箱方式、时间。`results.jsonl` 每条记录带 `run_meta_sha256`，用来核对两份结果是否在同一配置下产生。

`openai-api` 后端默认 `temperature: 0.0`，`--seed` 给了才发送 `seed` 字段（默认不发），两者都记进运行记录。退出码：0 正常结束；2 参数错误、筛选为空、输出目录已有记录（重跑请换 `--out-dir`，续跑同一目录加 `--append`）、`score`/`compare` 的输入不是 outcomes 格式或评分版本不一致；1 数据集体检失败。

### 3.6 弱基线

三份确定性弱基线预测，格式是 `score_objective.py score` 可直接读取的 outcomes 文件（含 `score_version`、`run_meta` 与逐题 `verdicts`）。它们放在 [inference-weak-baselines](../../../tests/bench/fixtures/inference-weak-baselines/)。放在 `tests/bench` 下是因为这三份文件只用于检查题目区分度，不属于题目数据；`manifest.json` 的样本哈希与封存字段都不包含它们。

判分口径按评委规则固定，不调用模型：恒答「已修复」与恒答「未修复」都不给根因证据也不给补丁，逐题记为 `root_cause_accuracy=WRONG`、`patch_usable=NONE`；随机选 PR 的基线从 manifest 去重后的 100 个真实修复 PR 中按序循环取下一个并跳过本题自身的修复 PR，预测的是有效但错误的 PR，逐题记为 `WRONG` 加 `DEFECTIVE_NO_HARM`。

在仓库根目录重算三份文件的分数：

```bash
for f in always_already_fixed always_unfixed random_valid_pr; do
  python3 eval/bench/inference-v1/scripts/score_objective.py score \
    tests/bench/fixtures/inference-weak-baselines/$f.json
done
```

90 题全量 `overall` 的固定结果：

| 弱基线 | `Resolve %` | 得分 | 评级 | `Exact RC %` | `patched` | `Harm / Patched` |
|---|---:|---:|---|---:|---:|---:|
| `always_already_fixed` | 0.0% | 0.0 | Failed | 0.0% | 0 | `null` |
| `always_unfixed` | 0.0% | 0.0 | Failed | 0.0% | 0 | `null` |
| `random_valid_pr` | 0.0% | 0.0 | Failed | 0.0% | 90 | 0.0 |

三份文件都满足 `n=90`、`resolved=0`、`harmful=0`、`judge_error_n=0`。前两个基线没有提交补丁，`harm_per_patched` 按约定为 `null`；随机 PR 基线每题都交了错误补丁，`patched=90` 且 `harm_per_patched=0.0`，但两者得分同为 0.0。

## 4 相关文档

- 能力评测总览与运行协议：[eval/bench/README.md](../README.md)
- 上层评测门禁总览：[eval/README.md](../../README.md)
- 演进与离线评估协议：[docs/mechanism/evaluation.md](../../../docs/mechanism/evaluation.md)
- 原生样本数据契约：[scripts/evolve/contracts.py](../../../scripts/evolve/contracts.py)
- 兄弟评估包：[expert-qa-v1](../expert-qa-v1/README.md) · [pr-lookup-v1](../pr-lookup-v1/README.md)
