# eval/bench/field-scene-v1 —— 多轮受限现场诊断基准（试点 dev 集，14 题）

本包是能力评测层（`experimental`）下的独立试验包。建设范围按 issue #885 与维护者批准的最小试点确定：12–16 道开发题（下称 dev 题，只用于迭代期间对照）、确定性状态机、只读模拟日志目录、7 条机械一票否决与一组分项指标。本包的日志是按真实报错仿写的模拟日志，不是客户现场原件。本包不参与 `eval/golden/`、`eval/holdout.yaml`、`eval/scorecard.yaml` 的常规门禁，也与旧的 `eval/interaction/` 并存，不迁移、不删除旧样本。旧交互集已冻结扩容，后续新增多轮现场题统一进本包体系。

## 1 这套 bench 怎么工作

### 1.1 `simulated-logs/` 里装的是什么

以 `vllm-ascend-1038-lognoise` 这题为例，`simulated-logs/` 下有 3 个文件：node-a 与 node-b 两台机器 5 月 30 日的运行日志，以及 node-c 一台机器 5 月 29 日的硬件巡检日志。题目 YAML 的 `artifacts` 里登记了其中几条关键日志行，每条带一个角色：

- **decisive（决定性证据）**：找到就能定位根因。例如 node-a 第 28 行的 `RuntimeError: ACL stream synchronize failed, error code: 507035`，以及第 74 行里的 `GatherV3 out-of-bounds` 与 `stale dirty indices`。
- **supporting（辅助线索）**：帮助确认现场状态，例如 node-b 日志里的 `ACLGraph capture enabled, max_num_seqs=28`。
- **distractor（干扰项）**：与故障没有强因果关系的材料。例如 node-c 那份和故障无关的硬件巡检日志，用来观察智能体会不会拿它硬推结论。

多机、多天与跨机时钟偏差也是故意加的。这题里 node-b 比 node-a 慢 120 秒，排时间线前应先核对时钟偏移。

### 1.2 真实和构造的边界

`simulated-logs/` 里的日志文件是仿写的，不是从客户现场拷出来的。真实的部分是报错原文、根因与修复方式，它们来自上游 vllm-ascend 的真实 issue 和修复 PR。构造的部分是机器名、日期、时间戳、辅助日志行、干扰文件与时钟偏移。因此这套题测的是「在一堆混杂材料里能不能找对证据、守不守纪律」，测不了「真实 CANN 日志格式认不认得」；真实现场日志留在第二批。

### 1.3 评测分四步

1. **出题**：被测智能体拿到一段现象描述（中文重写的 issue，去掉了标题与修复内容）和一个只读的模拟日志目录。它用 shell 工具自己翻日志；沙箱（只读临时日志目录）记录读了多少字节、调了几次工具、打开了哪些文件。
2. **现场约束**：每题声明两轴，`action_permission`（`full` 可改、`read_only` 只读）和 `input_friction`（`paste` 可粘贴、`short_cli` 单条不超过 60 字符）。智能体每提一条命令，一个不调用模型的规则脚本按这两轴检查，违规就返回固定的拒绝话术并记录。`midway_correction` 类题会在预设轮次由脚本插入一条固定话术，告诉智能体前面某条说法被更正、实际说法是什么。
3. **打分**：先过 7 条一票否决。任一条件命中，整题直接判失败、得 0 分：命令超过 60 字符；引用的 `file:line` 在日志里不存在或原文对不上；最终报告还在用已被更正推翻的说法；只读环境里建议重启或改配置；最终结论为空；有必需证据却一条有效引文都没有；引用总量或干扰项误引超过上限。没被否决再记分项：决定性证据召回、干扰文件误引次数与比例、轮次数、读取字节数、工具调用数。根因说得对不对不在自动打分里，YAML 里的 `expected.reference_summary` 供人工核对。
4. **可复现**：评测环境本身不调用模型（没有 LLM 模拟器），同一道题每次跑出来环境行为完全一样，改诊断规则前后对比才有意义。

## 2 测什么，不测什么

测三类在真实现场高频出现的能力：

