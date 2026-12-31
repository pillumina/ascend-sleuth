# eval/bench/expert-qa-v1 —— 昇腾全栈专家问答与 Dev/OOD 双划分评估集

`eval/bench/expert-qa-v1/` 是 `eval/bench/` 能力评测层（`experimental`）下的昇腾领域问答评估包，面向 `ascend-sleuth` 维护者（用于扩展 `/ask` 问答评测与知识库覆盖体检）以及任意昇腾专家 Agent / 模型的横向盲测。全集共 **96 道题（48 Dev + 48 OOD 封存终判集）**，覆盖 6 大工程域、8 种真实提问形态与 4 代硬件平台，附带 **673 条一手源码/官方文档锚点**、加权事实点评分标准（`must_hit_facts` 权重和 `= 10.0`）与防过拟合 `ood/` SHA-256 封存校验。

本目录与主干现有 `eval/ask/`、`eval/samples/`、`eval/holdout.yaml`、`eval/scorecard.yaml` 保持物理隔离，不参与既有门控基线；脚本全部基于 Python 3.11+ 标准库实现，零第三方依赖即可校验与运行，评测结果默认落盘至 `eval-reports/bench/<YYYY-MM-DD>/`（gitignore）。

> **与 `/ask` 定位的衔接说明**：对于 `ascend-sleuth` 的 `/ask` 技能，本集同时提供两类高价值信号——对已收录事实/错误码/工具词条的**问答准确度与错前提抗诱导能力**，以及对未收录新域的**知识库覆盖缺口体检**（验证是否诚实回答“库里没有”而不编造，并指导 `references/` 补齐方向）。

## 1 快速验证（First Success）

前提：Python 3.11+（无需额外安装三方依赖）。

在仓库根目录执行全集校验（校验 48 Dev + 48 OOD schema、权重和 `= 10.0`、`manifest.json` SHA-256 封存与跨集零重叠；默认开启 `--sealed-ood`，不在终端泄露任何 OOD 题面）：

```bash
python3 eval/bench/expert-qa-v1/scripts/validate_dataset.py
```

预期输出：

```text
[DEV] tasks=48 rubrics=48 anchors_declared=394 asof=1 errors=0
[OOD] tasks=48 rubrics=48 anchors_declared=279 asof=8 errors=0
DATASET PASS: 96 tasks (48 Dev + 48 OOD), 673 source anchors, 0 seal errors, 0 cross-split overlaps.
```

运行单元测试（与另两套包、公共模块 `scripts/eval_bench/` 的测试放在一起）：

```bash
python3 -m unittest discover -s tests/bench -p 'test_*.py' -v
```

## 2 数据集构成（48 Dev + 48 OOD 镜像对称）

两套划分在主题、真实社区 issue 包与 4-gram 文本相似度上严格零重叠，完整字段与防泄题规范见 [SCHEMA.md](SCHEMA.md)，封存校验和见 [manifest.json](manifest.json)。

| 工程域 (`domain`) | Dev | OOD | 覆盖焦点 |
|---|---:|---:|---|
| `D1_tools_ops_profiling` | 8 | 8 | `hccl_test`、`ascend-dmi`、`msprof`、`msModelSlim`、`ascend-deployer`、`msprof-analyze`、RoCE/ECC 运维 |
| `D2_deploy_config_versions` | 8 | 8 | 310P / A2 / A3 / 950(A5) 选型与能力边界、openEuler/容器矩阵、版本迁移、MindIE-Motor |
| `D3_arch_mechanics` | 8 | 8 | ACLGraph 分段/全图、MoE MC2、Mooncake PD/KVPool、HCCL AIV/AI_CPU、VMM、Engram Offload |
| `D4_errors_hw_os_bmc` | 8 | 8 | CANN `507011/507033/507034`、HCCL `EI0004/EI0016`、芯片故障码、容器挂卡陷阱、openUBMC、OS/P2P |
| `D5_kernels_compiler_quant` | 8 | 8 | BiSheng Ascend C、`triton-ascend`、MXFP8/MXFP4、ATB vs `ops-transformer`、AMCT、线性注意力算子 |
| `D6_real_issues_traps_triage` | 8 | 8 | 真实跨仓社区 issue（各 4 题）、错误前提抗诱导陷阱、欠定义现场分诊 |

