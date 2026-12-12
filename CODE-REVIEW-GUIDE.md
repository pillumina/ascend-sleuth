# RSI 实验记录迁移：代码审阅导读

这份导读面向人工 code review。它按一条真实执行路径走完「配置 → 取动作 → 回写 → 记录 → 导出 → 页面」。
分支 `rsi/migrate-proposal-traceability`，基线 `origin/main` 的 `e7bbbe18`，7 个提交加这份导读，未合入。
文中行号按本分支当前文件；函数名比行号可靠，行号变了按函数名找。

先记住范围：本次只改记录与读侧。搜索算法、Fitness 判定、Reflection、Progressive Evaluation 都没有动。
权威数据源仍是一个 RSI Store（`rsi-events.jsonl`），没有新增 Store、Spec、状态机、算法注册表或配置系统。

## 1 用哪次实验做例子

固定实例来自 `tests/self_evolution/test_experiment_arms.py` 的 `spec()`（第 31 行），不依赖真实模型：

| 字段 | 值 |
|---|---|
| `id` | `x1` |
| `target` / `component` | `skill` / `diagnose.routing_hints` |
| `arms` | `control`（`baseline`）、`gepa`（`gepa`，`population=2`） |
| `samples` | `eval: [s1, s2]`、`dev: [d1]` |
| `seed_text` | `seed text` |
| `primary_arm` | `gepa` |

动作执行由测试的 `scorer()`（第 45 行）代替：`s*` 样本返回 `0.2`，`dev` 返回 `0.6`，`reflect` 返回 `"better text"`。
它证明的是状态机、记录与导出链路，不证明模型收益。本次没有启动真实 rollout。

## 2 第 1 步：配置

入口：`experiment arms init`，函数 `cmd_arms_init`（`scripts/evolve/cli/arms.py:98`）。

复用的部分：

1. `init_session`（`scripts/evolve/experiment_session.py:259`）读 spec YAML。
2. `ExperimentSpec.from_dict` 与 `validate`（`scripts/evolve/experiment_spec.py:78`）校验角色不重叠、`test` 不参与搜索、预算为合法整数。
3. `policy_for`（`scripts/evolve/cli/common.py:108`）解析有效策略。

新增的部分：

1. `_dataset`（`scripts/evolve/cli/arms.py:57`）按 Spec 的角色逐个调 `SampleStore.require`（`scripts/evolve/samples.py:116`）。
   找到的样本用 `_sample_digest`（`scripts/evolve/cli/arms.py:44`）算内容摘要；找不到的进 `missing`，不阻断初始化。
2. `_sample_digest` 只摘要评测会用到的字段：`object_type`、`input`、`expected`、`expected_kind`、`rubric`、`non_diagnostic`。
   不含 `status`、`history`、时间戳，所以样本升格不会改变内容摘要。
3. `_config_snapshot`（`scripts/evolve/cli/arms.py:74`）记 `policy`、`policy_hash`（`scripts/evolve/policy.py:434` 复用）、`profile`、`pipeline`、`policy_file`。
4. `_record_source`（`scripts/evolve/cli/arms.py:85`）记 `actor`、`purpose`、`source_revision`；提交用 `git_revision`（`scripts/evolve/cli/common.py:83`）取短 sha，取不到留空。

输出：状态 JSON 多出 `dataset`、`config_snapshot`、`record_source`、`arm_seed_text`，见 `ExperimentSession.to_dict`（`scripts/evolve/experiment_session.py:203`）。
旧状态文件没有这些键时，`from_dict`（`scripts/evolve/experiment_session.py:226`）用空字典或空串补齐。
修改原因：搜索记录要能回答「用了哪些样本、哪份配置、从哪个提交开始」。样本角色仍以 Spec 为准，没有新增 DatasetStore。

## 3 第 2 步：取动作