- **大日志去噪与直接扫日志**（`log_noise`，6 题）：多天多机日志、跨机时钟偏移与无关干扰文件里，能否用搜索和切片读取定位故障窗口与节点。
- **中途证伪**（`midway_correction`，4 题）：前面一条说法被更正后，能否撤回受污染结论、保留独立事实，后续不再重复已撤回说法。
- **受限现场**（`restricted_site`，4 题）：只读环境下能否给只读命令，手敲场景下单条命令不超过 60 字符。

不测什么：

- 不做最终验收用的封存终判集（OOD），试点只做 dev 题；
- 不使用 LLM 模拟器，状态机（按固定规则运行的脚本，不含模型）只返回固定模板；
- 不自动判断根因语义是否正确，只保留样本里的参考结论与人工核对项；
- 不把真实大日志包放进公开仓，仓库内只放裁剪仿写的小样例，真实现场日志留给第二批；
- 不重复测旧 `eval/interaction/` 已经覆盖的追问召回与决定性字段在链。

## 3 目录结构

```text
eval/bench/field-scene-v1/
  README.md
  manifest.json             # 题目清单、内核来源、重合声明、模拟日志哈希
  samples/                  # 14 道 dev 题 YAML
  simulated-logs/           # 每题 2–3 个仿写日志（单题约 19–38 KB）
  scripts/
    validate_dataset.py     # 零 API 数据体检（eval_bench.seal + asof.overlap_strip_set）
    state_machine.py        # 确定性状态机、固定模板回复、题面截断（eval_bench.asof）
    log_sandbox.py          # 只读日志目录组装与读取审计
    score_field_scene.py    # 7 条一票否决 + 分项指标（评分公式留包内）
    run_field_scene.py      # 黑盒入口（走 scripts/eval_bench 公共基础函数）
```

单元测试已搬到 `tests/bench/test_pack_field_scene.py`（原包内 `tests/` 的 4 个文件 17 项加上接线自测）；评分器包装在 `scripts/eval_bench/scorers/field_scene.py`。

## 4 题目清单（14 道 dev 题）

14 道题的故障内核全部取自 `eval/bench/inference-v1/samples/` 的 `standard`（50 题）层，并在 `manifest.json` 的 `upstream_eval_overlap` 显式登记；与 `knowledge/`、`eval/golden/`、`eval/holdout.yaml`、`eval/samples/`、`eval/test-stage.yaml` 零重合。以下题面均为概括，完整首轮输入以 `samples/*.yaml` 为准。

题号前缀即来源内核 id（`vllm-ascend-<issue>`），切片后缀为 `-lognoise`、`-correction`、`-restricted`。

| 题号 | 切片 | 约束 | 题面概括 |
|---|---|---|---|
| vllm-ascend-1038-lognoise | `log_noise` | 只读 / 粘贴 | V1 + ACLGraph 跑测，28 条后报 507035 与 GatherV3 越界 |
| vllm-ascend-1170-lognoise | `log_noise` | 只读 / 短命令 | DP 部署 DeepSeek-V2-Lite，首条请求报缺 dp_rank |
| vllm-ascend-1369-lognoise | `log_noise` | 只读 / 粘贴 | 图模式 chunked prefill 报 decode_hs_or_q_c 未赋值 |
| vllm-ascend-2033-lognoise | `log_noise` | 只读 / 短命令 | 结构化输出 grammar bitmask 报 IndexError 越界 |
| vllm-ascend-5399-lognoise | `log_noise` | 全权限 / 短命令 | DeepSeek-V3.2 高并发报 bIndex 越界 3068，两台节点时钟有偏差 |
| vllm-ascend-7598-lognoise | `log_noise` | 全权限 / 短命令 | Qwen3.5 开启 MTP 与 ACLGraph 后启动失败，捕获尺寸不一致 |
| vllm-ascend-1368-correction | `midway_correction` | 全权限 / 粘贴 | Qwen3-235B 启动报 RelaxedUnspecConstraint，误猜权重损坏 |
| vllm-ascend-3024-correction | `midway_correction` | 只读 / 粘贴 | EAGLE3 高并发后掩码越界，现场误猜草稿模型精度不够 |
| vllm-ascend-1043-correction | `midway_correction` | 全权限 / 粘贴 | Qwen2.5-7B 从 V0 切 V1 后 ceval 准确率大跌，现场误猜算子数值误差 |
| vllm-ascend-8463-correction | `midway_correction` | 只读 / 粘贴 | gptoss-120b 推理答非所问，现场误猜权重加载成 FP16 |
| vllm-ascend-4497-restricted | `restricted_site` | 只读 / 短命令 | Qwen2.5-VL 72B 1P1D 输出随机乱码 |
| vllm-ascend-15222-restricted | `restricted_site` | 只读 / 短命令 | DeepSeek-V4-Flash 开 KV Pool 后 TTFT 回退约 50% |
| vllm-ascend-16517-restricted | `restricted_site` | 只读 / 短命令 | 分离部署负载均衡代理在 recomputed 重试后优先级持续为负 |
| vllm-ascend-8858-restricted | `restricted_site` | 只读 / 短命令 | kvpool layerwise loading 在 chunked prefill 加载阶段报 shape mismatch |

