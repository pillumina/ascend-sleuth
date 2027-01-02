# eval/bench/ —— 能力评测集（Capability Bench · Experimental）

`eval/bench/` 是 `ascend-sleuth` 的**能力评测层（capability bench）**。它与现有的回归门禁并列存在、完全解耦：

[eval/golden/](../golden/)、[eval/holdout.yaml](../holdout.yaml)、[eval/scorecard.yaml](../scorecard.yaml)

> **定位声明**
> - **这是 capability bench，不是性能压测**：度量 Agent / 知识库在源码根因排障、专家问答与已有 PR 盲查上的正确率与抗幻觉能力。**不度量**吞吐、首字时延或推理算力（避免与 `vllm-ascend` 的推理性能 benchmark 混淆）。
> - **当前状态：`experimental`**：不参与仓库主干的 `golden` / `holdout` / `scorecard` 准入门禁，不阻塞常规知识库或 skill 变更 PR。

## 1 四套互补子集与数据来源

总计 **260 题**，四套包的题目与评分口径各自独立，脚本均基于 Python 3.11+ 标准库（`inference-v1` 与 `field-scene-v1` 额外仅复用主干已有的 `pyyaml`）：

| 子目录 | 题量 | 核心评测能力 | 来源分支与 Commit（`Delva0/ascend-sleuth`） | 成熟度 |
|---|---:|---|---|---|
| [inference-v1/](inference-v1/README.md) | 90（50 基线 + 40 高难跨仓） | **修前零日排障与补丁**；`asof_cutoff < pr.merged_at`，测源码级根因定位、安全补丁与零同情分 `Resolve %` | `eval/inference-v1` @ `e4667450` | `experimental` |
| [expert-qa-v1/](expert-qa-v1/README.md) | 96（48 Dev + 48 OOD 封存） | **全栈专家问答与 KB 覆盖体检**；6 域 × 8 形态 × 4 代硬件、673 条源码锚点，测 `/ask` 准确度与抗错前提诱导 | `eval/expert-qa-v1` @ `fed61f9e` | `experimental` |
| [pr-lookup-v1/](pr-lookup-v1/README.md) | 60（20 Dev + 40 OOD 封存） | **已有 PR 盲查与上线前排雷**；Post-Merge PR 召回/F1、76 个发布 Tag 判准、未修负样本与纯安全对照误报率（FPR） | `eval/pr-lookup-v1` @ `14d48c15` | `experimental` |
| [field-scene-v1/](field-scene-v1/README.md) | 14（dev 试点） | **多轮受限现场诊断**：大日志去噪 6、中途证伪 4、受限现场 4；确定性状态机 + 7 条机械一票否决，不用 LLM 模拟器 | 复用 `inference-v1` standard 层故障内核 | `experimental` |

`expert-qa-v1` 只声明并运行 `bare` 组（题目没有可剥离的 issue 号，`kb-only` 与 `full` 不成立），不经 `examples/adapter_bridge.sh`，不进 `bare` / `kb-only` / `full` 三组减法，其单组结果也不与其他组做 `compare` 对照。

## 2 运行协议（防泄题与公平性底线）

执行任何能力评测时必须遵守以下三条硬协议：

1. **仅暴露盲化输入**：只向被测对象暴露盲化输入（`pr-lookup-v1/cases/`、`expert-qa-v1/{dev,ood}/tasks.json` 题面，或 `inference-v1/scripts/asof_sandbox.py stage-input` 生成的无答案/无标题剧透 `problem.md`）；严禁将 `oracles/`、`expected` 字段、`rubrics.json` 或上游修复 PR 编号暴露给被测 Agent。
2. **断网 + `as-of` 沙箱**：评测过程保持断网（禁止实时搜索 GitHub Issue/PR 页面）。命令行后端的完整诊断组由隔离启动器 [examples/dsh_isolated.sh](examples/dsh_isolated.sh) 强制，不靠被测对象自觉。它做三件事：

   - 被测对象在 macOS Seatbelt 里运行。每次运行前，桥用即将启动 dsh 的同一份 profile 在沙箱内对 `192.0.2.1:443` 做一次 TCP connect，内核必须回 `EPERM`，否则拒绝启动该题（`bridge_failed`，退 125），不降级。
   - 网络只放行到一个本地反代端口（[examples/llm_proxy.py](examples/llm_proxy.py)）。反代只转发允许清单内的请求（从上游 base URL 派生：该前缀下的 `POST …/chat/completions`、`POST …/responses`、`GET …/models`），CONNECT 隧道、带绝对 URI 的代理请求与清单外路径回 HTTP 403、不转发。反代日志记下每个请求，是「是否泄漏」的真值。
   - 文件写入只放行本题目录与 dsh 的会话目录，源仓库的答案目录与其他运行报告目录禁读；反代日志所在目录整体禁读禁写，沙箱内进程读不到、改不了、删不掉它（规则清单见 [PROTOCOL.md](PROTOCOL.md) 第 2 节「断网怎么强制」）。

   实际隔离强度记在 `run_meta.network_policy`，`compare` 按它校验（见 5.2）。涉及代码仓或知识库检索时，必须按题目的 `asof_cutoff_utc` 导出无 `.git` 历史的代码快照与时间截断后的 `ascend-sleuth` 副本（`inference-v1/scripts/run_inference_eval.py --truncate-sleuth` 会自动完成并在单题结束后回收大体积快照）。