调用链：`ExperimentSession.next_action`（`scripts/evolve/experiment_session.py:50`）→ `_start_arm`（第 95 行）→ `get_loop(...).factory`（`scripts/evolve/loops/registry.py:205` 与 `:45`）。
之后由 `GepaSession.next_action`（`scripts/evolve/loops/gepa.py:99`）产出动作。这一段全部复用。

`_start_arm` 的输入：

1. `seed_text`；顺序链的第二臂用上一臂的 `best_skill`。
2. `data_for(arm)`（`scripts/evolve/experiment_spec.py:227`）解析出的角色样本。
3. `target`、`component`、`seed`、`run_id=x1/gepa` 与预算。

第一轮输出示例：`{"kind": "evaluate", "candidate_id": "seed", "sample_id": "s1"}`。
候选都评完后进入 `reflect`，`apply` 回写文本。

## 4 第 3 步：执行动作

生产环境由 `evolve-drive` 或人工按 `action.actor` 分派给 subagent。这里用测试的 `scorer()` 直接返回分数与文本。
这一步没有真实模型调用，也没有消耗实验预算。

## 5 第 4 步：回写状态

调用链：`ExperimentSession.apply`（`scripts/evolve/experiment_session.py:80`）→ `AgentRsiSession.apply`（`scripts/evolve/loops/gepa.py:171`）→ `record_evaluation` / `record_candidate`。
这两步复用；候选父关系写在 `Snapshot.parent`，分数写在 `Snapshot.scores`，没有改循环。

新增只在 `_finish_loop`（`scripts/evolve/experiment_session.py:124`）：

1. 每臂结果增加 `run_id`，值为 `x1/<arm>`。
2. 每臂结果增加 `seed_digest`，值是本臂起始文本的 sha256。顺序链第二臂的起始文本是上一臂 `best_skill`。
3. 本臂起始文本写进状态文件的 `arm_seed_text`；CLI 每次 `next` 都是新进程，只有持久化才能在同一次实验里拿到它。
4. 旧状态没有 `arm_seed_text` 时不写 `seed_digest`，不拿空串冒充。

## 6 第 5 步：结果与搜索记录

读结果：`ExperimentSession.result()`（`scripts/evolve/experiment_session.py:177`）。
原有字段不变，新增 `run_id`（`x1/search`）、`dataset`、`record_source`；`arms` 里每臂带 `run_id`、`seed_digest`、`budget`、`stop_reason`。

写记录：`experiment arms result`，函数 `cmd_arms_result`（`scripts/evolve/cli/arms.py:331`）。
实验完成时调 `_search_record`（第 283 行），再由 `RSIStore.record_search`（`scripts/evolve/store/service.py:143`）追加。

`_search_record` 只把 `result()` 里的值整理进记录，不重算分数：

| 函数 | 输入 | 输出 |
|---|---|---|
| `_arm_round`（`:194`） | 一臂结果 | 算法、run_id、预算、停止原因、选中候选 |
| `_arm_candidates`（`:226`） | 一臂结果 | 候选的 arm/run_id/candidate_id/parent/分数/文本摘要 |
| `_usage`（`:263`） | 全部臂 | `target_runs`、`worker_calls`、`tokens` 与 `missing` |

`_usage` 把循环预算里的 `used.target_runs` 与每臂 dev 补评的 `eval_calls` 相加。`tokens` 没有循环记录，进 `missing`。
模型由外部驱动调用，记录里留空并进 `missing`，不按配置名推断。

幂等写在 `record_search`：

1. 事件 id 由 `(experiment_id, run_id)` 算出，同一个实验再查一次结果返回原事件。
2. 同一身份但内容不同时报错，不改写旧事件。
3. 未完成或加 `--no-record` 时不写。

事件 `data` 的字段：

