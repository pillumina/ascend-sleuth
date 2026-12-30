# eval/bench/ —— 能力评测集（Capability Bench · Experimental）

`eval/bench/` 是 `ascend-sleuth` 的**能力评测层（capability bench）**，与现有的 [eval/golden/](../golden/)、[eval/holdout.yaml](../holdout.yaml)、[eval/scorecard.yaml](../scorecard.yaml) 回归门禁并列存在、完全解耦。

> **定位声明**
> - **这是 capability bench，不是性能压测**：度量 Agent / 知识库在源码根因排障、专家问答与已有 PR 盲查上的正确率与抗幻觉能力，**不度量**吞吐、首字时延或推理算力（避免与 `vllm-ascend` 的推理性能 benchmark 混淆）。
> - **当前状态：`experimental`**：不参与仓库主干的 `golden` / `holdout` / `scorecard` 准入门禁，不阻塞常规知识库或 skill 变更 PR。

## 1 四套互补子集与数据来源

总计 **260 题**，四套子集任务形态彼此独立，脚本均基于 Python 3.11+ 标准库（`inference-v1` 与 `field-scene-v1` 额外仅复用主干已有的 `pyyaml`）。`field-scene-v1` 是试点包，显式复用 `inference-v1` 的 `standard` 层故障内核，与其余三套的差异见该包 README：

| 子目录 | 题量 | 核心评测能力 | 来源分支与 Commit（`Delva0/ascend-sleuth`） | 成熟度 |
|---|---:|---|---|---|
| [inference-v1/](inference-v1/README.md) | 90（50 基线 + 40 高难跨仓） | **修前零日排障与补丁**：`asof_cutoff < pr.merged_at`，测源码级根因定位、安全补丁与零同情分 `Resolve %` | `eval/inference-v1` @ `e4667450` | `experimental` |
| [expert-qa-v1/](expert-qa-v1/README.md) | 96（48 Dev + 48 OOD 封存） | **全栈专家问答与 KB 覆盖体检**：6 域 × 8 形态 × 4 代硬件、673 条源码锚点，测 `/ask` 准确度与抗错前提诱导 | `eval/expert-qa-v1` @ `fed61f9e` | `experimental` |
| [pr-lookup-v1/](pr-lookup-v1/README.md) | 60（20 Dev + 40 OOD 封存） | **已有 PR 盲查与上线前排雷**：Post-Merge PR 召回/F1、76 个发布 Tag 判准、未修负样本与纯安全对照误报率（FPR） | `eval/pr-lookup-v1` @ `14d48c15` | `experimental` |
| [field-scene-v1/](field-scene-v1/README.md) | 14（dev 试点） | **多轮受限现场诊断**：大日志去噪 6、中途证伪 4、受限现场 4；确定性状态机 + 4 条机械一票否决，不用 LLM 模拟器 | 复用 `inference-v1` standard 层故障内核 | `experimental` |

`expert-qa-v1` 只声明并运行 `bare` 组（题目没有可剥离的 issue 号，`kb-only` 与 `full` 不成立），不经 `examples/adapter_bridge.sh`，不进 `bare` / `kb-only` / `full` 三组减法，其单组结果也不与其他组做 `compare` 对照。

## 2 运行协议（防泄题与公平性底线）

执行任何能力评测时必须遵守以下三条硬协议：

1. **仅暴露盲化输入**：只向被测对象暴露盲化输入（`pr-lookup-v1/cases/`、`expert-qa-v1/{dev,ood}/tasks.json` 题面，或 `inference-v1/scripts/asof_sandbox.py stage-input` 生成的无答案/无标题剧透 `problem.md`）；严禁将 `oracles/`、`expected` 字段、`rubrics.json` 或上游修复 PR 编号暴露给被测 Agent。
2. **断网 + `as-of` 沙箱**：评测过程应保持断网（禁止实时搜索 GitHub Issue/PR 页面）；涉及代码仓或知识库检索时，必须按题目的 `asof_cutoff_utc` 导出无 `.git` 历史的代码快照与时间截断后的 `ascend-sleuth` 副本（`inference-v1/scripts/run_inference_eval.py --truncate-sleuth` 会自动完成并在单题结束后回收大体积快照）。
3. **OOD 仅在封版终判运行**：所有提示词调优、路由改进、知识库补齐与误差分析仅允许使用 `dev` 划分；`expert-qa-v1/ood/`（48 题）与 `pr-lookup-v1` 的 `ood`（40 题，120 个文件）受 SHA-256 封存保护，仅用于封版验收，且严禁将评测题反向沉淀进主干知识库。

