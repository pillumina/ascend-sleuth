# eval/bench 接入协议

本文写清一个被测对象（模型接口或命令行程序）要怎么接进 `eval/bench/` 的三套评测包：会收到什么、要交什么、运行器会记下什么。读者是写接入脚本的人，以及要判断两份结果能不能比的评审。各包的题目与评分细则在自己的 README 里，本文不重复。

运行器公共部分在 `scripts/eval_bench/`：`runner.py`（调一次被测对象、开运行目录、写记录）、`asof.py`（按 git 历史截断沙箱、生成盲化题面）、`stats.py`、`seal.py`、`parse.py`。三套包的 `run_*.py` 只负责选题、拼提示词和调用评分器。

## 1 两种后端

| 后端 | 运行器做什么 | 适用 |
|---|---|---|
| `openai-api` | 把题面文本 POST 到 OpenAI 兼容的 `/chat/completions`，默认带 `temperature: 0.0`，`--seed` 给了才带 `seed` | 量一个裸模型 |
| `cmd` | 起一个子进程，题面走 stdin，答卷取 stdout | 接任意 agent 或封装脚本（含 ascend-sleuth） |

`--temperature` 负数表示不发送该字段、用服务端默认值；实际用值写进运行记录。

## 2 `cmd` 后端的输入

stdin 默认是题面原文（pr-lookup-v1 会在末尾追加结构化输出要求）；加 `--cmd-json` 后是一个 JSON 对象。

| 包 | `--cmd-json` 的 stdin 结构 | 工作目录 |
|---|---|---|
| inference-v1 | `{"case_id", "meta", "problem_md", "paths"}` | 本题的工作目录 `cases/<样本 id>/` |
| pr-lookup-v1 | `{"case_id", "meta", "prompt"}` | 继承运行器当前目录 |
| expert-qa-v1 | `{"id", "question", "asof_cutoff_utc"}` | 继承运行器当前目录 |

环境变量：

| 变量 | 含义 | inference-v1 | pr-lookup-v1 | expert-qa-v1 |
|---|---|---|---|---|
| `EVAL_CASE_ID` | 题目 id。inference-v1 是哈希别名 `case-<12 位>`，不含 issue 编号 | ✓ | ✓ | 不透出 |
| `EVAL_PROBLEM_MD` / `EVAL_PROMPT_MD` | 题面文件路径 | ✓ | ✓ | 不透出 |
| `EVAL_CASE_META` | 盲化元数据文件路径。inference-v1 不含分层标签；pr-lookup-v1 是脱敏视图，不含 `track`、`symptom_type` | ✓ | ✓ | 不透出 |
| `EVAL_ASOF_CUTOFF` | 截止时间 | ✓ | ✓ | 不透出 |
| `EVAL_REPOS_DIR` | as-of 源码快照目录；没启用时为空串 | ✓ | ✓（给了 `--repo-path` 才有） | 不透出 |
| `EVAL_SLEUTH_DIR` | 截断后的 ascend-sleuth 知识库目录；没启用时为空串 | ✓ | 不透出 | 不透出 |
| `EVAL_WORK_DIR` | 本题工作目录 | ✓ | 不透出 | 不透出 |
| `EVAL_TARGET_TAGS` | 待判定的版本 Tag 列表（JSON 数组） | 不透出 | ✓ | 不透出 |
| `EVAL_TRACE` | 可选的 trace 输出路径 | ✓ | ✓ | ✓ |

inference-v1 的 `--cmd` 字符串里可以用 `{case_id}`、`{problem_md}`、`{case_meta}`、`{work_dir}`、`{repos_dir}`、`{sleuth_dir}` 占位符，运行器会替换成实际值。

### `EVAL_TRACE`（可选）

运行器为每道题给出一个文件路径，被测对象可以把诊断或检索过程写进去，不写也不影响评分。格式沿用 `skills/diagnose/references/diagnosis-trace.md` 的事件结构（顶层 `session_id`、`trace` 列表，每个事件带 `role` 与内容）。写进去的好处是评审可以用 `python3 scripts/verify_evidence.py <trace> --root <快照目录>` 核对引文与原件是否一致，inference-v1 以后可以据此加一项不依赖评委的确定性检查。