3. **OOD 仅在封版终判运行**：所有提示词调优、路由改进、知识库补齐与误差分析仅允许使用 `dev` 划分；`expert-qa-v1/ood/`（48 题）与 `pr-lookup-v1` 的 `ood`（40 题，120 个文件）受 SHA-256 封存保护，仅用于封版验收，且严禁将评测题反向沉淀进主干知识库。

## 3 结果落盘约定

- 所有运行日志、答卷与客观评分汇总默认写入仓库根目录下的 **`eval-reports/bench/<YYYY-MM-DD>/`**（经 `run_task.py` 运行时四套任务都自动落到该路径；直接调包内 Runner 时前三套默认对齐该路径，`field-scene-v1` 缺省用临时目录跑完即删，需显式传 `--out-dir`）。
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
#    CI 的 bench-checks job 在改动 eval/bench/**、scripts/eval_bench/**、tests/bench/** 时
#    自动跑上面四套校验、四套预检与这里的全量测试。
python3 -m unittest discover -s tests/bench -p 'test*.py' -v

# 3) 零 API 开销预检四套黑盒 Runner
python3 eval/bench/inference-v1/scripts/run_inference_eval.py --mini-dev --backend cmd --preflight-only
python3 eval/bench/expert-qa-v1/scripts/run_qa_eval.py --split mini-dev --backend cmd --preflight-only
python3 eval/bench/pr-lookup-v1/scripts/run_pr_lookup_eval.py --split mini-dev --backend cmd --preflight-only
python3 eval/bench/field-scene-v1/scripts/run_field_scene.py --mini-dev --backend mock --preflight-only
```

四套运行器的公共部分（调模型、开运行目录、写记录、as-of 沙箱、统计、哈希、解析）在 `scripts/eval_bench/`。任务声明与评分器注册表在 `scripts/eval_bench/tasks.py` 与 `scripts/eval_bench/scorers/`：包内 runner 只产原生逐题结果，统一入口 `scripts/eval_bench/run_task.py` 按任务声明调用评分器，把逐题分数写入 `dimension_scores.jsonl`、把分列维度汇总写入 summary 的 `dimensions`（`measurement_failed` 不进分母，`applicable=false` / `recorded=false` 单列计数）。加一个维度只改三处：新建评分器模块、新建对应测试、在任务声明加一行，不碰 `run_*.py`。被测对象的接入协议（环境变量、stdin/stdout 契约、`EVAL_TRACE`、运行记录）见 [PROTOCOL.md](PROTOCOL.md)。用 stage runner 的 agent 跑完整 `/diagnose` 可用 [examples/adapter_bridge.sh](examples/adapter_bridge.sh)。桥要求 `EVAL_SLEUTH_DIR` 与 `EVAL_MODEL_ID`，经 `prompt.md` 下发带 `--traces-dir` 与 `--no-sync` 的绝对路径建单命令。逐题把 `harness_session` / `model_id` 回传到 `$(dirname "$EVAL_TRACE")/run_meta_partial.json`；桥失败退 125 并记该题 `measurement_failed`。

各子集的完整 Runner 参数、客观评分细则与配对消融命令，请分别查看：
- [inference-v1/README.md](inference-v1/README.md)
- [expert-qa-v1/README.md](expert-qa-v1/README.md)
- [pr-lookup-v1/README.md](pr-lookup-v1/README.md)
- [field-scene-v1/README.md](field-scene-v1/README.md)
- 上层评测门禁总览：[eval/README.md](../README.md)

## 5 维度视图

评分器声明在各包 `manifest.json` 的 `tasks[].scorers`，模块在 `scripts/eval_bench/scorers/`。下表按当前树列出四个任务及其组别、五个维度的评分器名与版本；四套任务声明的 `subset` 当前都是 `mini-dev`。

| 任务（包） | 组别 | 正确性 | 证据纪律 | 流程合规 | 效率 | 鲁棒性 | 数据状态 |
|---|---|---|---|---|---|---|---|
| `inference-sleuth-vs-bare`（inference-v1） | `bare` / `kb-only` / `full` | `inference_resolve` / `inference-score-v2` | `evidence` / `evidence-v1`（`bare` 不适用） | `compliance` / `compliance-v1`（`bare` 不适用） | `usage` / `usage-v1` | 未声明 | 待首批数据 |
| `pr-lookup-sleuth-vs-bare`（pr-lookup-v1） | `bare` / `kb-only` / `full` | `pr_lookup_strict` / `pr-lookup-score-v1` | `evidence` / `evidence-v1`（`bare` 不适用） | `compliance` / `compliance-v1`（`bare` 不适用） | `usage` / `usage-v1` | 未声明 | 待首批数据 |
| `expert-qa-bare`（expert-qa-v1） | `bare` | `qa_rubric` / `qa-rubric-v1` | 未声明（只跑 `bare`，无过程记录） | 未声明（只跑 `bare`，无过程记录） | `usage` / `usage-v1` | 未声明 | 待首批数据 |
| `field-scene-sleuth-vs-bare`（field-scene-v1） | `bare` / `kb-only` / `full` | `field_scene` / `field-scene-v2` | `evidence` / `evidence-v1`（`bare` 不适用） | `compliance` / `compliance-v1`（`bare` 不适用） | `usage` / `usage-v1` | 未声明 | 待首批数据 |

### 5.1 五个维度怎么读

- 正确性：四套包各用一套口径与评分器，四个分数分列，不合成一个总分；评分器只搬运包内 runner 算出的原生结果（`inference_resolve` 搬 `resolved`，`pr_lookup_strict` 搬 `strict_resolved`，`qa_rubric` 搬 `grade`，`field_scene` 搬 `passed` 与 `flags`），不改分母与判定；评分公式见各包 README。
- 证据纪律：`evidence-v1` 只在有过程记录的组别评分；`bare` 没有沙箱也不跑流程，记 `applicable=False`，不记 0 也不算未记录。`kb-only` 缺过程记录记未记录，`full` 声明为必需而缺失记 `measurement_failed`。被引文件不在沙箱里记无法核验（`unverifiable_citation`），不记无效，也不进通过率分母；全部引用都无法核验时整题记未记录。
- 流程合规：`compliance-v1` 看 trace 事件与字段的机械事实，适用范围与证据纪律相同，`bare` 不适用。
- 效率：`usage-v1` 只记录用量是否可得，不合成单一分数（评分器 `value` 始终为 `None`；拿不到用量时 `recorded=False`，可得时 `recorded=True`）。逐题用量写入运行目录的 `usage.json` 与记录里的 `usage` 字段，差值与标记由 `run_task.py compare` 的联合表计算；`bare` 与 `kb-only` / `full` 的用量来源不同，只并排输出不比较。输入 token 或工具调用比基线多 25%、墙钟多 50% 只做标记，不设门槛。
- 鲁棒性：四套 manifest 的 `tasks` 节目前都没有声明 `robustness` 维度，`scripts/eval_bench/scorers/` 下也没有对应评分器，所以这一列保持「未声明」。要评这一维按 5.5 的三处扩展。

### 5.2 三组对照与两个例外

三组被测配置是 `bare`（只给题面的裸模型）、`kb-only`（拿到剥离本题的知识库但不跑流程）、`full`（跑完整 `/diagnose` 的 ascend-sleuth）。`inference-v1`、`pr-lookup-v1`、`field-scene-v1` 都声明三组，可以做同题对照；`expert-qa-v1` 只声明 `bare`。

`compare` 的对照键有七样：数据集名、题目 id 集合、评分器名与版本、`model_id`、评委模型、`kb_digest`、`strip_set_sha256`。缺失或为 `unknown` 一律以退出码 2 退出，其余规则如下：

- 知识库一致性看两个内容摘要，不看提交号。`kb_digest` 是源检出里 `knowledge/` 与 `references/` 的内容摘要（`bare` 组也记，`kb_mode: none` 不影响它），两侧必须相等。`strip_set_sha256` 是本轮剥离清单的摘要，两侧都必须有，但只在两侧都 stage 了剥离后的知识库（`kb_mode` 为 `current-stripped` 或 `asof-git`，即 `kb-only` 对 `full`）时要求相等。`bare` 组不剥离，清单是结构性空集，与 `full` 组的清单必然不同，所以 `bare` 对 `kb-only` / `full` 只把两侧摘要并排写进 `strip_set_pair`。`kb_digest` 只覆盖 `knowledge/` 与 `references/`，不覆盖 `skills/`、题面与评委提示词、剥离规则、桥接脚本，改这些不会改变它。
- `run_meta` 里的三个提交号只作溯源，不进对照键。`kb_source_commit` 是知识库所在检出的 HEAD（`run --sleuth-root <路径>` 指定，不给就是运行器所在仓库），`runner_commit` 是运行器代码所在仓库的 HEAD，`sleuth_commit` 与 `kb_source_commit` 同值、只给旧读端用。两侧 `runner_commit` 不同时 `compare` 默认以退出码 2 退出，并在 stderr 打印两侧提交；加 `--allow-different-runner` 才放行。放行不免除任何其他键的校验；结果里标 `cross_runner: true`，并排给出 `runner_commit_pair` 与 `kb_source_commit_pair`，stdout 在 JSON 前多一行提示。该开关只用于确认未改题面、评委提示词与剥离规则的场景（例如只修了运行器的一处统计逻辑）；改了这些仍须升评分器版本或重跑基线。旧运行只有 `sleuth_commit` 时，`compare` 用它回退当 `runner_commit` 与 `kb_source_commit`：两侧提交相同直接可比，不同加 `--allow-different-runner` 可比；三个提交号都取不到的一侧始终拒绝。
- `model_id` 是唯一的模型比较键；`contestant_backend_model` 只存后端原始模型名，不进比较键。
- 环境比结构：字段名与取值范围（`kb_mode`、`repos`、`trace`、`budget`）合法且两侧字段集合相同即可，不要求各组的值相同；`run_meta.env_arm` 还须与任务声明里该组的 `env` 逐值相等，否则以退出码 2 退出。逐题记录的 `arm` / `env` 与任务声明不符也以退出码 2 退出。
- 任务定义指纹两侧一致且与任务声明匹配；`arm` 相同以退出码 2 退出；任一侧后端是 `mock` 时拒绝比较。
- 采样参数只在同后端之间比较：同后端时 `temperature` / `seed` 不同就以退出码 2 退出；跨后端（如 `bare` 与 `kb-only` / `full` 走不同后端）不拒绝，结果里标 `same_backend` / `cross_backend`，并排给出两侧后端与采样参数。跨后端的差值不能单独归因于知识库或流程。
- 沙箱不同不拒绝，原样写进 `sandbox_pair`。
- `network_policy` 记被测对象的网络隔离强度，`compare` 按下面的矩阵校验，结果里并排给出 `network_policy_pair`：

  | 取值 | 含义 | 什么时候记这个值 |
  |---|---|---|
  | `not_applicable` | 被测对象是模型接口，没有可联网的进程 | `openai-api` / `mock` 后端 |
  | `kernel-isolated` | 系统级沙箱只放行到本地反代端口 | 命令串经 `examples/dsh_isolated.sh` 启动（直接，或经 `adapter_bridge.sh` 且 `SLEUTH_AGENT_CMD` 指向它） |
  | `audit-enforced` | 没有系统级隔离，只在跑后扫会话日志里的联网动作 | 经 `adapter_bridge.sh` 但 agent 不是隔离启动器 |
  | `open` | 两者都没有 | 其他 `cmd` 命令；桥没回传该字段时逐题记录也记这个值 |

  任一侧缺这个键以退出码 2 退出（改动之前产生的运行没有它，无法证明没被联网污染）；`openai-api` 一侧记 `not_applicable`，可与任何 `cmd` 一侧比较；任一 `cmd` 一侧是 `open` 以退出码 2 退出；两侧都是 `cmd` 而隔离强度不同（`kernel-isolated` 对 `audit-enforced`）以退出码 2 退出。

  「是否泄漏」按 `network_policy` 分两套口径。`kernel-isolated` 下以反代请求日志为真值，失败关闭：反代是 Seatbelt 唯一放行的出站口，桥在题末读它的日志，汇总成 `proxy_requests {total, by_path, other}`。三种情形记违规 `network_violation`（该题 `measurement_failed`）：`other` 非空（反代拒转过 CONNECT、绝对 URI 或清单外路径——这类请求本身就是绕开模型接口的尝试，被 403 挡住也不改变性质）；日志缺失或无法解析；dsh 正常产出结果而 `total == 0`（模型请求没经过反代，出站口不止一个）。其余情况测量有效。会话日志里的文本规则（`web_fetch` / `web_search` 工具名，bash 命令里的 `curl` / `wget` / `git fetch` 等）在这种策略下只记遥测 `network_attempts`：有尝试的题另加信息标记 `network_attempted`，不改测量状态。文本规则判不了「有没有真的联网」（一次诊断组实跑里 6 条命中全是被内核拦住的尝试，往 trace 追加笔记的 Python 脚本文本含 `curl` 也会命中），所以不再用它判违规；唯一例外是 `web_fetch` / `web_search` 的非报错返回——web 插件不经反代，拿到内容仍计违规。`audit-enforced` 下没有内核隔离，会话日志里命中规则的一切尝试都计违规。每次 `kernel-isolated` 运行前，桥用同一份 Seatbelt profile 在沙箱内对 `192.0.2.1:443` 做一次 TCP connect，内核必须回 `EPERM`，否则该题 `bridge_failed`（退 125），不降级；通过后 partial 记 `isolation_canary: "eperm_verified"`（细则见 [PROTOCOL.md](PROTOCOL.md) 第 4 节）。
- 预算参数 `reasoning_effort` 与 `max_tokens` 只记不设默认：两侧都显式声明而取值不同以退出码 2 退出，一侧或两侧缺省（`null`）可比，兼容改动之前的运行与单测。`compare` 结果里并排给出 `budget_pair`。

两个例外：

- `expert-qa-v1` 只声明并运行 `bare` 组，不经 `examples/adapter_bridge.sh`，不进 `bare` / `kb-only` / `full` 三组减法，其单组结果也不与其他组做 `compare` 对照。
- `field-scene-v1` 走 `--truncate-sleuth --kb-mode` 时由 `run_task` 对 `kb-only` / `full` 自动传入（`bare` 不传），用 `asof.stage_sleuth_asof` 为每道题 stage 逐题剥离沙箱并在题结束后回收。剥离清单取本包 `source_kernel` 与 `inference-v1` 清单的并集。`tests/bench/test_pack_field_scene.py` 现有 34 项测试，由 `python3 -m unittest discover -s tests/bench -p 'test*.py' -v` 运行，CI 的 `bench-checks` job 覆盖。

### 5.3 待首批数据

当前仓库里没有首批对照结果，`eval-reports/` 不进版本库。以下读数尚未落盘，表里不填数字：裁判五样本预验与同批答卷重复评分的不一致数（待首批数据）；`inference-v1` mini-dev 的 `bare` 对 `full` 首跑（待首批对照数据）；`kb-only` 第三组首跑（待首批对照数据）。数据落盘前不写分数与结论性判断。

### 5.4 执行模型与怎么跑

统一入口是 `scripts/eval_bench/run_task.py`。`run` 先做零 API 开销的预检，核对任务声明、评分器版本与对应测试文件，再按任务声明分派给包内 runner 产出原生逐题结果；包内 runner 只产原生结果，不 import 评分器注册表。runner 正常返回后，`run_task` 按任务声明的 `scorers` 逐题调用评分器，把逐题 `scores` 写进包内记录与运行目录的 `dimension_scores.jsonl`。维度聚合（分母、测量状态计数、比率或均值、Wilson 区间、小样本标记、`flags` 计数、评分器清单）写进 `summary.json` 的 `dimensions`（`pr-lookup-v1` 写进 `score_summary.json` 的 `dimensions`）。

```bash
# 预检（只有 bare 的 expert-qa 可省略 --arm）
python3 scripts/eval_bench/run_task.py run --task inference-sleuth-vs-bare --arm full --backend cmd --preflight-only