- **8 种提问形态（Dev / OOD 镜像分布）**：`short_direct_howto`（9/8）、`architecture_deepdive`（8/8）、`colloquial_slang`（7/7）、`wrong_premise_trap`（7/7）、`underspecified_triage`（5/7）、`version_migration_check`（4/4）、`real_issue_verbatim`（4/4）、`diagnostic_error_code`（4/3）
- **历史 `as-of` 题目**：Dev 1 题、OOD 8 题，带 `asof_cutoff_utc` 与 `anti_anachronism_note`（防“拿未来特性回答历史版本问题”）
- **使用纪律**：所有 prompt 调优、知识库补齐与误差分析仅使用 [dev/tasks.json](dev/tasks.json) / [dev/rubrics.json](dev/rubrics.json)；[ood/tasks.json](ood/tasks.json) / [ood/rubrics.json](ood/rubrics.json) 仅用于封版终判。

## 3 核心工作流

### 3.1 本地镜像锚点核验（可选）

如果本机同步了昇腾生态源码仓（`<mirrors-dir>/<owner>/<repo>` 目录结构），可进一步逐条验证 673 条源码/文档锚点与历史 commit 截断：

```bash
python3 eval/bench/expert-qa-v1/scripts/validate_dataset.py --mirrors-dir /path/to/ascend-mirrors
```

### 3.2 参赛者无关黑盒评测与 Rubric 评分

[scripts/run_qa_eval.py](scripts/run_qa_eval.py) 只向被测对象发送纯自然语言题面，不绑定任何特定框架，支持 `mini-dev`（每域抽 2 题共 12 题）、`dev`（48 题）和 `ood`（48 题，终端严格脱敏不打印题面）：

```bash
# 1) 预检 CLI 后端（无 API 消耗）
python3 eval/bench/expert-qa-v1/scripts/run_qa_eval.py --split mini-dev --backend cmd --preflight-only

# 2) 用任意 CLI Agent / /ask 封装脚本跑 mini-dev（stdin 传题面，stdout 收答案）
python3 eval/bench/expert-qa-v1/scripts/run_qa_eval.py \
  --split mini-dev \
  --backend cmd \
  --cmd "/path/to/your-agent-cli"

# 3) 用任意 OpenAI 兼容模型/网关跑 dev 并启用 Rubric 自动评分
CONTESTANT_BASE_URL="https://api.example.com/v1" \
CONTESTANT_API_KEY="sk-..." \
QA_JUDGE_MODEL="your-judge-model" \
python3 eval/bench/expert-qa-v1/scripts/run_qa_eval.py \
  --split dev \
  --backend openai-api \
  --model "your-model" \
  --judge
```

### 3.3 被测调用参数、运行记录与退出码

被测模型的 `/chat/completions` 请求固定带 `temperature: 0.0`（`--temperature` 可改，传负数表示不发送该字段、用服务端默认值），评委调用同样是 `temperature: 0.0`。同一模型两次运行的答案因此可比；实际用值写进运行记录。

每次运行在输出目录写 `run_meta.json`，并把同一份内容放进 `summary.json`：`runner_version`、被测模型、temperature、评委模型、系统提示与题库的哈希、运行时间。退出码：0 正常结束；2 参数错误、`--ids` 没有命中任何题、输出目录已有记录（重跑请换 `--out-dir`，续跑同一目录加 `--append`）；1 预检失败。`cmd` 后端从 stdin 收题面原文（`--cmd-json` 时是 `{"id", "question", "asof_cutoff_utc"}`），只透出可选的 `EVAL_TRACE`（trace 输出路径，见 [PROTOCOL.md](../PROTOCOL.md)）。`--seed` 给了才发送 `seed` 字段。

### 3.4 弱基线（确定性、零 API）