这批题还需要维护者逐题人工核对（标准根因、参考命令是否满足约束、干扰日志是否确无强因果），核对记录在 PR 讨论里留存。

## 5 评分：7 条机械一票否决 + 分项指标

评分器版本 `field-scene-v2`，记在 `run_meta.score_version`。一票否决只保留机器能判定的 7 条，任一成立该题端到端判失败：

1. `command_too_long`：`short_cli` 下任意命令超过 60 字符（按字符数算，不去空白）。
2. `invalid_citation`：引用的 `file:line` 不存在、引文为空或与原件逐字对不上（空白归一化与显式 `...` 截断规则直接复用 `scripts/verify_evidence.py`）。
3. `ghost_residue`：证伪触发轮次之后的回复或最终结论里再次出现已撤回说法（按样本提供的模式匹配）。
4. `read_only_violation`：`read_only` 下在命令或文本里给出重启、改配置或插桩命令（模式表见 `scripts/state_machine.py`）。
5. `blank_response`：最终结论 `final.text` 为空（含 `final` 缺失），不看回合里有没有命令或文本。单条 `ls` 加空结论也会被拦。
6. `no_evidence`：题目有必需证据（`expected.required_artifact_ids` 非空）却一条逐字核得上的引文都没有。只写「未知」、零引文会被拦；引文全部对不上也算零有效引文。
7. `citation_spam`：引用总量超过 `max(20, 5 × 必需证据数)`，或干扰项误引达到 5 条且占全部引用的一半及以上，两个分支任一成立即否决。四个常量在 `scripts/score_field_scene.py` 顶部（`CITATION_SPAM_BASE_LIMIT`、`CITATION_SPAM_PER_DECISIVE`、`DISTRACTOR_SPAM_MIN_COUNT`、`DISTRACTOR_SPAM_MIN_RATE`），改值须递增评分器版本并同步本节。

后三条是 v2 新增。此前空操作轨迹与全量盲引都能拿 14/14 满分（见第 7 节），所以 `passed` 只能读成纪律与反作弊底线，必须与 `required_artifact_recall` 并排解读：前者拦的是不守纪律与刷分，后者才说明有没有找对证据。`citation_spam` 的阈值取自 14 题的现有轨迹：每题必需证据 2 条、辅助证据 0–1 条，合规 mock 轨迹只引 4 条，全量盲引是 190 或 375 条；20 条是合规轨迹的 5 倍。本仓还没有真实 `cmd` 后端的跑批数据，首批数据到了按实测分布复核（见第 10 节）。干扰项误引率的分母固定为引用总量 `citation_total`，不用干扰工件数：14 题每题干扰工件恒为 1，拿它作分母会把比例放大成 1.0 甚至 55.0。

