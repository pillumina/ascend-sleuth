# eval/suites/ —— 最小套件运行器

维护者用一份 YAML 描述「跑哪几组、怎么筛选题目、谁和谁对照、预算多少」，`run_task.py suite` 按顺序跑完并出分维度分桶报表；改动前后不必手敲一串命令。先用 `--dry-run` 零费用检查配置，再正式跑：

```bash
python3 scripts/eval_bench/run_task.py suite eval/suites/inference-mini-compare.yaml --dry-run   # 别名 --preflight-only
python3 scripts/eval_bench/run_task.py suite eval/suites/inference-mini-compare.yaml [--out-root <目录>]
```

`runs[]` 的键与 [`run`](../bench/README.md#54-执行模型与怎么跑) 子命令的参数同名（`model_id` 对应 `--model-id`），`compare_pairs` 自动调 `compare`。套件不改 `run` / `compare` 的语义，它们各自的拒绝规则照常生效；套件做的是在花钱之前把能静态看出的不合规先报出来。开箱可用的例子是 [inference-mini-compare.yaml](inference-mini-compare.yaml)，真实运行需要的外部条件写在该文件头注。

## 1 套件字段

顶层四节，`runs` 必填：

| 键 | 必填 | 取值与含义 |
|---|---|---|
| `suite` | 可选 | 套件名，字母数字与 `._-`，用作默认输出目录名；不给取文件名 |
| `runs` | 必填 | 非空列表，每项一次 `run`，按下表 |
| `compare_pairs` | 可选 | 列表，每项 `baseline`、`candidate`（都是 `runs` 里的 `name`）与可选的 `allow_different_runner`（默认 `false`，含义同 `compare --allow-different-runner`） |
| `budget` | 可选 | `max_cases`（正整数）：每次运行最多跑几题，取筛选结果按清单顺序的前 N 题；`abort_on_measurement_failed_rate`（0 到 1）：某次运行跑完后的逐题测量失败率超过它，后续运行与对照不再执行 |
| `report` | 可选 | `slice_by`：切片字段名列表，默认按该包登记的全部切片字段分桶（见第 4 节） |

`runs[]` 每项：

| 键 | 必填 | 说明 |
|---|---|---|
| `name` | 必填 | 运行名，字母数字与 `._-`，用作输出目录名与配对引用 |
| `task` | 必填 | 任务 id，即各包 `manifest.json` 的 `tasks` 节里的 `id` |
| `arm` | 任务只声明一个组别时可省 | `bare` / `kb-only` / `full` |
| `backend`、`cmd`、`model_id`、`model`、`api_base`、`api_key`、`judge`、`judge_model`、`judge_base`、`judge_key`、`concurrency`、`timeout_s`、`reasoning_effort`、`max_tokens`、`sleuth_root`、`append`、`pack_dir`、`tests_root` | 可选 | 与 `run` 子命令同名参数一一对应；`judge_model` 可写单个值或列表（对应可重复的 `--judge-model`），只在 `judge: true` 时生效。密钥建议放被测环境变量，不写进随仓库提交的文件 |
| `ids` | 可选，与 `selector` 二选一 | 题号列表或逗号分隔串，透传成 `--ids` |
| `selector` | 可选，与 `ids` 二选一 | 对象，键是该包登记的切片字段，值是标准值或标准值列表（第 4 节）；多个键取交集 |
| `subset` | 可选 | 只做核对：必须与任务声明的 `subset` 相同。`subset` 由任务声明决定，`run` 没有覆盖它的参数 |
| `out_dir` | 可选 | 该次运行的输出目录；不给落到 `<out-root>/<name>`，`out-root` 默认是 `eval-reports/bench/suites/<套件>/<时间>/` |

两个方案文档里列过、`run` 子命令却没有的键会被拒绝并说明原因：`truncate_sleuth` 与 `kb_mode` 不是 `run` 的参数，是否 `--truncate-sleuth` 由任务声明 `env.<arm>.kb_mode` 决定，`run_task` 自动传入。`field-scene-v1` 的 `run` 不透传 `--ids`，所以该包不能用 `ids` / `selector` 筛题，`--dry-run` 会报出来。

## 2 `--dry-run` 校验什么

零费用，不创建任何目录。结构层先查（类型、未知键、重复 `name`、预算取值），过了再查语义层；任一层有错以退出码 2 退出，所有原因一次打印到 stderr，最后一行 `DRY_RUN_STATUS=FAIL`。通过时打印每次运行的命令行、筛选出的题数与分桶，以及每对 `compare` 的命令行，最后一行 `DRY_RUN_STATUS=PASS`。命令行里的路径按仓库相对形态显示，执行时用绝对路径。

语义层逐项：

- 任务存在性：`task` 在 `eval/bench/*/manifest.json` 的 `tasks` 节里能找到；`arm` 在声明的组别里；任务声明本身通过 `run` 的预检（评分器可导入、版本一致、测试文件存在）；`concurrency` 与 `reasoning_effort` / `max_tokens` 只给接受它们的包。
- 筛选结果数量：复用各包运行器自己的选题函数算出 `subset` 的题数，再按 `selector` / `ids` 过滤、`max_cases` 截断；结果为空、`ids` 含清单里没有的题号、`selector` 的字段或值不是该包登记的标准值都报错。显式 `ids`、`selector` 命中或 `max_cases` 截断时把最终题号作为 `--ids` 传入，运行器跑的正是计划里的题。
- 配对的对照键（都是 `compare` 跑完才拒绝、这里提前报的）：两侧任务相同（数据集、评分器、任务指纹一致）；组别不同（`arm` 相同没有对照意义）；题集相同（`case_ids_sha256` 一致，两侧用同一个 `subset` / `ids` / `selector`）；`model_id`、`judge_model`、`sleuth_root`、`reasoning_effort`、`max_tokens` 一致；任一侧不是 `backend: mock`；`cmd` 后端给了 `model_id`。
- 输出目录：显式 `out_dir` 已存在且非空时报错（`run` 会拒绝再跑），续跑要加 `append: true`。

## 3 执行、预算与退出码

正式运行按 `runs` 顺序逐个调 `run`，全部返回 0 后逐个调 `compare`，最后读各运行目录的 `dimension_scores.jsonl` 出报表并写 `<out-root>/suite_report.json`。每次运行完成后按正确性维度的逐题记录算测量失败率（一题一条；任务没有正确性维度时按任一维度失败算），超过 `abort_on_measurement_failed_rate` 即停止，退出码 3。某次 `run` 退非 0 也停止后续，退出码 2。已完成的运行仍进报表。

| 退出码 | 含义 | stdout 末行 |
|---|---|---|
| 0 | 全部完成（`--dry-run` 通过，或运行与对照都成功） | `DRY_RUN_STATUS=PASS` 或 `SUITE_STATUS=DONE` |
| 2 | 校验不过；或某次 `run` 失败；或某对 `compare` 退非 0 | `DRY_RUN_STATUS=FAIL`、`SUITE_STATUS=FAILED` 或 `SUITE_STATUS=COMPARE_FAILED`（后两者打印到 stderr） |
| 3 | 预算熔断 | `SUITE_STATUS=ABORTED`（stderr） |

## 4 分桶报表与切片字段

报表按运行、按切片字段、按标准值分桶，每个桶与每次运行整体都把各维度分列（`correctness`、`evidence`、`compliance`、`efficiency` 等，以该任务声明的为准），不合成单一总分。每个比例同时给分子与分母（如 `correctness 3/10（30.0%）`），非二值维度给 `mean` 与 `n`，分母为 0 写「分母为 0，无数据」并给出不适用、未记录、测量失败的题数；分母小于 10 的比例标「小样本，仅作定性参考」。聚合复用 `run_task._aggregate_dimensions`，`measurement_failed` 不进分母，与单次运行 `summary.json` 的 `dimensions` 同一口径。

切片字段来自四套旧包逐题清单里原生已有的键，`scripts/eval_bench/slicing.py` 只做只读投影，不补造旧包没有的 `scale` 或局点标签，也不改封存题的一个字节：

| 包 | 切片字段 | 原生位置 | 标准值 |
|---|---|---|---|
| `inference-v1` | `sleuth_category` | `manifest.json` 的 `cases[].category`（清单 `summary.by_sleuth_category` 的逐题来源） | `interrupt`、`precision`、`performance` |
| `inference-v1` | `root_cause_axis` | `cases[].root_cause_axis` | `dist`、`model`、`ops`、`pd`、`runtime` |
| `pr-lookup-v1` | `domain` | `cases[].domain` | 同上五个 |
| `field-scene-v1` | `slice` | `cases[].slice` | `log_noise`、`midway_correction`、`restricted_site` |
| `expert-qa-v1` | `domain` | `<split>/tasks.json[]` 的 `domain` | `D1_tools_ops_profiling` 到 `D6_real_issues_traps_triage` |

自由文本（现场包 `env_profile.yaml` 的 `stack`、`hardware`、`scale`）的归一化在同一模块：折叠空白、转小写、剥离尾部版本号（`vllm-ascend 0.13` → `vllm-ascend`）后，依次试标准值精确匹配、别名表、有序正则规则（`1024 卡集群` 与 `1024p` 归到 `large-cluster`）。未命中任何规则的值不丢弃，报表在每个切片字段下把它单列成 `unmapped_values`（形如 `unmapped:64 卡集群`），维护者据此补别名或规则；标准值、别名表与正则规则都在该模块的 `VOCABULARIES` 一处。

## 5 与 `rescore` 的衔接

`rescore` 产生的目录与源目录是同一组别，`compare` 会拒绝这一对，套件的配对检查也会在 `--dry-run` 阶段报出来。要看新旧评分器的差别，走 [`eval/bench/README.md` 5.4 节](../bench/README.md#54-执行模型与怎么跑) 的两条路：两侧都重评后 `compare <bare 重评目录> <full 重评目录>`，或只重评一侧、与另一组别的目录 `compare --allow-different-runner`。套件的 `compare_pairs` 只引用本套件里的运行名，对照已有目录直接用 `run_task.py compare`。