| 字段 | 含义 |
|---|---|
| `phase` / `run_id` | `search` 与 `x1/search` |
| `actor` / `purpose` / `source_revision` | 有值才写，缺的进 `missing` |
| `target` / `component` / `primary_arm` / `stop_reason` | 实验级读数 |
| `spec_snapshot` | `ExperimentSpec.to_dict()` |
| `config_snapshot` | 有效策略、摘要与来源 |
| `dataset` | `roles`、`sample_digests`、`missing` |
| `random_seed` / `initial_candidate_digest` | 两种随机性分开记 |
| `algorithm` | 主臂的 `{id, version}` |
| `model` | `{id, revision}`，未知时配合 `missing` |
| `budget` / `usage` | 每臂预算；汇总消耗与缺失项 |
| `rounds` | 每臂摘要 |
| `candidates` | 候选父子关系、分数、`text_digest` |
| `missing` | 未记录项 |

## 7 第 6 步：交接与验证记录

人工从 `arms result` 选主臂候选，按 `ProposalEngine.add` 接受的 draft 结构写 `proposal.json`。候选文本放 `candidate.new_text`，由 `validate_candidate`（`scripts/evolve/proposals.py:128` 调 `candidate.py`）校验。

入口：`experiment flow`，函数 `cmd_experiment_flow`（`scripts/evolve/cli/experiment.py:134`）。

1. `engine.add`（`scripts/evolve/proposal_engine.py:172`）生成 Proposal。
2. `_provenance`（`scripts/evolve/cli/experiment.py:94`）处理来源。三项要么都不给、要么都给。
3. `_search_candidate`（第 74 行）在 Store 里读 `phase=search` 且 `experiment_id` 匹配的事件，按 `(run_id, candidate_id)` 找候选。
4. 取候选的 `text_digest`，与 `sha256_text(proposal.candidate["new_text"])` 比较；不一致时报错，不建立关联。
5. `run_proposal`（`scripts/evolve/flow.py:27`）照旧准备 candidate/pilot、跑 runner、读 judge、`pilot.decide`。

验证记录的补字段分两步：

1. `_experiment_record`（`scripts/evolve/flow.py:211`）先调原有 `validate_experiment`（`scripts/evolve/experiments.py:186`）。
2. `_attach_provenance`（`scripts/evolve/flow.py:267`）再补 `source_experiment_id`、`source_run_id`、`source_candidate_id`、`source_revision`、`actor`、`purpose`、`scoring`、`diff_sha256`、`diff_public=false`、`missing`。

顺序不能反：`validate_experiment` 只保留它认识的字段，先加会被丢掉。

`scoring` 的定义在 `scripts/evolve/flow.py:263`：`subagent_judge` / `v1` / `binary_0_1` / `higher_is_better`。
判定文件本身的摘要沿用原有 `judge_sha256`，读侧用它判断两次实验是否同一套判定文件；摘要不同时判为不可比，不计算差值。
`RSIStore.record_experiment`（`scripts/evolve/store/service.py:103`）写 proposal、decision、rollout、experiment 四个事件，`data.phase=validation`，`data.run_id` 独立生成。
同一 `(experiment_id, run_id)` 已经写过就拒绝。

Diff：`run_proposal` 原有的 `diff_workspace` 结果留在 `proposal.artifact.diff`（`scripts/evolve/flow.py:48`）。
验证记录只存 `diff_sha256` 与 `diff_public=false`，不复制文本。

## 8 第 7 步：PR 关联

命令 `experiment delivery`，函数 `cmd_experiment_delivery`（`scripts/evolve/cli/experiment.py:376`）。
它把一次 PR 快照写成 `archive` 事件：`{delivery: {proposal_id, repo, number, head_sha, fetched_at, url, source_*}}`。
没有网络请求；快照由操作者给出。事件 id 由身份算出，同一快照重复执行不追加；`head_sha` 变了就追加新快照。
读侧取最近一条，见 `delivery_for`（`scripts/rsi_observatory.py:978`）。
验证记录按提案 id 关联；archive 事件里的 `experiment_id` 记的是来源搜索实验，不参与按实验 id 的过滤。

## 9 第 8 步：读侧

`list`（`scripts/rsi_observatory.py:514`）：

