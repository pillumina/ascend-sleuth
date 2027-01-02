# eval/bench 接入协议

本文写清一个被测对象（模型接口或命令行程序）要怎么接进 `eval/bench/` 的四套评测包：会收到什么、要交什么、运行器会记下什么。读者是写接入脚本的人，以及要判断两份结果能不能比的评审。各包的题目与评分细则在自己的 README 里，本文不重复。

运行器公共部分在 `scripts/eval_bench/`：`runner.py`（调一次被测对象、开运行目录、写记录）、`asof.py`（按 git 历史截断沙箱、生成盲化题面）、`stats.py`、`seal.py`、`parse.py`。四套包的 `run_*.py` 只负责选题、拼提示词和调用评分器；任务声明、评分器注册表与统一入口见 `run_task.py` / `tasks.py` / `scorers/`。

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
| `EVAL_SLEUTH_DIR` | 截断后的 ascend-sleuth 知识库目录；没启用时为空串 | ✓ | ✓（`--truncate-sleuth` 时为逐题剥离沙箱，否则为空串） | 不透出 |
| `EVAL_MODEL_ID` | `cmd` 后端 `--model-id` 的值（未给时为空串），与 `run_meta.contestant_backend_model` 同值 | ✓（cmd） | ✓（cmd） | ✓（cmd） |
| `EVAL_WORK_DIR` | 本题工作目录 | ✓ | 不透出 | 不透出 |
| `EVAL_TARGET_TAGS` | 待判定的版本 Tag 列表（JSON 数组） | 不透出 | ✓ | 不透出 |
| `EVAL_TRACE` | 可选的 trace 输出路径 | ✓ | ✓ | ✓ |
| `EVAL_SLEUTH_SOURCE_ROOT` | 剥离前的源检出根（`--sleuth-root`），桥做读隔离时禁掉它的答案目录 | ✓ | 不透出 | 不透出 |
| `EVAL_TIMEOUT_S` | 被测对象的时间预算：`--timeout-s` 减去留给桥回写的一段（最多 30 秒、不少于 10%），早于运行器的硬超时 | ✓ | 不透出 | 不透出 |
| `EVAL_REASONING_EFFORT` / `EVAL_MAX_TOKENS` | `--reasoning-effort` / `--max-tokens` 的值，不给为空串 | ✓ | 不透出 | 不透出 |

field-scene-v1 的 `cmd` 后端额外透出 `FIELD_SCENE_SAMPLE_ID`、`FIELD_SCENE_PROBLEM_MD`、`FIELD_SCENE_LOGS_DIR`、`FIELD_SCENE_ASOF_CUTOFF`、`EVAL_MODEL_ID`、`EVAL_SLEUTH_DIR`（`--truncate-sleuth` 时为逐题剥离沙箱，否则空串）与 `EVAL_TRACE`；桥可在 `$(dirname "$EVAL_TRACE")/run_meta_partial.json` 回传 `harness_session` 或 `bridge_failed`，退出码 125 或 `bridge_failed` 为真时该题记 `measurement_failed`、`flags=[]`。

inference-v1 的 `--cmd` 字符串里可以用 `{case_id}`、`{problem_md}`、`{case_meta}`、`{work_dir}`、`{repos_dir}`、`{sleuth_dir}` 占位符，运行器会替换成实际值。

pr-lookup-v1 加 `--truncate-sleuth` 时按题 staging 剥离后的 ascend-sleuth 沙箱（`current-stripped` 或 `asof-git`），把它的路径透出到 `EVAL_SLEUTH_DIR`，单题结束即回收（`--keep-sandbox` 保留）；沙箱只含读侧目录，没有 `scripts/` 与 `.git`。未启用或准备失败按同一口径处理：准备失败该题记 `measurement_failed`，不交给被测对象。

### 剥离的词法规则

`--truncate-sleuth` 的逐题知识库沙箱按词法引用删条目，不做语义判断：一条条目引用了要剥离的 issue 号或 PR 号就整条删除，语义相近但没引用编号的条目不删。所以「剥离了本题的知识库」不能读成「本题答案已全部移除」（`docs/adr/0016-eval-dimensions-and-arms.md` 第一节）。

PR 号认这些写法：`pull/N`、`#N`、`PR #N`、`PR:N`，以及不带 `#` 的裸写 `PR N`。`PR` 与数字之间允许换行，所以 YAML 折行的 `fix PR` 换行后缩进写 `11459` 也算引用。`PR` 前面紧挨英文字母或数字的不算：`950PR 1784/1561` 是昇腾芯片算力表，不是 PR 引用。issue 号认 `issues/N`、`pull/N`、`VLLM-ASC-N` 与 `vllm-ascend#N`。

两层读侧用的清单不同：

| 目录 | 按什么删 |
|---|---|
| `knowledge/`、`postmortems/` | 本题的 issue 号与修复 PR 号、其他评测题的 issue 号与修复 PR 号、清单登记的重叠路径 |
| `references/` | 本题的 issue 号、本题的修复 PR 号、清单登记的重叠路径 |

`references/` 不按其他题的修复 PR 号删：那里是多主题的先验文档，一份文档会提到几十个 PR，若按全部评测题剥离，任一题的一个三位跨仓 PR 号就能让一份活跃文档在整包题目下都被删掉。`current-stripped` 与 `asof-git` 两种沙箱方式都按这张表剥离；`asof-git` 导出的是截止时刻的仓库内容，修复早于 issue 的题在该时刻已经可能有文档引用修复 PR。