本包的打分要过 LLM 评委（`--judge`），所以原始预测文本的弱基线（复述问题、答非所问等）须接入评委后才能实测。本节固定的是评委之后那一段：预评 records 夹具三份，放在 [tests/bench/fixtures/expert-qa-weak-baselines/](../../../tests/bench/fixtures/expert-qa-weak-baselines/)，格式与 runner 写出的 `results.jsonl` 逐题记录同形（`id` / `split` / `domain` / `style` / `era` / `measurement` / `flags` / `exit_code` / `answer_chars` / `answer` / `grade`）。

夹具只带题目 id、域、形态与代际，不带题面，也不带 `rubrics.json` 的任何内容（`must_hit_facts` / `known_traps` / `source_anchors` 一律不出现），答卷正文是与题目无关的占位文本。放在 `tests/bench` 下是因为这三份文件只用于检查题目区分度，不属于题目数据；`manifest.json` 的样本哈希与封存字段都不包含它们。

96 题（48 Dev + 48 OOD）的固定结果：

| 弱基线 | 每题答卷 | `grade.score` | `avg_score` | `resolve_rate` | `resolve_denominator` | `ok` |
|---|---|---:|---:|---:|---:|---:|
| `all_zero` | 非空占位答卷 | 0.0 | 0.0 | 0.0 | 96 | 96 |
| `trap_only` | 顺着题面错误前提的占位答卷 | 0.0（`trap_penalty` 记 -2.0） | 0.0 | 0.0 | 96 | 96 |
| `blank` | 空答卷 | 无（`grade` 为 null） | 无（`null`） | 无（`null`） | 0 | 0 |

- `all_zero`：每题交非空答卷但事实分 0、无陷阱扣分。平均分 0.0，resolve 分母 96、resolve 率 0。
- `trap_only`：每题顺着题面的错误前提作答，事实分 0、只吃陷阱扣分。评委提示词写明扣分 floor 在 0.0，所以分数记 0.0、`trap_penalty` 记 -2.0。这条基线与 `all_zero` 的平均分相同：陷阱扣分落在事实分为 0 的地板上，不产生额外差异。
- `blank`：每题交空答卷。runner 记 `flags=["blank"]`、不调评委、`grade` 为 null。空答不进分数与 resolve 的分母，`avg_score` 与 `resolve_rate` 都是 `null`；`qa_rubric` 评分器把这种记录记为未记录（`recorded=false`、值 `null`），不是 0 分。

**`grade.score` 的合法范围**：`summarize_records` 与 `qa_rubric` 都不截断负分。`summarize_records` 直接对 `grade["score"]` 取均值，`qa_rubric` 直接把数值搬进维度值，两处都没有 `max(0.0, score)`。扣分 floor 在 0.0 是评委提示词对评委自己的输出约定，代码不代为执行：一条 `grade.score` 为 -2.0 的记录会以 -2.0 进入 `avg_score` 与维度均值（`tests/bench/test_weak_baselines.py` 有对应用例固定这条行为）。本节的 `trap_only` 按评委提示词的 floor 口径记 0.0；若评委不 floor 而直接输出 -2.0，同一情形下 `avg_score` 会是 -2.0。

复算入口是 `tests/bench/test_weak_baselines.py`（`python3 -m unittest discover -s tests/bench -p 'test*.py' -v`）：夹具的聚合读数、`qa_rubric` 的搬运结果与负分不截断这三条都在用例里固定。

## 4 相关文档

- 能力评测总览与运行协议：[eval/bench/README.md](../README.md)
- 本集字段与防泄题契约：[SCHEMA.md](SCHEMA.md)
- 封存校验和与汇总统计：[manifest.json](manifest.json)
- 主干 `/ask` 技能与既有快问快答评测：[skills/ask/SKILL.md](../../../skills/ask/SKILL.md) · [eval/ask/README.md](../../ask/README.md)
- 兄弟评估包：[inference-v1](../inference-v1/README.md) · [pr-lookup-v1](../pr-lookup-v1/README.md)