1. `experiments` 仍只放验证记录，dsh 面板的输入形状不变。
2. 新增 `searches` 列放搜索记录，函数 `search_row`（同文件 `:488`）。
3. `counts` 新增 `searches`；验证行新增 `phase`、`runId`、`scoring`、`missing`、`source`、`delivery`，面板不认识的字段会被忽略。

`detail`（`:621`）：验证记录仍走原来的七段 `build_stages`；搜索记录走 `build_search_stages`（`:338`），分数据集、预算与消耗、候选、停止四段。
新增 `sourceRefs`、`scoring`、`missing`、`delivery`。

缺口词表保持原样。dsh 面板按已知词表翻译缺口，未知词会显示英文代码。
新增的缺失项放在 `missing` 字段，不塞进 `gaps`。

`compare`（`:939`）：条件表、读数、逐样本表、可比性检查。
评分定义不一致、缺失，判定文件摘要不同，或阶段不同时，`scores[].delta` 与逐样本差值为 `null`，只并列展示。它不排名。
模型不同进可比性检查；逐样本表只在评分定义与判定文件一致且双方都有分数时计算差值。

## 10 第 9 步：导出

`export` 调 `export_records`（`scripts/rsi_observatory.py:1166`），每条记录先经 `export_record`（`:1030`）按允许字段重建。
`_reject_local_paths`（`:1123`）检查字符串任意位置、字段名与 Diff 文本；命中本机路径或运行目录就拒绝导出。
匹配前先去掉 URL，`https://...` 不算本机路径。默认 `diff.text=null`，加 `--include-diff` 才带文本。

写入约定：

1. 文件落在 `<out>/<actor>/<实验 id>__<运行 id>-<身份摘要>.json`。
2. `manifest.json` 合并各发布者的条目；同一发布者、同一身份、内容不同时报错，不覆盖。
3. 旧记录没有 `run_id` 时用事件 id 作运行身份，避免同一实验 id 复用导致无法导出。
4. 内容摘要用 `_record_digest`（`:1160`）计算，不含 PR 快照；刷新 PR 快照后重导会更新同一条记录，不算冲突。

## 11 第 10 步：网页

三个文件在 `web/rsi-observatory/`：

1. `index.html`：列表、明细、关闭按钮；`<main>` 用两栏布局。
2. `app.js`：`main()` 读 `manifest.json`（或 `?manifest=`），`renderList` 出列表；点一行调 `openRecord` 取该记录 JSON，再由 `renderDetail` 分块显示。
3. `styles.css`：深色主题、两栏、长 Diff 可滚动。

页面只发 GET，不写库。所有数据用 `textContent` 渲染，不拼 HTML。
`#<eventId>` 可以直接打开一条记录，便于交接时发链接。

## 12 文件与行数

`git diff --stat e7bbbe18` 的实际值（新增 / 删除）：

| 文件 | 新增 | 删除 | 类别 |
|---|---|---|---|
| `scripts/evolve/cli/arms.py` | 236 | 6 | 记录整理与写入口 |
| `scripts/evolve/cli/common.py` | 14 | 0 | 提交读取 |
| `scripts/evolve/cli/experiment.py` | 138 | 4 | 来源校验与 PR 快照 |
| `scripts/evolve/experiment_session.py` | 24 | 0 | 状态文件字段 |
| `scripts/evolve/flow.py` | 38 | 5 | 验证记录字段 |
| `scripts/evolve/store/__init__.py` | 2 | 2 | 导出新符号 |
| `scripts/evolve/store/service.py` | 69 | 2 | 搜索记录与阶段 |
| `scripts/evolve/store/verify.py` | 6 | 2 | 搜索记录不按验证校验 |
| `scripts/rsi_observatory.py` | 851 | 10 | 读侧、比较、导出 |
| `tests/self_evolution/test_experiment_arms.py` | 420 | 0 | 会话、CLI、交接 |
| `tests/self_evolution/test_loop_cli.py` | 4 | 2 | 让 result 写临时目录 |
| `tests/self_evolution/test_rsi_observatory.py` | 455 | 1 | 读侧、比较、导出、PR |
| `tests/self_evolution/test_rsi_store.py` | 60 | 1 | 事件契约 |
| `web/rsi-observatory/app.js` | 340 | 0 | 页面渲染 |
| `web/rsi-observatory/index.html` | 29 | 0 | 页面骨架 |
| `web/rsi-observatory/styles.css` | 99 | 0 | 样式 |