## 3 结果落盘约定

- 所有运行日志、答卷与客观评分汇总默认写入仓库根目录下的 **`eval-reports/bench/<YYYY-MM-DD>/`**（四套 Runner 的默认 `--out-dir` 已自动对齐该路径）。
- `eval-reports/` 已在仓库 [.gitignore](../../.gitignore) 中忽略，**评测结果严禁提交进仓，也不作为主干门禁记录**；阶段性结论如需沉淀，按主干约定摘录至变更说明或 EV 卡。

## 4 快速验证（First Success）

在仓库根目录执行四套离线校验（校验全部 260 题契约、既有 OOD SHA-256 封存与跨集零重叠）与自带单元测试：

```bash
# 1) 校验四套数据集完整性与 OOD 封存
python3 eval/bench/inference-v1/scripts/score_objective.py check-dataset
python3 eval/bench/expert-qa-v1/scripts/validate_dataset.py
python3 eval/bench/pr-lookup-v1/scripts/validate_dataset.py
python3 eval/bench/field-scene-v1/scripts/validate_dataset.py

# 2) 运行单元测试。tests/bench/ 放四套包与公共模块的测试。
#    其中 field-scene-v1 的测试（tests/bench/test_pack_field_scene.py）靠手动命令跑：
#    改它包内脚本（eval/bench/field-scene-v1/scripts/*）不会被 CI 的测试选择脚本选中，进 CI 另立 PR。
python3 -m unittest discover -s tests/bench -p 'test*.py' -v

# 3) 零 API 开销预检四套黑盒 Runner
python3 eval/bench/inference-v1/scripts/run_inference_eval.py --mini-dev --backend cmd --preflight-only
python3 eval/bench/expert-qa-v1/scripts/run_qa_eval.py --split mini-dev --backend cmd --preflight-only
python3 eval/bench/pr-lookup-v1/scripts/run_pr_lookup_eval.py --split mini-dev --backend cmd --preflight-only
python3 eval/bench/field-scene-v1/scripts/run_field_scene.py --mini-dev --backend mock --preflight-only
```

四套运行器的公共部分（调模型、开运行目录、写记录、as-of 沙箱、统计、哈希、解析）在 `scripts/eval_bench/`。任务声明与评分器注册表在 `scripts/eval_bench/tasks.py` 与 `scripts/eval_bench/scorers/`：包内 runner 只产原生逐题结果，统一入口 `scripts/eval_bench/run_task.py` 按任务声明调用评分器，把逐题分数写入 `dimension_scores.jsonl`、把分列维度汇总写入 summary 的 `dimensions`（`measurement_failed` 不进分母，`applicable=false` / `recorded=false` 单列计数）。加一个维度只改三处：新建评分器模块、新建对应测试、在任务声明加一行，不碰 `run_*.py`。被测对象的接入协议（环境变量、stdin/stdout 契约、`EVAL_TRACE`、运行记录）见 [PROTOCOL.md](PROTOCOL.md)。用 stage runner 的 agent 跑完整 `/diagnose` 可用 [examples/adapter_bridge.sh](examples/adapter_bridge.sh)：桥要求 `EVAL_SLEUTH_DIR` 与 `EVAL_MODEL_ID`，经 `prompt.md` 下发带 `--traces-dir` 与 `--no-sync` 的绝对路径建单命令，逐题把 `harness_session` / `model_id` 回传到 `$(dirname "$EVAL_TRACE")/run_meta_partial.json`；桥失败退 125 并记该题 `measurement_failed`。

各子集的完整 Runner 参数、客观评分细则与配对消融命令，请分别查看：
- [inference-v1/README.md](inference-v1/README.md)
- [expert-qa-v1/README.md](expert-qa-v1/README.md)
- [pr-lookup-v1/README.md](pr-lookup-v1/README.md)
- [field-scene-v1/README.md](field-scene-v1/README.md)
- 上层评测门禁总览：[eval/README.md](../README.md)