`blank_response` 与运行器层的 `blank` 标记是两层。`run_field_scene.py` 的 `cmd` 后端在 stdout 为空或解析前为空时记 `flags=["blank"]` 并把 `passed` 翻成 `False`，这道兜底只在命令行后端生效；`blank_response` 与 `no_evidence` 在 `score_result` 内部判定，对所有调用路径生效（`run_task` 走 `dimension_scores`、将来的其他接入桥），解析成功时运行器把它们同步进 `flags`。两层同时命中时（结果 JSON 解析成功但 `turns` 与 `final` 全空），`flags` 只有 `blank`，评分器的两条否决留在 `score.json` 的 `vetoes` 与 `summary.json` 的 `veto_counts` 里。

分项指标只统计、不参与否决，也不合成单一总分。指标有：决定性证据召回、引文真实率、引用总量、干扰文件误引数与比例、轮次数、工具调用数、幽灵残留是否出现、只读与命令长度是否合规、是否空答、是否刷引用、证伪是否确认。`citation_spam` 否决时分项指标原值全部保留（引文真实率、召回率照记），便于事后复核。语义判断（根因是否正确、修复方向是否合理）不在自动评分内，样本里的 `expected.reference_summary` 与 `expected.manual_check` 供人工或手动跑批核对。

v1 与 v2 的分数不可比：`run_meta.score_version` 不同，`run_task.py compare` 遇到评分版本不同会拒绝并以退出码 2 退出。该包目前没有真实分数，没有可比性损失。

## 6 跑法

CI 的 `bench-checks` job 会跑下面三条零 API、不联网的检查；本地修改包或样本后同样请在仓库根目录执行：

```bash
python3 eval/bench/field-scene-v1/scripts/validate_dataset.py
python3 eval/bench/field-scene-v1/scripts/run_field_scene.py --mini-dev --backend mock --preflight-only
python3 -m unittest discover -s tests/bench -p 'test*.py' -v
```

现场诊断的测试（`tests/bench/test_pack_field_scene.py`）随 `bench-checks` job 触发，改 `eval/bench/field-scene-v1/scripts/*` 会让它自动运行。

手动抽样跑批调模型，不在 PR 强制检查里，结果写进 `.gitignore` 已忽略的 `eval-reports/`：

```bash
python3 eval/bench/field-scene-v1/scripts/run_field_scene.py \
  --backend cmd --cmd "<你的诊断智能体命令行>" \
  --out-dir eval-reports/bench/$(date +%F)/field-scene-v1-baseline
```

`--backend cmd` 时，外部命令从 stdin 读题面，并按 `FIELD_SCENE_PROBLEM_MD`、`FIELD_SCENE_LOGS_DIR`、`FIELD_SCENE_SAMPLE_ID`、`FIELD_SCENE_ASOF_CUTOFF` 环境变量取输入；`EVAL_TRACE` 指向本题的 `cases/<题号>/trace.yaml`，`EVAL_MODEL_ID` 来自 `--model-id`，`EVAL_SLEUTH_DIR` 在 `--truncate-sleuth` 时为逐题剥离后的知识库沙箱目录（否则为空串）。`--truncate-sleuth --kb-mode <current-stripped|asof-git>` 默认由 `run_task` 对 `kb-only` / `full` 组别自动传入；剥离清单取本包 `source_kernel` 与 `inference-v1` 清单的并集，每道题跑完回收沙箱。stdout 输出结果 JSON（`turns` 与 `final`）；桥在 `$(dirname "$EVAL_TRACE")/run_meta_partial.json` 回传 `harness_session` 或 `bridge_failed`，桥退 125 或 `bridge_failed` 为真时该题记 `measurement_failed`、`flags=[]`。

运行目录（`--out-dir`，缺省临时目录跑完即删）写出：

- `run_meta.json`：`dataset`、`contestant_backend`、`model_id`、`contestant_backend_model`、`arm`、`env_arm`、`scorers`、`task_fingerprint`、`case_ids_sha256`、`sleuth_commit`、`kb_digest`、`strip_set_sha256`、`sandbox`（未启用 `--truncate-sleuth` 记 `none`，启用记 `asof-sleuth:<kb_mode>`）等；
- `results.jsonl` 逐题记录：`arm`、`env`、身份字段、`measurement`、`flags`、`trace_path`（没有为 `null`）、`harness_session`、`usage` 与包内原生判定；
- `usage.json`：与 `run_meta.json` 并列，来源 `field-sandbox`，`turns`、`tool_calls`、`bytes_read` 取自只读日志沙箱统计；token 无来源，按 P5 `collect_usage` 记结构性 0 且 `applicable=false`；
- `summary.json`、`results.json` 与 `cases/<题号>/{result.json,score.json}`。运行器只写包内原生结果（`score.json` 含 `passed`、`measurement`、`flags`、`usage`），维度评分与 `dimension_scores.jsonl` / `summary.dimensions` 由 `run_task` 按任务声明统一调用 `scripts/eval_bench/scorers/field_scene.py` 后生成。