计划估算 1160 行，实际新增 2,785 行（删除 35 行）。其中脚本 1,378 行、测试 939 行、页面 468 行。超出的原因与逐项说明放在交付报告的偏差一节。

## 13 复用与新增

复用的部分：

1. `ExperimentSpec` 与 `ExperimentSession` 的配置、调度、恢复。
2. `loops/registry`、GEPA 的动作协议与预算。
3. `SampleStore` 的样本读取。
4. `RSIStore` 的 append、read、history 与事件校验。
5. `run_proposal`、`pilot`、`pilot.decide`、`ProposalEngine`、`diff_workspace`。
6. observatory 原有的 list/detail 投影与缺口词表。

新增的部分：

1. Store 的 `record_search`、`phase`、`run_id` 与重复身份拒绝。
2. 会话状态里的 `dataset`、`config_snapshot`、`record_source`、每臂 `run_id`/`seed_digest`。
3. `arms result` 的搜索记录整理与写入口。
4. 验证记录的来源三元组、评分定义、Diff 摘要与 `missing`。
5. observatory 的搜索段、`compare`、`export`、`delivery`。
6. 静态只读页。

没有新增：Store 后端、Spec、状态机、算法注册表、配置系统、Package、Workspace 目录。

## 14 本地验收

跑测试（当前工作树）：

```sh
python -m unittest tests.self_evolution.test_rsi_store tests.self_evolution.test_experiment_arms
python -m unittest tests.self_evolution.test_rsi_observatory tests.self_evolution.test_loop_cli
python -m unittest discover -s tests/self_evolution -t . -p "test_*.py"
```

手工看页面。先造一份最小演示数据（不调用模型）：

```python
import sys
sys.path.insert(0, "scripts")
from evolve.store import RSIStore

store = RSIStore("demo/evolve")
store.record_experiment(
    {"id": "P-1", "target": "skill", "component": "diagnose.routing_hints",
     "summary": "演示记录", "artifact": {"files": [], "diff": ""}},
    {"target_kind": "skill", "target_component": "diagnose.routing_hints",
     "algorithm": "agent_draft", "algorithm_version": "v1", "execution": "subagent",
     "decision": "insufficient", "samples": ["S-1"],
     "baseline": {"score": 0.0, "samples": ["S-1"], "per_sample": {"S-1": 0}},
     "candidate": {"score": 1.0, "samples": ["S-1"], "per_sample": {"S-1": 1}},
     "scoring": {"id": "subagent_judge", "version": "v1", "scale": "binary_0_1",
                 "direction": "higher_is_better"}, "missing": ["model"]},
    {"decision": "insufficient"},
    {"samples": [{"short_id": "S-1"}]},
    {"arms": {"baseline": [{}], "candidate": [{}]}},
    "insufficient")
```

再导出并起静态服务器：

```sh
python scripts/rsi_observatory.py export --out demo --actor alice --base demo/evolve
cp web/rsi-observatory/index.html web/rsi-observatory/app.js web/rsi-observatory/styles.css demo/
# Windows 上用 Copy-Item 复制同样三个文件
python -m http.server 8765 --bind 127.0.0.1 --directory demo
# 打开 http://127.0.0.1:8765/index.html
```

检查点：

1. 重复执行 `experiment arms result` 只产生一条搜索事件。
2. 导出目录里没有本机路径；默认没有 Diff 文本。
3. 同一发布者、同一身份、内容不同时导出报错，不覆盖。
4. 页面无写入口，只 GET。