## 3 `cmd` 后端的输出

| 包 | stdout 契约 | 解析方式 |
|---|---|---|
| inference-v1 | 自由文本（诊断与补丁），由评委模型打分 | 原样保存 |
| expert-qa-v1 | 自由文本，由评委按评分细则打分 | 原样保存 |
| pr-lookup-v1 | 末尾一个 ```json 块，字段见 `pr-lookup-v1/SCHEMA.md` 第 4 节 | 依次尝试：整段是 JSON → 最后一个能解析的围栏块 → 最后一个括号配对的对象；都没有记为空答卷（`parse_ok=false`） |

退出码：被测对象退非 0 且 stdout 为空，inference-v1 记为 `refusal`；超时记 124；其他情况照常解析 stdout。pr-lookup-v1 的沙箱准备失败（例如镜像里已经包含修复 commit）记为 `sandbox setup failed`，不交给被测对象。

## 4 运行记录

每次运行一个目录，默认在 `eval-reports/bench/<日期>/<包>-<run-name>/`（`--out-dir` 可改）。目录里固定有：

- `results.jsonl`（expert-qa-v1、inference-v1）或 `predictions.jsonl` + `raw_runs.jsonl`（pr-lookup-v1）：逐题一行，含答卷、退出码、耗时、token 用量、评委原始输出。
- `run_meta.json`：运行级配置，同一份内容也放进 `summary.json` / `score_summary.json`。字段：`runner_version`（取 `scripts/eval_bench/__version__.py` 里的版本号）、`contestant_backend_model`、`temperature`、`seed`、`judge_models`、`system_prompt_sha256`、`pack_sha256`（题库哈希）、`sleuth_commit`、`sandbox`（`none` / `repos` / `asof-sleuth:current-stripped` / `asof-sleuth:asof-git`）、`created_at`。逐题记录里的 `run_meta_sha256` 是这份内容的哈希：两条记录的哈希相同，才是在同一配置下产生的。

inference-v1 另有 `outcomes.json`（评分器输入，带 `score_version`）。目录里已有结果文件时运行器拒绝再跑（退 2），续跑同一目录加 `--append`。

## 5 退出码

| 码 | 含义 |
|---|---|
| 0 | 正常结束 |
| 1 | 数据集体检失败，或预检失败（expert-qa-v1） |
| 2 | 参数错误、筛选为空、输出目录已有记录、评分输入不是 outcomes 格式、`compare` 两侧评分版本不同 |

## 6 与 `scripts/agent_adapter.py` 的关系

`scripts/agent_adapter.py` 是 stage runner 用的适配器：读 `SLEUTH_OUTPUT`、`SLEUTH_TRACE`、`SLEUTH_OUT`、`SLEUTH_ROOT`、`SLEUTH_SAMPLE_ID`，从 `tasks.json` 取样本，把报告写到 `SLEUTH_OUT`。bench 用的是本文的 `EVAL_*` 协议。两套不合并，但可以对接：

- `eval/bench/examples/adapter_bridge.sh` 是一个 20 行的桥：它在 bench 的 `cmd` 后端里被调用，把 `EVAL_*` 换算成 `SLEUTH_*`，再把 stdin 题面写成一个临时 `tasks.json` 交给 `agent_adapter.py`。适合想用 stage runner 的 agent 跑 bench 的场合。
- trace 文件格式两边相同，所以 `verify_evidence.py` 对两边都能用。

## 7 迁移与抽取时的约束

- 三套包各自的评分公式不进 `scripts/eval_bench/`。「什么算答对」是每套题自己的口径。
- 包内脚本互相引用用 `eval_bench.pack.load_sibling`（按文件路径加载），不用 `import score_objective`：两套包都有同名文件，放在同一个进程里会串包。
- 新增一个评测包时，先复用 `runner.open_run_dir`、`runner.openai_contestant`、`runner.cmd_contestant`、`runner.write_run_meta`，再写题目与评分。