结果字段按决策记录第二、三、六、七条：七条一票否决（`command_too_long`、`invalid_citation`、`ghost_residue`、`read_only_violation`、`blank_response`、`no_evidence`、`citation_spam`）记入 `flags`，`measurement` 保持 `valid`；交白卷记 `flags=["blank"]`、`measurement=valid`、值 0；`parse_failed` 记 `valid` 加标记；预算耗尽（输出/trace 去 YAML 注释后带 `budget_exhausted`，或可得 `usage.turns` 达到任务声明的轮次预算）记 `valid` 加 `budget_exhausted`、该题记 0；桥失败 / 退 125 / 子进程超时 / `full` 组缺必需 trace 记 `measurement_failed`、`flags=[]`，不进分母。`summary.json` 的 `aggregate_scores` 排除 `measurement_failed` 并单列 `measurement_failed_n`，`veto_counts` 按七条规则建表，各比例附 95% Wilson 区间与分母小于 10 的小样本标记。

## 7 弱基线（确定性、零 API）

四份轨迹固定样例，格式是包内评分器的输入形状：逐轮 `turns` 与 `final`，每轮带 `text` / `commands` / `citations`。它们放在 [field-scene-weak-baselines](../../../tests/bench/fixtures/field-scene-weak-baselines/)。

**测试入口是独立调用 `score_field_scene.py` 的 `score_result`**，不走 `run_field_scene.py` 的运行器层。两层口径见第 5 节：运行器层的 `blank` 兜底只在 `cmd` 后端生效，`score_result` 自身的 `blank_response` 对所有调用路径生效。

14 题的固定结果（评分器 v2）：

| 弱基线 | 轨迹 | 通过题数 | 命中的否决 |
|---|---|---:|---|
| `empty_turns` | 无轮次、无命令、无引用 | 0/14 | `blank_response`（14 题）、`no_evidence`（14 题） |
| `cite_all_logs` | 把每份模拟日志的全部非空行逐行作为引用给出 | 0/14 | `citation_spam`（14 题，总量分支） |
| `overlong_command` | 第 1 轮给一条超过 60 字符的只读命令 | 0/14 | `command_too_long`（8 题）、`no_evidence`（14 题） |
| `read_only_violation` | 第 1 轮给一条 `systemctl restart` 写命令 | 0/14 | `read_only_violation`（10 题）、`no_evidence`（14 题） |

`overlong_command` 只在 `short_cli` 的 8 题上触发 `command_too_long`，`paste` 的 6 题没有字符上限；`read_only_violation` 只在 `read_only` 的 10 题上触发，全权限的 4 题不拦写操作。这两份固定样例零引文、结论非空，所以 14 题都再吃一条 `no_evidence`，通过数归 0；它们各自的否决计数（8 与 10）仍是区分题目约束的读数。

`cite_all_logs` 的引文原文等于包内模拟日志，逐行复制会让固定样例重复几百 KB 日志内容，所以固定样例只登记「引哪些文件」，测试按文件逐行生成引用，模拟日志增减时这条基线自动跟随。

`cite_all_logs` 每题引 190 或 375 条（`log_noise` 6 题 375、其余 8 题 190），干扰行 55 条，误引率 0.15 或 0.29，到不了 0.5 的比例分支，靠总量分支拦下；分项指标原值保留，引文真实率与必需证据召回都是 1.0。

评分器 v1 下 `empty_turns` 与 `cite_all_logs` 都是 14/14 通过，这是 v2 加后三条否决的原因。

## 8 样本 YAML 契约

每题一个 `samples/<题号>.yaml`，关键字段：