## 15 已知限制

1. 搜索记录只在实验完成时写；中途查询不写进 store。
2. 模型与 token 消耗未知时进 `missing`，不写成 0。
3. skillopt 与 loo 的结果不带候选文本；选中候选从 `best_skill` 取摘要，其余候选的 `text_digest` 为空，不能用于交接校验。
4. 交接靠人工准备 `proposal.json`；内容摘要不一致就拒绝关联，没有自动转换。
5. 旧记录没有 `phase`、`run_id`、`scoring`：读侧显示为未记录，导出用事件 id 兜底文件名。
6. `record_search` 先读再追加，store 的写锁只覆盖单次 append；并发执行两次 `arms result` 仍可能追加两条同 id 事件。搜索结果只应在实验完成后查一次。
7. 导出先写记录文件、再写 manifest，中途冲突会留下未登记的文件；manifest 按发布者整体重建，同一发布者已从 store 消失的条目会从 manifest 移除，旧文件留在磁盘。
8. 导出目录是文件系统约定，没有锁；多人同时导出靠人工审核与命名空间隔离。
9. 页面资源不随 export 自动复制；浏览前把 `web/rsi-observatory/` 三个文件复制到导出目录，页面页脚也写了这一步。
10. 页面不内置比较结论；比较在 `compare` 子命令，页面只展示单条记录。
11. 不处理 Fitness、Reflection、Progressive Evaluation 等独立问题。

## 16 本地实验准备（需求修正后追加）

### 16.1 部署核对

截图里的插件版本 0.9.0 来自面板提交 `89df8e8b`（合入迁移分支后），原迁移提交是 0.8.0；两者不是同一份文件。插件由 host 跑 `scripts/rsi_observatory.py` 读 store；公共页 `web/rsi-observatory/` 只读导出的静态 JSON，两边不共享前端代码。
重装后要用 `plugin_manager` 的 disable/enable 或彻底退出 DSH Desktop；只关窗口再开新窗口时 host 进程可能仍是旧的。实际重载记录：`plugin-operations/operations.jsonl` 显示 disable 时 0.9.0、enable 时 0.10.0。

### 16.2 范围修正

原方案只做记录与只读展示，漏掉「实验准备」；公共页只读的要求被误读成取消本地配置能力。本次补回本地准备，公共页保持只读。准备写成一次性包，不恢复 Package 生命周期；恢复/重跑仍由 `experiment arms` 状态文件与 RSIStore 承担。

### 16.3 新增与改动

| 文件 | 作用 | 行数（新增/删除） |
|---|---|---|
| `scripts/rsi_prep.py` | 准备桥：bootstrap/read/validate/save/seed-files/seed-slice/effective/materials/protocol/generate | 新增 1354 行 |
| `dsh-plugins/dsh-rsi-observatory/host/index.js` | `rsi-prep` RPC；payload 临时文件；绑定检出运行时 | +84 / -7 |
| `dsh-plugins/dsh-rsi-observatory/lib/client.js` | 五步准备页 | +1357 / -37 |
| `dsh-plugins/dsh-rsi-observatory/package.json` | 0.9.0 → 0.11.0 | +1 / -1 |
| `tests/self_evolution/test_rsi_prep.py` | 准备桥、生成与确定性记录链路 | +317 |
| `tests/self_evolution/test_samples.py` | 数字形态样本 id 回归 | +14 |
| `dsh-plugins/.../test/client.test.mjs` / `host.test.mjs` | 准备页静态渲染、五步与 RPC 转发 | +182 / +37 |
| `scripts/evolve/contracts.py` / `samples.py` | 样本 id 统一成字符串，混合 id 不再读崩 | +2 / -1、+20 / -1 |
| `proposals/rsi-prep-minimal.md` | 盘点与最小增量清单 | +67 |
| `dsh-plugins/dsh-rsi-observatory/README.md` | 准备页、边界与失败路径 | +42 / -20 |