# 跑一组（cmd 后端必须显式给 --model-id；不传 --out-dir 时落到 eval-reports/bench/<日期>/<任务>-<时间>/）
# --concurrency 原样传给包内 runner；经 examples/adapter_bridge.sh 跑 full 组时必须用 --concurrency 1，原因是桥按会话目录差集识别会话号、并发会混淆
# --sleuth-root <路径> 只传给 inference-v1 / pr-lookup-v1 / field-scene-v1：kb_digest 与 kb_source_commit 取自该检出；expert-qa-v1 不传
python3 scripts/eval_bench/run_task.py run --task inference-sleuth-vs-bare --arm full --backend cmd --cmd /path/to/agent --model-id <model>

# 完整诊断组经隔离启动器跑 dsh：命令串是桥，桥要起的 agent 命令是 dsh_isolated.sh；模型密钥放在被测环境变量里
# （默认读 ZAI_CODING_CN_API_KEY，导出 EVAL_LLM_API_KEY_ENV 可换成别的变量名）。
# 只在 macOS 上能跑：没有 /usr/bin/sandbox-exec 时该题记 measurement_failed（桥退 125），不会降级成不隔离。
export ZAI_CODING_CN_API_KEY=<模型密钥>
export SLEUTH_AGENT_CMD='["bash", "<repo>/eval/bench/examples/dsh_isolated.sh"]'
python3 scripts/eval_bench/run_task.py run --task inference-sleuth-vs-bare --arm full --backend cmd \
  --cmd "bash <repo>/eval/bench/examples/adapter_bridge.sh command" --model-id <EVAL_MODEL_ID 同值> \
  --timeout-s 600 --concurrency 1 --reasoning-effort <档位> --max-tokens <上限>