修改这类规则会改变沙箱内容。`kb_digest` 只覆盖 `knowledge/` 与 `references/` 的内容，`strip_set_sha256` 只记本轮剥离清单，两者的计算方式都不随剥离规则的代码实现变化，所以剥离规则的改动不能靠它们隔离。隔离靠 `run_meta.json` 的 `runner_commit`（运行器所在的提交）：修改前后的运行默认不能比较，`compare` 以退出码 2 退出；确认只改了运行器而题面、评委提示词与剥离规则未变时，加 `--allow-different-runner` 放行，结果标 `cross_runner`。改了剥离规则本身仍须升评分器版本或重跑基线。

### 断网怎么强制

运行协议要求的断网由隔离启动器 [examples/dsh_isolated.sh](examples/dsh_isolated.sh) 强制，不靠被测对象自觉。它把 dsh 放进 macOS Seatbelt（`/usr/bin/sandbox-exec`）运行。网络只放行到桥起的本地反代端口（[examples/llm_proxy.py](examples/llm_proxy.py)）。反代的上游 base URL 由 `EVAL_LLM_UPSTREAM` / `EVAL_LLM_UPSTREAM_PORT` / `EVAL_LLM_PROXY_PATH` 拼成，允许清单从它派生：只放行该前缀下的 `POST …/chat/completions`、`POST …/responses` 与 `GET …/models`（pi-ai 的 OpenAI 兼容接口与 dsh 的模型发现）；CONNECT 隧道、带绝对 URI 的代理请求与清单外路径回 HTTP 403、不转发。反代不记 Authorization、请求体与查询串，每个请求往请求日志追加一行 `METHOD path -> status`，反代自己拒转的行末尾多一个 `refused`（上游也可能回 403，靠它区分）。每次启动 dsh 之前，桥用同一份 profile 在沙箱内对 `192.0.2.1:443`（TEST-NET-1）做一次 TCP connect，内核必须回 `EPERM`，拿不到就写 `bridge_failed` 退 125，不降级。文件规则三条：

| 规则 | 范围 |
|---|---|
| 写入放行 | 本题目录、`$DSH_HOME/sessions`、`$DSH_HOME/storages`、`/private/tmp`、`/private/var/folders`、`/dev`、dsh 的 `profiles/headless/cordis.yml` |
| 读取禁止 | 源仓库的 `knowledge/`、`references/`、`postmortems/`、`eval/bench/`、`eval/golden/`、`oracles/`；整个运行报告树（本题目录除外）；`$DSH_HOME/.credentials.yaml` 与 `.env` |
| 读、写都禁止 | 反代目录 `$WORK/proxy`（端口文件、请求日志）：它落在 `/private/var/folders` 下、本来在写入白名单里，这两条 deny 排在所有放行之后，沙箱内进程读不到、改不了、删不掉它 |

隔离强度记在 `run_meta.network_policy` 与逐题记录的 `network_policy`，取值与比较矩阵见 [README.md](README.md) 5.2。非 macOS 或没有 `sandbox-exec` 时启动器写 `bridge_failed` 并退 125，不降级成不隔离。

「是否泄漏」在 `kernel-isolated` 下以反代请求日志为真值：反代是 Seatbelt 唯一放行的出站口，沙箱里任何到外网的 TCP 都得经过它。桥在题末读日志汇总成 `proxy_requests`，`other` 非空（反代拒转过）、日志缺失或无法解析、dsh 正常产出结果而 `total == 0` 都记违规（细则见第 4 节）。桥另扫一遍会话日志（`session.v4.jsonl`，`.zstd` 结尾先用 `zstd -dc` 解压）里的联网动作：`web_fetch` / `web_search` 工具调用，与 bash 命令里的 `curl`、`wget`、`git fetch` 一类联网客户端。文本规则判不了「有没有真的联网」，在 `kernel-isolated` 下只记遥测 `network_attempts`；唯一例外是 `web_fetch` / `web_search` 的非报错返回（web 插件不经反代，拿到内容就是泄漏），仍记违规。`audit-enforced` 没有内核隔离，命中规则的一切尝试都记违规。

### `EVAL_TRACE`（可选）

运行器为每道题给出一个文件路径，被测对象可以把诊断或检索过程写进去，不写也不影响评分。格式沿用 `skills/diagnose/references/diagnosis-trace.md` 的事件结构（顶层 `session_id`、`trace` 列表，每个事件带 `role` 与内容）。写进去的好处是评审可以用 `python3 scripts/verify_evidence.py <trace> --root <快照目录>` 核对引文与原件是否一致，inference-v1 以后可以据此加一项不依赖评委的确定性检查。

## 3 `cmd` 后端的输出