复用：`ExperimentSpec`、`loops.registry`、`targets.registry`、`regions.REGIONS`、`recipes`、`policy`、`SampleStore`、`ExperimentSession`。没有新增 Store、Spec、状态机、算法注册表或第二套配置解析器。

### 16.4 写入边界

- 配置只允许 `sleuth.config.yaml` 与已存在的 `config/rsi/recipes/<id>.yaml`；保存前校验，必须带打开时的 sha，旧文备份到 `.s2-replay/evolve/workspace/backups`；读、比较、备份、写四步都在 `.s2-replay/evolve/workspace/locks` 的锁内完成。
- `validate` 的 recipe id 先过 `NAME_RE`，不允许绝对路径、`..` 或任意文件名；校验只在系统临时目录的固定 `recipes/<id>.yaml` 上写。
- 实验配置包只写 `.s2-replay/evolve/workspace/prep/<id>/`：`experiment.yaml`、`seed.txt`、`policy.yaml`、`effective-config.json`、`protocol.md`、`AGENT-TASK.md`、`manifest.json`。同名包已存在时要求显式覆盖。
- `--base` 必须等于该检出的 `.s2-replay/evolve`，且拒绝 `.s2-replay`/`evolve` 是符号链接。
- 样本只读运行时库与 `eval/samples`；test/holdout 用途样本不能进入搜索角色；种子只读选定 target/region 的允许文件。
- 不改 store、知识库、提案、trace 与公共页。
- 面板的查看与准备都绑定 `config.repo` 检出的 `.s2-replay/evolve`；生成命令带 `--root <检出>` 与 `--policy <包内 policy.yaml>`，记录与面板读到同一份。

### 16.5 手工验收

1. 重装并重载：
   ```
   <DSH>/runtime/cli/bin/dsh plugin --profile desktop add "<本目录绝对路径>"
   # 已经装过、只更新链接时：
   <DSH>/runtime/cli/bin/dsh plugin --profile desktop install
   ```
   重启 DSH Desktop（或对插件 disable/enable）后打开「实验台」，左栏出现「准备」。
2. 点「准备」：默认 target=skill、loop=gepa、recipe=gepa-default；选 region `diagnose.routing_hints`，填目标，User Rules 一行一条。
3. 配置：全局/recipe 读取、改一行、校验、保存；覆盖页填 `{"population":2}` 与 `{"target_runs":6}`，点「应用到草稿」；生效值页按实际层数显示来源（本例 3 层：循环默认、recipe、本次覆盖）。
4. 种子：列出文件 → `skills/diagnose/SKILL.md` → 截取行区间 → 显示摘要；样本：`eval` 选至少一条 core 样本，点标题看输入预览。
5. 检查与生成：材料应为「没有缺失项」或只剩驱动确认；生成后出现 `experiment.yaml`、`policy.yaml` 与命令。再次同名生成应先报「已存在」，勾选「覆盖同名实验配置包」后才覆盖。
6. 命令验收：执行 `arms init`（带 `--policy`），按 `next` 的动作种类分别回写 `evaluate` 与 `reflect`（不调模型），再执行 `arms result`；面板「搜索」应出现该实验，导出 JSON 也能读到。交接的 `--samples` 要传样本文件路径，pilot 只接受 `purpose: evaluation`。
7. 公共页回归：打开 `web/rsi-observatory` 静态页，确认仍只有 GET 与只读展示。

### 16.6 自动化验证

```
python3 -m unittest tests.self_evolution.test_rsi_prep tests.self_evolution.test_samples tests.self_evolution.test_experiment_arms -v
node dsh-plugins/dsh-rsi-observatory/test/host.test.mjs
node dsh-plugins/dsh-rsi-observatory/test/client.test.mjs
python3 -m py_compile scripts/rsi_prep.py scripts/evolve/samples.py scripts/evolve/contracts.py
node --check dsh-plugins/dsh-rsi-observatory/lib/client.js
node --check dsh-plugins/dsh-rsi-observatory/host/index.js
```