# 对照两组并输出联合表；键不一致、同组比较、network_policy 或预算参数不合矩阵时以退出码 2 退出
python3 scripts/eval_bench/run_task.py compare --baseline <基线运行目录> --candidate <候选运行目录>

# 两侧 runner_commit 不同时默认以退出码 2 退出；确认只改了运行器、题面、评委与剥离规则未变再加 --allow-different-runner，结果标 cross_runner
python3 scripts/eval_bench/run_task.py compare --baseline <基线运行目录> --candidate <候选运行目录> --allow-different-runner

# 评分器修过之后，对已有运行目录只重算 evidence / compliance / usage 三个不调模型的维度，结果写到全新目录（源目录一个字节不动）
python3 scripts/eval_bench/run_task.py rescore <源运行目录> --out-dir <全新目录> [--task <任务 id>] [--pack-dir <包目录>]

# 一份套件 YAML 按顺序跑若干次 run、逐对 compare 并出分维度分桶报表；先 --dry-run 零费用校验，字段见 eval/suites/README.md
python3 scripts/eval_bench/run_task.py suite eval/suites/inference-mini-compare.yaml --dry-run
python3 scripts/eval_bench/run_task.py suite eval/suites/inference-mini-compare.yaml
```

三个新参数与被测对象时间预算：

- `--reasoning-effort <档位>`、`--max-tokens <上限>`：只传给 inference-v1，不设默认值。`openai-api` 后端给了才在请求体里加 `thinking: {type: enabled, clear_thinking: false}` + `reasoning_effort` 与 `max_tokens`；`cmd` 后端导出为 `EVAL_REASONING_EFFORT` / `EVAL_MAX_TOKENS`，隔离启动器把它们写进 dsh 覆盖文件（`agent-default-model` 的 `reasoningEffort`、模型条目的 `maxTokens`）。两个值都记进 `run_meta.reasoning_effort` / `run_meta.max_tokens`，不给记 `null`。
- `--timeout-s`：运行器等待桥的硬超时。桥内的被测对象超时（`EVAL_TIMEOUT_S`）比它早一段（最多 30 秒、不少于 10%，如 600 秒时为 570 秒），这段时间留给桥回写 trace 与会话号。被测对象超时的题记 `valid` + `budget_exhausted`（计入分母，保留会话用量）；运行器硬超时才是 `measurement_failed`。
- 答卷来源：被测对象的 stdout 为空或只有空白时，桥回收 trace 头登记的诊断报告当答卷并拷回本题目录 `diagnose_report.md`，stdout 非空时照旧用 stdout；partial 与逐题记录的 `answer_source` 记 `stdout` / `diagnose_report` / `none`，只作记录，不进比较键、不改测量判定。

`rescore` 不调任何被测模型或评委模型：读回源运行目录的逐题原生结果，只重新执行任务声明里 `evidence`、`compliance`、`usage` 三个评分器（`usage` 产出的维度名是 `efficiency`），正确性判定从源目录的 `dimension_scores.jsonl` 逐题原样承接。新目录 `run_meta.json` 保留源运行的 `kb_digest`、`strip_set_sha256`、`case_ids_sha256`，`runner_commit` 取当前检出，另写 `rescored_from`、`rescored_at`、`recomputed_dimensions`、`preserved_dimensions` 与逐题的 `sandbox_present`；某题沙箱原件目录已被清理时照常重评，但在 stderr 与汇总文件的 `rescore.warnings` 里告警，防止把缺失原件导致的 `unverifiable_citation` 误读成证据纪律变化。`--out-dir` 与源目录相同、在源目录内部、或已存在且非空都以退出码 2 拒绝。重评目录与源目录是同一组别，`compare` 按既有规则拒绝对照；要看新旧评分的差别有两条路：对照组两侧都重评后 `compare <bare 重评目录> <full 重评目录>`，或只重评一侧、与另一组别的源目录 `compare --allow-different-runner`（重评目录的 `runner_commit` 已是当前检出）。完整契约见 `scripts/eval_bench/rescore.py` 的模块 docstring。

`suite` 把「跑哪几组、怎么筛题、谁和谁对照、预算多少」写进一份 YAML（`eval/suites/*.yaml`）：`runs[]` 的键与 `run` 子命令的参数同名，`compare_pairs` 自动调 `compare`，`budget` 设每次运行最多跑几题与测量失败率熔断。`--dry-run` 零费用校验套件结构、任务存在性、筛选结果数量与配对的对照键（同任务、不同组别、同模型标识、同评委、同题集），打印将要执行的命令行；正式跑完读各运行目录的 `dimension_scores.jsonl`，按切片字段分桶、各维度分列写 `suite_report.json`，每个比例带分子与分母，分母小于 10 标小样本，不合成总分。切片字段只投影四套包逐题清单里原生已有的键，自由文本的归一化与 `unmapped_values` 清单在 `scripts/eval_bench/slicing.py`。字段、退出码与报表口径见 [eval/suites/README.md](../suites/README.md)。

### 5.5 扩展指引

新增一个评测维度只改三处，不碰任何 `run_*.py`，也不改包内 runner 或评分器注册表：

1. 新建 `scripts/eval_bench/scorers/<评分器名>.py`，顶层导出 `DIMENSION`、`SCORER_VERSION`、`REQUIRES_TRACE` 与 `score(inp)`。
2. 新建 `tests/bench/test_scorer_<评分器名>.py`，至少含一个合成坏样本必须报错的用例；跑前预检按评分器 `name` 找这个测试文件。
3. 在用到的任务声明的 `scorers` 列表加一行 `{dimension, name, version}`，其中 `version` 与 `SCORER_VERSION` 一致。

加一道题（已有包内）：题目文件加进该包数据目录，`manifest.json` 的 `cases` 加一条；封存包按包内校验脚本更新封存字段（如 `sample_sha256`、`splits.dev.files` / `splits.ood.files`、`ood_seal.files`）。

加一套题（新包）按顺序准备五样：数据目录 `eval/bench/<包名>/`（题目、真值、`manifest.json`）；一个校验脚本（调用 `eval_bench.seal` 与 `eval_bench.asof.overlap_strip_set`）；`manifest.json` 的 `tasks` 节；需要模拟日志或状态机等特殊环境时放包内 `scripts/`；测试写到 `tests/bench/test_pack_<包名>.py`。不需要新 Runner，运行入口仍是 `scripts/eval_bench/run_task.py`；CI 的 `bench-checks` job 随 `eval/bench/**`、`scripts/eval_bench/**`、`tests/bench/**` 改动触发，自动跑四套校验、零 API 预检与 `tests/bench` 全量测试。

## 6 弱基线（确定性、零 API）

四套包各有一组确定性弱基线的固定样例，放在 `tests/bench/fixtures/<包名>-weak-baselines/`。它们只用于检查题目区分度：输入固定、不调任何模型、不改包内评分器，固定样例本身也不属于题目数据（不进各包的 `manifest.json` 哈希与封存字段）。

| 包 | 弱基线 | 评分入口 | 固定读数 |
|---|---|---|---|
| `inference-v1` | `always_already_fixed` / `always_unfixed` / `random_valid_pr` | `score_objective.py score` | `Resolve %` 0.0、`Exact RC %` 0.0 |
| `pr-lookup-v1` | `always_no_existing_fix` / `always_already_fixed` / `cycle_real_prs` | `score_objective.py score` | `Strict Resolve` 6/60（10.0%）、0/60、0/60；`t4a_unfixed_fpr` 0.0、1.0、1.0 |
| `expert-qa-v1` | `all_zero` / `trap_only` / `blank` | `run_qa_eval.py summarize_records` | `avg_score` 0.0、0.0、无；`resolve_denominator` 96、96、0 |
| `field-scene-v1` | `empty_turns` / `cite_all_logs` / `overlong_command` / `read_only_violation` | `score_field_scene.py score_result` | 通过题数 0/14、0/14、0/14、0/14；否决计数 `blank_response` 14、`citation_spam` 14、`command_too_long` 8、`read_only_violation` 10 |

各包 README 的「弱基线」一节给出口径、复算命令与逐项读数。两处读数容易被误读：`pr-lookup-v1` 的 10.0% 是恒答 `NO_EXISTING_FIX` 的真实下限（6 道无修复题），不是 0；`expert-qa-v1` 的空答基线排除在分数与 resolve 的分母之外，读数是「无」而不是 0 分。`field-scene-v1` 四份基线在评分器 v2 下全部 0/14，超长命令与越权两份靠各自的否决计数（8 与 10）区分题目约束。
## 7 语义泄漏抽查（只审计）

`kb-only` 与 `full` 组的知识库按词法引用剥离，不剥语义相近的条目（`docs/adr/0016-eval-dimensions-and-arms.md`）。`scripts/eval_bench/leak_audit.py` 用同一套剥离逻辑逐题生成沙箱（`asof.stage_sleuth_asof`，含本题修复 PR 号 `exclude_prs`，参数与三包运行器一致，规则见 PROTOCOL 第 2 节「剥离的词法规则」；pr-lookup-v1 直接调 `adapt_manifest_cases` 与 `stage_sleuth_sandbox`），扫沙箱内全部 `knowledge/` 与 `references/` 条目，按疑似分排队供人工三分类。脚本不改知识库、不改剥离规则、不下结论；三分类口径、特征权重、阈值 6.0 与分层抽样协议（固定种子 20261231）见 [PROTOCOL.md 第 9 节](PROTOCOL.md#9-语义泄漏抽查)。

```bash
# 全量 150 题（inference-v1 90 + pr-lookup-v1 60），零 API；默认 --kb-mode current-stripped，与 kb-only / full 组一致
python3 scripts/eval_bench/leak_audit.py
# 调试：只跑一包的前 N 题，不跑 field-scene-v1 的 14 题映射
python3 scripts/eval_bench/leak_audit.py --pack inference-v1 --limit 3 --skip-field-scene
```

输出写到 `eval-reports/bench/leak-audit/<日期>/`（gitignore，不入仓）：

- `audit.csv`：疑似分 > 0 的「题号 × 条目」对，含四项分与命中特征。
- `summary.json`：脱敏统计（不含题面原文）、高分段入队清单（每题 Top-1 ≥ 阈值 + 全局 Top-30）、两组固定种子抽样、field-scene-v1 14 题的映射命中（单列，不重复计入 150 题）。
- `review.md`：人工三分类记录的骨架，三分类列由人填。

### 7.1 脱敏统计回填

脱敏统计按批次回填在下表；疑似率 = 每题 Top-1 ≥ 阈值的题数 / 扫描题数，抽样漏检 = 两组抽样里被判「确认泄漏」的对数。初判列是 worker 按 PROTOCOL 第 9.2 节口径的初判，待 owner 终审。

| 批次（输出目录） | 脚本版本 | 剥离规则 | 扫描题数 | Top-1 ≥ 阈值题数（疑似率） | 确认泄漏 | 同域不同根因 | 抽样漏检 |
|---|---|---|---:|---:|---:|---:|---:|
| `2026-12-31/`（含 `review.md` 初判） | `leak-audit-v1.2` | 剥离修补前（#914 之前） | 150 | 68（45.3%；inference-v1 51/90，pr-lookup-v1 17/60） | 初判 1，待终审 | 初判 49 | 初判 0/40 |
| `2026-12-31-post-strip-fix/` | `leak-audit-v1.2` | 含 #914（本题修复 PR 号进 `references/` 剥离清单） | 150 | 67（44.7%；inference-v1 51/90，pr-lookup-v1 16/60） | 初判 0，待终审 | 初判 50 | 初判 0/40（抽样与上一行逐对相同） |

两行的差别全部来自 #914 的剥离规则。重扫后只有 3 对从 `audit.csv` 消失、没有新增对：

- ood_t3_02 ↔ `references/_archive/ascend-mooncake-kv-transfer-triage.yaml`（9.92，初判的唯一确认泄漏；条目以 `PR 11459` 裸写引用修复，现按本题修复 PR 号剥离，该题 Top-1 降到 3.24 不再入队）
- ood_t1_08 ↔ `references/_archive/vllm-ascend-startup-triage.yaml`（0.72）
- vllm-ascend-9845 ↔ `references/_archive/ascend-vllm-spec-decode-mtp-triage.yaml`（6.52）

沙箱内条目上限 591 → 590，高分段入队仍是 76 对（全局 Top-30 补入 dev_t4_01 ↔ `VLLM-ASC-12430`，初判同域不同根因）。同日另有两轮只补通用词表的扫描（权重、阈值、种子未动，见 PROTOCOL 第 9.3 节）：`v1` 首扫 120/150（80.0%），`v1.1` 80/150（53.3%）；输出目录 `2026-12-31-v1-first-scan/`、`2026-12-31-v1.1-second-scan/`、`2026-12-31/`、`2026-12-31-post-strip-fix/`（本机，不入仓）。