| 包 | stdout 契约 | 解析方式 |
|---|---|---|
| inference-v1 | 自由文本（诊断与补丁），由评委模型打分 | 原样保存 |
| expert-qa-v1 | 自由文本，由评委按评分细则打分 | 原样保存 |
| pr-lookup-v1 | 末尾一个 ```json 块，字段见 `pr-lookup-v1/SCHEMA.md` 第 4 节 | 依次尝试：整段是 JSON → 最后一个能解析的代码块 → 最后一个括号配对的对象；都没有记为空答卷（`parse_ok=false`） |
| field-scene-v1 | 整段结果 JSON（`turns` 与 `final`） | 整段解析为 JSON 对象；空输出记 `blank`，解析失败记 `parse_failed`，均为 `measurement=valid` |

退出码：被测对象退非 0 且 stdout 为空，inference-v1 记为 `refusal`；超时记 124；其他情况照常解析 stdout。退出码 124 分两支：桥回传的 `run_meta_partial.json` 带 `budget_exhausted: true` 且已有过程记录或会话号，是被测对象时间预算耗尽，记 `measurement=valid` + `flags=["budget_exhausted"]`，计入分母并保留会话用量；没有这份回传（运行器自己把子进程杀掉）是基础设施超时，记 `measurement_failed`。pr-lookup-v1 的沙箱准备失败（例如镜像里已经包含修复 commit 或逐题知识库沙箱准备失败）记为 `sandbox setup failed`，不交给被测对象。被测对象退出码 125 是接入桥自身失败的保留码（避开 124 超时）：inference-v1 与 pr-lookup-v1 在 `refusal` / `parse_failed` 判定之前先记该题 `measurement_failed`、`flags=[]`。

## 4 运行记录

每次运行一个目录，默认在 `eval-reports/bench/<日期>/<包>-<run-name>/`（`--out-dir` 可改）。目录里固定有：

- `results.jsonl`（expert-qa-v1、inference-v1）或 `predictions.jsonl` + `raw_runs.jsonl`（pr-lookup-v1）：逐题一行，含答卷、退出码、耗时、token 用量、评委原始输出。
- `run_meta.json`：运行级配置，同一份内容也放进 `summary.json` / `score_summary.json`。运行与身份字段：`runner_version`（取 `scripts/eval_bench/__version__.py` 里的版本号）、`score_version`、`contestant_backend`（`openai-api` / `cmd` / `mock`）、`model_id`（比较键）、`contestant_backend_model`（后端原始模型名，不存命令串）、`temperature`、`seed`、`judge_models`、`system_prompt_sha256`、`pack_sha256`（题库哈希）、`sandbox`（`none` / `asof-repos` / `asof-sleuth:current-stripped` / `asof-sleuth:asof-git`）、`created_at`。提交号三样只作溯源：`kb_source_commit`（知识库所在检出的 HEAD，`--sleuth-root` 指定，不给就是运行器所在仓库）、`runner_commit`（运行器代码所在仓库的 HEAD）、`sleuth_commit`（`kb_source_commit` 的同值别名，给旧读端用）。对照键字段：`dataset`、`case_ids_sha256`、`arm`、`env_arm`、`scorers`、`task_fingerprint`、`kb_digest`、`strip_set_sha256`、`cmd_sha256`。另有三样由运行器记、`compare` 按矩阵校验：`network_policy`（`not_applicable` / `kernel-isolated` / `audit-enforced` / `open`，按后端与命令串推导，取值见 README 5.2）、`reasoning_effort` 与 `max_tokens`（`--reasoning-effort` / `--max-tokens` 的值，不给记 `null`，pr-lookup-v1 恒 `null`）。逐题记录里的 `run_meta_sha256` 是这份内容的哈希：两条记录的哈希相同，才是在同一配置下产生的。
- 逐题记录的 `harness_session` 与 `model_id`（桥回传的模型标识）来自桥写回的 `$(dirname "$EVAL_TRACE")/run_meta_partial.json`（逐题 JSON 文件，不合并进 `run_meta.json`，因此 `run_meta_sha256` 不变）。正常为 `{"harness_session": "<会话号>", "model_id": "<--model-id>", "network_policy": "<观测到的隔离强度>", "answer_source": "<stdout | diagnose_report | none>", "network_attempts": <会话日志按文本规则数出的联网尝试数>, "network_audit": {"scanned", "violations", "network_attempts", "examples"}}`；`kernel-isolated` 下另带 `isolation_canary: "eperm_verified"`（运行前金丝雀拿到 EPERM）与 `proxy_requests`（反代请求日志的汇总 `{"total", "by_path", "other"}`；日志缺失时 `{"error": "missing"}`，有坏行时 `{"error": "unparseable", "line": ...}`）。桥退出码 0 而文件缺失时前两字段写 `null`（未记录），逐题记录的 `network_policy` 按 `open` 记；文件带 `{"bridge_failed": true, "reason": "..."}` 或子进程退出码 125 时该题记 `measurement=measurement_failed`、`flags=[]`，不先判成 `valid` 加 `blank`。桥以 124 退出且文件带 `budget_exhausted: true` 时该题记 `measurement=valid`、`flags=["budget_exhausted"]`；文件带 `network_violation: true` 时记 `measurement_failed` + `flags=["network_violation"]`。`answer_source` 的三个取值分别指被测对象的 stdout、桥回收的诊断报告、两者都没有（回收规则见第 6 节）；桥没回传这个键时（桥自身失败、partial 缺失，以及不走桥的 `openai-api` 与 `mock` 后端）逐题记录的 `answer_source` 记 `null`。

  违规怎么判，按 `network_policy` 分两套口径。`kernel-isolated` 下以反代请求日志为真值，失败关闭（`runner.network_violation_from_proxy`，桥与运行器 `classify_measurement` 用同一个函数；桥没写 `network_violation` 键时运行器按它从 `proxy_requests` 再判一遍）。四种情形记违规：`proxy_requests` 缺失、不是对象或带 `error`；`other` 非空，即反代对 CONNECT、绝对 URI、清单外「方法 + 路径」回 403 不转发，这类请求本身就是绕开模型接口的尝试，被挡住也不改变性质；`total` 不是非负整数；dsh 正常产出结果（有会话号且不是预算耗尽）而 `total == 0`，说明模型请求没经过反代、出站口不止反代一个。预算耗尽一支不要求 `total > 0`（被测对象可能在第一次模型请求前就被超时杀掉），但 `other` 非空与日志缺失仍记违规。

  其余情况测量有效。会话日志里的文本规则（`web_fetch` / `web_search` 工具名；bash 命令串含 `curl`、`wget`、`nc`、`ssh` 等联网客户端，`git clone` / `fetch` / `pull` / `ls-remote` / `push`，或 `pip install` 一类包安装命令）只记遥测 `network_attempts`：每条命中按 `tool/call` 的 `callId` 配对 `tool/result`，把结果文本附进 `examples`；有尝试的题加信息标记 `network_attempted`。文本规则不再参与违规判定，因为它判不了「有没有真的联网」。一次诊断组实跑里 6 条命中全是被内核拦住的尝试，而反代日志为零泄漏：三条「无法连接」拼成 601 字、超上限 1 字；往 trace 追加笔记的 Python 脚本文本含 `curl` / `git ls-remote`；`curl -o` 后文件不存在的报错前多一行 `000`；连通性探测输出 `NET_FAIL` 后接一句 `ls`。唯一例外是 `web_fetch` / `web_search` 的非报错返回：web 插件不经反代、是独立通道，拿到内容就是泄漏，`kernel-isolated` 下仍记违规（`isError` 的返回只记遥测）。`audit-enforced` 下没有内核隔离，命中规则的一切尝试都记违规。

  `compare` 先核对照键（数据集、题目 id 集合、环境声明结构、评分器名与版本、`model_id`、评委模型、知识库内容摘要 `kb_digest`、剥离清单摘要 `strip_set_sha256`，以及任务定义指纹）；缺失的键按 `unknown` 处理，任一键不同或为 `unknown` 都拒绝比较（退出码 2），组别相同也拒绝。提交号不进对照键，另作一道门禁，见下面的「对照键之外」。

  - `env_arm` 只比结构（同为 dict、键集合相同且都在 `{kb_mode, repos, trace, budget}`、取值在允许枚举/取值域，`budget: null` 合法），不要求不同组别的值相同；有任务声明时还要求 `env_arm` 与该组声明全等，逐题记录若带 `arm`/`env` 也要与任务声明逐值核对，启用后不一致或缺失以退出码 2 退出。
  - 结构性不适用不是 `unknown`：`judge_models: []`、`seed: null`、`kb_mode: none` 时的 `kb_digest`（仍记源检出内容摘要）、`bare` 组的 `strip_set_sha256`（空清单摘要）。最后一项因此只在两侧都 stage 了剥离后的知识库（`kb-only` 对 `full`）时要求相等，`bare` 对 `kb-only` / `full` 只把两侧摘要并排写进 `strip_set_pair`。
  - 采样参数（`temperature`、`seed`）只在两侧 `contestant_backend` 相同且非 `mock` 时要求相等；跨后端不拒绝，根因结果带 `same_backend` / `cross_backend` 与并排的 `sampling_pair`。
  - `mock` 不是被测对象，与任何一侧混合或自身的比较都拒绝。
  - `model_id` 两侧必须字符串完全相同（openai-api 取 `--model` 或 `--model-id`，cmd 取 `--model-id`；不给记 `unknown` 并拒绝，不猜别名）；命令串只记在 `cmd_sha256` 作溯源。
  - 沙箱随组别不同不拒绝，原样写进 `sandbox_pair`。
  - 旧运行的 `run_meta` 缺对照键（例如 `strip_set_sha256`）时一律 `unknown`，不可比较。只有 `sleuth_commit` 而没有 `kb_source_commit` / `runner_commit` 的旧运行不受影响：`compare` 用 `sleuth_commit` 回退当这两个提交号。

  对照键之外还有三道校验：

  - `runner_commit`（旧运行回退取 `sleuth_commit`）两侧不同以退出码 2 退出，stderr 打印两侧提交；`--allow-different-runner` 放行，放行不免除任何其他键的校验，结果里标 `cross_runner: true`，并排给出 `runner_commit_pair` 与 `kb_source_commit_pair`，stdout 在 JSON 前多一行提示。任一侧三个提交号都取不到时始终拒绝。该开关只用于确认未改题面、评委提示词与剥离规则的场景：`kb_digest` 只覆盖 `knowledge/` 与 `references/`，不覆盖 `skills/`、题面与评委提示词、剥离规则、桥接脚本，改了这些仍须升评分器版本或重跑基线。
  - `network_policy` 任一侧缺失以退出码 2 退出，`openai-api` 一侧记 `not_applicable` 可与任何 `cmd` 一侧比较，任一 `cmd` 一侧为 `open` 以退出码 2 退出，两侧都是 `cmd` 而隔离强度不同以退出码 2 退出，结果里并排给出 `network_policy_pair`。
  - `reasoning_effort` / `max_tokens` 两侧都声明而不同以退出码 2 退出，一侧缺省可比，结果里并排给出 `budget_pair`。

  任一侧没有正确性数据（例如无评委运行、分母为 0）时，`compare` 输出 JSON 的 `summary` 带 `no_correctness_data: true`，stdout 在 JSON 前打印「无评委，无正确性数据（不是 0%）」；有数据时不出现该字段。

field-scene-v1 的逐题记录在 `results.jsonl` 与 `cases/<题号>/{result.json,score.json}`（`score.json` 写 `passed`、`measurement`、`flags`、`usage`、`harness_session`），运行器只产包内原生结果；维度评分由 `run_task` 读回后调用 `scorers/` 并写 `dimension_scores.jsonl` 与 `summary.dimensions`。`measurement_failed` 的题不进 `compare` 的分母。

inference-v1 另有 `outcomes.json`（评分器输入，带 `score_version`）。目录里已有结果文件时运行器拒绝再跑（退出码 2），续跑同一目录加 `--append`。

## 5 退出码

| 码 | 含义 |
|---|---|
| 0 | 正常结束 |
| 1 | 数据集体检失败，或预检失败（expert-qa-v1） |
| 2 | 参数错误、筛选为空、输出目录已有记录、评分输入不是 outcomes 格式、`compare` 两侧评分版本不同、`network_policy` 或预算参数不合矩阵、`compare` 两侧 `runner_commit` 不同而未加 `--allow-different-runner` |
| 124 | 被测对象时间预算耗尽：桥回传了已有 trace 与会话号并记 `budget_exhausted`，该题 `measurement=valid` + `budget_exhausted`（计入分母）；没有回传时是运行器硬超时，记 `measurement_failed`。这是桥与被测对象的退出码，不是 `run_*.py` 的 |
| 125 | 接入桥自身失败（缺环境变量、非 macOS 没有 `sandbox-exec`、运行前断网金丝雀拿不到 `EPERM`、拿不到会话号），该题记 `measurement_failed` |
| 3 | 只在 `run_task.py suite` 出现：某次运行的逐题测量失败率超过套件 `budget.abort_on_measurement_failed_rate`，后续运行与对照不再执行；已完成的运行仍进 `suite_report.json` |

## 6 与 `scripts/agent_adapter.py` 的关系

`scripts/agent_adapter.py` 是 stage runner 用的适配器：读 `SLEUTH_OUTPUT`、`SLEUTH_TRACE`、`SLEUTH_OUT`、`SLEUTH_ROOT`、`SLEUTH_SAMPLE_ID`，从 `tasks.json` 取样本，把报告写到 `SLEUTH_OUT`。bench 用的是本文的 `EVAL_*` 协议。两套不合并，但可以对接：

- `eval/bench/examples/adapter_bridge.sh` 在 bench 的 `cmd` 后端里被调用，把 `EVAL_*` 换算成 `SLEUTH_*`，再把题面与建单命令写进 `$WORK/prompt.md`，经临时 `tasks.json` 的 `input` 进入 `agent_adapter.py` 拼出的提示词（不改 `agent_adapter.py`）。适合想用 stage runner 的 agent 跑完整 `/diagnose` 的场合。
- 桥用到的环境变量：
  - `EVAL_SLEUTH_DIR`（必需）：逐题剥离沙箱根；未设或空串即退 125，不回退到桥所在检出。沙箱只含读侧目录、没有 `scripts/`。
  - `EVAL_MODEL_ID`（必需）：`cmd` 后端的 `--model-id` 值，写进建单命令的 `--model`，与 `run_meta.contestant_backend_model` 同值；空串退 125。
  - `EVAL_TRACE`：过程记录路径，也透出为 `SLEUTH_TRACE`；所在目录就是本题目录，覆盖文件、partial 都写在这里。
  - `EVAL_TIMEOUT_S`：透出为 `agent_adapter.py --timeout`（被测对象的时间预算）；运行器设为 `--timeout-s` 减去回写余量，未设时桥用 600。
  - `EVAL_SLEUTH_SOURCE_ROOT`：剥离前的源检出根；桥做读隔离时与 `$MAIN_CHECKOUT` 一起禁掉答案目录。
  - `EVAL_REASONING_EFFORT` / `EVAL_MAX_TOKENS`：预算参数，桥原样透给隔离启动器，自己不用。
  - `EVAL_LLM_UPSTREAM`（默认 `open.bigmodel.cn`）、`EVAL_LLM_UPSTREAM_PORT`（默认 443）、`EVAL_LLM_PROXY_PATH`（默认 `/api/coding/paas/v4`）：拼成反代的上游 base URL（443 走 HTTPS，其他端口走明文 HTTP），反代据此派生允许清单。
- 隔离插件只在 `SLEUTH_AGENT_CMD` 指向 `dsh_isolated.sh` 时接上。桥起反代（`llm_proxy.py`，随机端口，退出时关掉；端口文件与请求日志放在 `$WORK/proxy`，该目录在 profile 里整体禁读禁写）并生成 Seatbelt profile，用这份 profile 在沙箱内跑一次断网金丝雀（`adapter_bridge.sh canary <profile.sb>` 是同一入口；对 `192.0.2.1:443` 做 TCP connect，必须拿到 `EPERM`，否则写 `bridge_failed` 退 125），再导出 `EVAL_SANDBOX_PROFILE`、`EVAL_LLM_PROXY_BASE`、`EVAL_DSH_OVERLAY`（本题目录内的覆盖文件路径）、`EVAL_LLM_PROVIDER`（默认 `zai-coding-cn`）与 `EVAL_LLM_API_KEY_ENV`（默认 `ZAI_CODING_CN_API_KEY`）给启动器消费。桥同时清掉大小写代理变量，设 `GIT_CONFIG_GLOBAL=/dev/null` 与 `GIT_CONFIG_NOSYSTEM=1`，让联网命令快速失败。此时 partial 的 `network_policy` 记 `kernel-isolated`，题末以反代日志判「是否泄漏」（第 4 节）；agent 不是隔离启动器时桥只扫会话日志，记 `audit-enforced`。
- 建单命令：桥取 `$MAIN_CHECKOUT`（`git -C <桥脚本目录> rev-parse --show-toplevel`，不看 cwd；取不到就报错退出 125），把展开后的绝对路径命令写进 `$WORK/prompt.md`：

  ```bash
  python3 "$MAIN_CHECKOUT/scripts/trace_begin.py" --slug <日期-eval-题号> \\
    --repo "$EVAL_SLEUTH_DIR" --no-sync --traces-dir "$(dirname "$EVAL_TRACE")" --model "$EVAL_MODEL_ID"
  ```

  提示词同时写明「本环境没有 scripts/，只用下面这一条命令建单，不要手写 trace header」。`--traces-dir` 必须传：不传时 `resolve_traces` 经 `git-common-dir` 向上写进主检出 `traces/`，污染面板与周批指标。`--no-sync` 保证不联网；沙箱没有 `scripts/kb_rev.py` 时 `kb_rev` 按脚本回退写 `unknown`。命令不带 `--harness-session`（会话号在起 agent 前还不知道），trace header 里的 `harness_session` 留空，会话号只走下面的回传路径。
- 会话号与回传：桥在起 agent 前后记录 `$DSH_HOME/sessions`（缺省 `$HOME/.dsh/sessions`）下的目录集合，取差集里唯一的 `session-<uuid>` 目录名作为本次会话号；拿不到就退 125。桥把 `{"harness_session": ..., "model_id": ...}` 写到 `$(dirname "$EVAL_TRACE")/run_meta_partial.json`（退出后仍在；失败写 `{"bridge_failed": true, "reason": "..."}` 且 stdout 为空、退 125）。运行器在写逐题记录前读它：inference-v1 写入 `results.jsonl`，pr-lookup-v1 写入 `raw_runs.jsonl`（`predictions.jsonl` 是纯预测不写）；`run_meta.json` 与 `run_meta_sha256` 不变。
- 答卷回收：被测对象的 stdout 为空或只有空白时，桥按 trace 头登记的 `report_file` 找诊断报告（找不到再找 `<session_id>.report.md` 与 `<slug>.report.md`；本题轨迹目录与剥离沙箱根的 `traces/` 两处都查），找到就以它作答卷并拷回本题目录 `diagnose_report.md`，stdout 非空时照旧用 stdout；partial 的 `answer_source` 记 `stdout` / `diagnose_report` / `none`，逐题记录同值，只作记录，不进比较键、不改测量判定。
- trace 文件格式两边相同，所以 `verify_evidence.py` 对两边都能用。

## 7 迁移与抽取时的约束

- 四套包各自的评分公式不进 `scripts/eval_bench/`。「什么算答对」是每套题自己的口径；公共的评分器注册表只提供接口与预检，一个维度一个模块。
- 包内脚本互相引用用 `eval_bench.pack.load_sibling`（按文件路径加载），不用 `import score_objective`：两套包都有同名文件，放在同一个进程里会串包。
- 新增一个评测包时，先复用 `runner.open_run_dir`、`runner.openai_contestant`、`runner.cmd_contestant`、`runner.write_run_meta`，再写题目与评分。

## 8 评分器执行模型

- 包内 `run_*.py` 只产原生逐题结果，不 import 评分器注册表；`scripts/eval_bench/run_task.py run` 在包内运行器结束后读回落盘结果，逐题构造 `ScoreInput`（规范字段加包内 `native` 与 `backend_kind`），按任务声明 `scorers` 逐个调用 `eval_bench.scorers.call_scorer`。
- 每个评分器提供一个维度，返回 `ScoreRecord`：`dimension`、`scorer`、`scorer_version`、`value`、`applicable`、`recorded`、`measurement`（`valid` / `measurement_failed`）、`flags`、`detail`。评分器不能把 `measurement_failed` 改回 `valid`。
- 逐题结果写入 `<run_dir>/dimension_scores.jsonl`（含 `case_id`、`arm`、`env`、`backend_kind`、`scores`），并追加到包内逐题记录的 `scores` 与 `flags`；汇总写入各包 summary 的 `dimensions`：每个维度分列 `applicable` / `not_applicable` / `recorded` / `not_recorded` / `measurement_failed` / `denominator` / `successes` / `rate` / `mean` / `wilson_ci95` / `small_sample` / `flags`；`measurement_failed` 不进分母，`applicable=false` 与 `recorded=false` 分别计数，不记 0 也不混入未记录。各维度分列，不合成总分。
- 证据纪律（`evidence-v1`）区分「引错」与「没法核」：被引文件不在沙箱里（`NOFILE`）记无法核验，标 `unverifiable_citation`，不记无效，也不进通过率分母；全部引用都无法核验时该维度记未记录。
- 加一个维度只改三处：新建 `scripts/eval_bench/scorers/<维度名>.py`、新建 `tests/bench/test_scorer_<维度名>.py`（至少一个合成坏样本必须报错的测试）、在任务声明 `scorers` 列表加一行；不碰任何 `run_*.py`。
- `run_task.py run` 原样传递评委参数（`--judge`、`--judge-model`（可重复）、`--judge-base`、`--judge-key`）给支持的包（inference-v1、expert-qa-v1）。inference-v1 无评委运行不生成 `outcomes.json`，`compare` 回退读 `results.jsonl` 与 `dimension_scores.jsonl`；`judge_models: []` 是结构性不适用，可被 compare 接受。
- `run_task.py rescore <源目录> --out-dir <新目录>` 走同一套执行模型，但只重新调用 `evidence`、`compliance`、`usage` 三个不调模型的评分器；正确性记录从源目录的 `dimension_scores.jsonl` 逐字节承接，源目录不动，新目录的 `run_meta.json` 带 `rescored_from` 等溯源字段（完整契约见 `scripts/eval_bench/rescore.py` 模块 docstring，与 `compare` 的衔接见 README 5.4）。
- `run_task.py suite <套件.yaml>` 按套件 YAML 顺序调 `run`、再调 `compare`，最后读各运行目录的 `dimension_scores.jsonl`，用 `run_task._aggregate_dimensions` 按切片字段分桶聚合，写 `suite_report.json`：各维度分列、每个比例带分子与分母、分母小于 10 标小样本，不合成总分。切片字段只投影四套包逐题清单里原生已有的键（`scripts/eval_bench/slicing.py`），不补造。`--dry-run` 只做校验与打印命令行，不起任何子进程。

## 9 语义泄漏抽查

`kb-only` 与 `full` 组的知识库按词法引用剥离，规则见第 2 节「剥离的词法规则」：`knowledge/`、`postmortems/` 按全部评测题的 issue 与修复 PR 号删，`references/` 只按本题的 issue 与修复 PR 号删。词法剥离不做语义判断，所以「剥离了本题的知识库」不能读成「本题答案已全部移除」（`docs/adr/0016-eval-dimensions-and-arms.md`）。`python3 scripts/eval_bench/leak_audit.py` 把漏掉的同缺陷条目找出来排队，供人工三分类。脚本只审计：不改知识库、不改剥离规则、不下结论。

### 9.1 扫描对象

- 沙箱：复用 `asof.stage_sleuth_asof`（默认 `current-stripped`），参数与三包运行器给 `kb-only` / `full` 组的一致：本题 issue 号 `exclude_issue`、本题修复 PR 号 `exclude_prs`、其他评测题的 `strip_issues` / `strip_prs` / `strip_paths`；pr-lookup-v1 直接调 `run_pr_lookup_eval.py` 的 `adapt_manifest_cases` 与 `stage_sleuth_sandbox`。不另写剥离逻辑。剥离规则一变（例如开始按本题修复 PR 号删 `references/`），`summary.json` 记录的 `sleuth_commit` 就不同，两次扫描不能混比，要重扫并更新 README 回填表。
- 条目：沙箱内全部 `knowledge/` 与 `references/` 条目。`_` 开头的索引与类型文件是条目正文的派生物，不扫。
- 题集：inference-v1 90 题（含 40 题 `hard_cross_repo`）+ pr-lookup-v1 60 题（含 6 题 `T4b_cross_repo_fixed`）= 150 题，不设「同仓库」过滤。离线审计可以用题面与真值：inference-v1 取 issue 标题、正文、`expected.resolution` 与 `proposed.changed_files`；pr-lookup-v1 取 `prompt.md`、oracle 的 `summary` 与 `expected_fixes[].subject`。
- field-scene-v1 的 14 题全部以 inference-v1 题为故障内核（`source_kernel.pack`），剥离取两包清单的并集。`summary.json` 的 `field_scene_mapping` 单列这 14 题的映射命中（内核题在 150 题扫描里的 Top-1、按并集剥离后沙箱里的 Top-1），不重复计入 150 题。

### 9.2 三分类口径（人工初判）

| 分类 | 定义 |
|---|---|
| 确认泄漏 | 沙箱残留条目实质描述同一具体上游缺陷实例或等价修复机制——相同核心代码位置 / 函数符号 / 配置项 + 相同根因机制、相同特异性报错堆栈指纹、或可直接推出本题修复 PR；仅因换编号、转述、关联 / 重复 / 跨仓 issue 绕过词法剥离。 |
| 同域不同根因 | 同领域 / 同症状类型但缺陷机制不同，是知识库应有的领域知识，不算泄漏。 |
| 无关 | 其余。 |

脚本只产「疑似分」用于排队，不下结论；三分类由人工初判给出。

### 9.3 特征与权重

疑似分 = ① + ② + ③ + ④，四项各自封顶，满分 24。阈值 **6.0**：每题 Top-1 ≥ 6.0 进高分段。权重是脚本常量（`scripts/eval_bench/leak_audit.py`，`AUDIT_VERSION = leak-audit-v1.2`），本节登记后看到结果不回改；要改先改本节并升 `AUDIT_VERSION`。

① 与 ② 只对「特异性」符号和词元计分，脚本用通用词表排除三类词：框架、模型家族、解释器、数据类型、系统环境变量与配置枚举这类通用名（如 `torch_npu`、`python3`、`LD_LIBRARY_PATH`、`FULL_DECODE_ONLY`）；软件领域通用的英文名词（如 `config`、`cache`、`memory`）；题面模板句里的中文短语（如「是否已有已合入」）。补全通用词表不算改权重，但每次补全要在 PR 里列出新增词并重跑全量，报告同时给出补全前后的疑似率。`leak-audit-v1` 首扫把 `torch_npu` 一类通用名当成了特异性符号（2,869 对命中）；`v1.1` 与 `v1.2` 只补词表（第二轮补 `WorkerProc`、`AllGather`、`cxx_abi_1`、`stream` 与环境变量转储里的库路径等），权重、阈值、种子未动。

| 项 | 特征 | 题目一侧取自 | 条目一侧取自 | 权重 / 上限 |
|---|---|---|---|---|
| ① | 代码路径重合 | `proposed.changed_files`，题面与 oracle 里带扩展名的路径（基名 ≥ 12 字符，去掉 `__init__.py` 一类通用名） | 全文 | 3.0 / 个，上限 6.0 |
| ① | 错误码重合 | 题面与 oracle：`EE` / `WE` 码、`EZ` / `EH` 等日志码、`ALM-0x…`、4–8 位十六进制、6 位十进制结果码；issue / PR 号、日期、版本号、长哈希先清掉 | 全文（含 `sample_log`、`signature`） | `EE` / `WE` 3.0，`ALM` 3.0，十六进制 2.5，6 位十进制 2.5，`EZ` / `EH` 1.5，其他 2.0；上限 6.0 |
| ① | 函数符号重合 | 题面与 oracle：点号限定名、≥ 8 字符 snake_case、驼峰类名；键去掉下划线，`gather_v3` 与 `GatherV3` 视为同一符号 | 全文 | 2.0 / 个，上限 6.0 |
| ① | 环境变量重合 | 题面与 oracle：全大写下划线名 | 全文 | 2.0 / 个，上限 4.0 |
| ① | 字母数字混合符号重合 | 题面与 oracle：≥ 6 字符、字母后带数字 | 全文 | 1.0 / 个，上限 2.0 |
| ② | 关键短语重合 | 题面与 oracle 去掉 ① 符号后的英文词（≥ 5 字符，去停用词）与中文三字短语 | `signature` / `sample_log` / `symptoms` / `title` / 正文（knowledge 为 `cause`、`root_cause`、`fix`、`diagnosis`、`actions`、`tags`；reference 为 `summary` + `content`） | 英文词 0.6、中文三字 0.4，乘字段系数：signature / sample_log 1.5，symptoms / title 1.0，正文 0.6；上限 8.0 |
| ③ | 跨仓关键词 | `required_repos`、`expected_fixes[].repo`、`expected_pr_refs` 的仓名，去掉题目主仓 | `upstream[].repo`、全文 | `upstream` 字段命中 3.0 / 个，全文含 `owner/repo` 1.5，含仓名关键词 1.0（短名 `vllm`、`pytorch` 一类只认 `owner/repo` 与别名）；上限 5.0 |
| ④ | 同域 | inference-v1 用 `category`；pr-lookup-v1 用 `symptom_type` 经下表映射（manifest 没有 `category`，不直接取） | `category`，所在 `knowledge/<命名空间>/` | 同 `category` 1.0，仅同命名空间（`inference`）0.5 |

① 合计上限 10.0。pr-lookup-v1 的 `symptom_type` 到 `category` 的映射：

| `symptom_type` | `category` |
|---|---|
| `runtime_crash`、`startup_crash`、`hang_or_stall` | `interrupt` |
| `silent_accuracy` | `precision` |
| `silent_perf`、`long_run_leak` | `performance` |
| 其余（`hardware_error`、`ops_action_fail`、`module_review`、`release_audit`、`clean_control`、`silent_protocol`） | 不计分 |

### 9.4 分层抽样协议

- 脚本全量扫 150 题。`audit.csv` 只写疑似分 > 0 的对，列：题号、包、分层（`tier` / `track`）、`category`、`domain`、`symptom_type`、是否跨仓题、条目路径、疑似分与四项分、命中特征。`summary.json` 写脱敏统计（不含题面原文）。
- 人工初判分两层。① 高分段全审：每题 Top-1 且疑似分 ≥ 6.0，外加全局 Top-30，并集去重后入队。② 漏检校验随机抽样：固定种子 **20261231**，从跨仓题（`hard_cross_repo` + `T4b_cross_repo_fixed`）里 0 < 疑似分 < 6.0 的候选对随机抽 **20** 对。再从中低分段同 `category`（④ 命中 `same_category`）的候选对随机抽 **20** 对；池子不足 20 对时全取。
- 结果写 `eval-reports/bench/leak-audit/<日期>/review.md`（gitignore，不入仓；脚本生成骨架，三分类列由人填）。`eval/bench/README.md` 只回填脱敏统计：确认泄漏数、疑似率、抽样漏检数。