`test_rsi_prep.py::test_generate_and_record_chain` 从生成的 spec 建状态、用固定 scorer 驱动、写搜索记录并读回，覆盖后续记录链路；没有真实模型调用。
真实仓库上另做了一次 `ui-gepa-accept`：control+gepa 两臂、`policy.yaml` 快照、`arms init` 带 `--policy`、确定性驱动、`arms result` 写搜索记录；`rsi_observatory.py list` 里该实验停止原因 `complete`、候选 3。没有调模型。
真机重载后打开「实验台 → 准备」，截图确认 0.10.0、五步与算法/区域/recipe/种子表单可见；界面内点「生成实验配置」这一步用户暂缓，未作为已验收项。

### 16.7 已知限制

1. 只生成单臂（可选 baseline 对照），自定义多臂仍手写 spec。
2. 只编辑既有 recipe，不新建 recipe。
3. 材料状态由 LoopSpec 与 Spec 校验推导，粒度比原 Workspace 的算法材料声明粗。
4. 样本只列运行时库与 `eval/samples`；trace/case/ixn 需先导入。
5. 准备页写配置会改当前检出文件；没有二次人工确认，只靠校验、冲突检测与备份。
6. `PrepPanel` 仍是单组件（约 750 行、多个状态与请求函数），后续按五步拆成子组件与 `usePrepDraft`；当前先保证行为可用。
7. 界面在 DSH 真机的排版与交互仍需逐屏检查；client 测试已覆盖五步静态渲染，但不覆盖点击后的请求。

## 17 AlphaEvolve 与 ReAPO 接入

### 17.1 fork 上的实现分支

| 分支 | 实现 | 基线 |
|---|---|---|
| `fork/codex/alphaevolve-native` | `scripts/evolve/alphaevolve.py` 的 MAP-Elites 提案策略、`experiment search --policy alphaevolve`、离线实验与 observatory 记录 | `3b5518ab`（当前分支祖先） |
| `fork/rsi/reapo-integration` | `scripts/evolve/loops/reapo.py`、`config/rsi/recipes/reapo-default.yaml`、`fixed_roles`、measurements、隔离样本守卫 | `2b74b299`（旧 main） |
| `fork/rsi/proposal-traceability` | Workspace 版两份算法 descriptor 与 UI；只作参考，不整支合并 | 旧 Workspace 分支 |

### 17.2 已接入

- ReAPO 作为原生 `LoopSpec` 注册：准备页的「搜索循环」会列出 `reapo`，recipe 列出 `reapo-default`；材料检查要求 `train` 角色，并补一个共享 `eval` 角色。
- ReAPO 的 `optimize` 动作需要 `--result-file`，生成包的命令清单已加入 `applyOptimize`。
- AlphaEvolve 作为提案搜索策略接入 `experiment search --policy alphaevolve`；准备页「算法与目标」会显示它的入口命令，但它不是 `LoopSpec`，不能写进 `experiment arms` 的臂。
- 相关提交：`4bfb75e6`（ReAPO）、`dd12b0d6`、`307018d8`、`b45709f8`、`9f09dfa7`（AlphaEvolve）。

### 17.3 边界

1. AlphaEvolve 读的是候选与分数已存在的场景文件，准备页不生成场景内容，只给命令入口。
2. ReAPO 的准备需要 `train` 与 `eval`（或 `dev`）两组样本；只选训练集时材料检查会拦。
3. ReAPO 的 `fixed_roles` 校验、measurements 与隔离样本守卫来自其分支；本轮已与 GEPA token 记录合并，冲突解析见提交 `4bfb75e6`。
4. 集成测试：`tests/self_evolution/test_reapo.py`、`test_alphaevolve.py`、`test_experiment_arms.py`、`test_rsi_prep.py`。