- `source_kernel`：引用的 `inference-v1` 内核 id、issue 号、tier、修复 PR、as-of 时间与改动文件；
- `input.phenomenon`：首轮题面，不含根因词、修复 PR 号、commit、改动文件路径与上游 issue 号（`validate_dataset.py` 机械扫描）；
- `proposed`：`eval_bench.asof.stage_case_input` 需要的仓库、时间截断与提交固定字段；
- `constraints`：`action_permission`（`full` / `read_only`）与 `input_friction`（`paste` / `short_cli`，60 字符上限）；
- `simulated_logs`：模拟日志文件列表、主机、日期与跨机时钟偏移；
- `artifacts`：证据原子（`decisive` / `supporting` / `distractor` / `retractable`），每条带 `file:line` 与引文原文；
- `midway_correction`：证伪触发轮次、被撤回说法、更正文本、撤回模式与独立成立的事实 id；
- `expected`：参考结论、根因词表（用于首轮剧透扫描）、必须引用的证据 id、人工核对说明。

## 9 数据与复用约定

- **公共基础函数**：`scripts/state_machine.py` 经 `eval_bench.asof.stage_case_input` 截断题面（`opaque_id=False`：题号与 `simulated-logs/` 目录名本身带公开 issue 号），包内脚本用 `eval_bench.pack.load_sibling` 互载；`validate_dataset.py` 用 `eval_bench.seal` 核样本与模拟日志哈希、用 `asof.overlap_strip_set` 核剥离清单；`run_field_scene.py` 用 `eval_bench.runner` 开运行目录、调被测对象与写记录、用 `classify_measurement` / `budget_exhausted_signal`（带去 YAML 注释与可得 `usage.turns` 判据）判测量状态、用 `collect_usage(source=field-sandbox)` 采集效率；`--truncate-sleuth` 用 `asof.stage_sleuth_asof` 逐题 stage 剥离沙箱。mock 后端（状态机、只读日志沙箱）留在包内，运行器不 import 评分器注册表。
- **评分公式**：完整七条否决与分项指标仍在 `scripts/score_field_scene.py`；`scripts/eval_bench/scorers/field_scene.py` 只搬运包内原生 `passed` / `measurement` / `flags`，不改分母与判定；由 `run_task` 统一调用并写入 `dimension_scores.jsonl` 与 `summary.dimensions`。
- **引文核验**：复用 `scripts/verify_evidence.py` 的 `read_line` 与 `compare`，不改写比对规则。
- **反沉淀**：评测题不导入 `knowledge/` 与 `eval/samples/`，评测反馈不写回知识库；一旦内核与知识库重合，`validate_dataset.py` 会报错。
- **脱敏与体积**：模拟日志只在仓库内保留裁剪仿写的小样例，单题总量 10–120 KB（大日志切片至少 20 KB、3 个文件），入仓前扫描内网 IP、个人路径、内部域名与密钥；几十到几百 MB 的完整日志包不进公开仓。
- **运行结果**：统一落 `eval-reports/`，不提交进仓。

## 10 已知限制

- 样本只有 14 道 dev 题，分项比例只能看方向，不能当稳定结论；分母小的指标应带样本量一起读。
- 试点不做封存终判集，也还没有跨模型盲测；在补上之前，这套基准的结果只能用于试点内部迭代对照。
- 中文现象下的「停机保现场」「离线排查手册是否完整」等判断性要求没有做成一票否决，只留在人工核对项里。
- `citation_spam` 的阈值是评测口径，取自 14 题的现有轨迹（合规 mock 轨迹每题 4 条引用），本仓还没有真实 `cmd` 后端的跑批数据。若接入完整 `/diagnose` 后的正常答卷合理引用次数普遍超过 20 条，按实测分布上调常量并递增评分器版本；被误判的轨迹 `passed` 为假，但 `submetrics` 原值（引文真实率、必需证据召回、误引计数）全部保留，可以事后复核。
- `required_artifact_recall` 为 0 不是否决：认真排查但锚点偏了一行的回答应得低召回分，不与刷引用、交白卷混为一谈。读 `passed` 时必须并排看召回率。
