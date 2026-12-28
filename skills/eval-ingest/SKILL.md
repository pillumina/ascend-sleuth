---
name: eval-ingest
description: >
  补评测集：从 GitHub/本地 issue、已结单的 sleuth trace 或本地 case 建诊断候选样本（candidate），
  补根因与修复后交人复核入池。用户说「补评测集 / 补 field 样本 / 从 issue 加评估样本 /
  把已结单案例回流成样本」，或 self-evolve 报告 field 评估不足时用。
---

# Eval Ingest（评测集补充）

这是评测集的补充入口，不是 case 沉淀入口。`issue-ingest` 产出 case 草稿；本 skill 产出候选样本。两者可以消费同一条 issue，但 processed 分命名空间，互不吞并。

## 触发

- 用户说「补评测集」「从 issue 补些评估样本」「field 样本不够」「把已结单的案例回流成样本」；
- `python3 scripts/evolve.py run` 的 `next_actions` 出现 `field_eval_short`；
- 已有样本被吸收、test 失效或目标族缺口，需要补 field/core。

不触发：用户要沉淀 case → `/issue-ingest`；用户要跑一轮改进 → `/self-evolve`。

## 最小提示词

用户只需要说场景，类型、来源、用途由 skill 补默认值；缺什么再问什么，不要求用户先背命令。

| 用户说 | 默认解释 |
|---|---|
| 「把这条诊断加入评测集」 | 当前/指定 trace，`object_type=diagnosis`、`origin=field`、`purpose=evaluation`；source 取 trace 路径 |
| 「把这个 case 加入评测集」 | case YAML，`--from postmortem`；source 取 case id / 来源 trace |
| 「补 20 条 field 样本，repo=...，labels=...」 | issue 导入，先 dry-run；只问缺的 repo/labels/limit |
| 「把这条候选补答案并复核」 | 对指定 candidate 做 `set-answer`、`check`、`review` |

只问三类缺失信息：来源路径（或 repo/labels）、根因与修复、是否已脱敏。三项已有就不重复问；不要求用户写 `--from`、`--dry-run` 这类命令，agent 自己按本 skill 组装。

## 交互顺序

```mermaid
flowchart TD
  A[问 repo / labels / limit / min-comments / dry-run] --> B[ingest-issues --dry-run]
  B --> C{候选列表}
  C -->|改参数| A
  C -->|确认| D[ingest-issues 正式执行]
  D --> E[set-answer 补 expected]
  E --> F[check → review]
  F -->|通过| G[active/field → draw-test]
  F -->|拒绝| H[rejected，不进评测池]
  G --> I[promote core（需要时）]
```

只问四类事：哪个 repo、哪些 label、取多少条、先 dry-run 还是直接导。其余由脚本做：元数据拉取、PR/已处理/label/评论/标题过滤、按需取 body、查重、state 幂等。

## 已结单 case 回流

两类来源，走同一个入口，不新开 skill。这个入口不依赖 DSH：skill 只调用仓库里的 Python 命令，Claude Code、Codex 等 harness 能读 skill、能跑 Python 就能用。

| 来源 | 判断 | 入口 |
|---|---|---|
| 走过 sleuth | 有 `traces/<session>.yaml` 与报告 | `sample new --from trace --trace <path>` |
| 没走 sleuth | 有日志/定位文档，先有 case YAML | 先 `/to-postmortem` 产 case，再 `sample new --from postmortem --case <path>` |
| 已有 case（inbox 或 knowledge） | 已结单、有 root cause / fix | `sample new --from postmortem --case <path>`；先 dry-run |

先跑 dry-run 看完整性与查重，不直接写队列：

```bash
python3 scripts/evolve.py sample new --from trace \
  --trace traces/<session>.yaml --dry-run --json
python3 scripts/evolve.py sample new --from postmortem \
  --case <case.yaml> --dry-run --json
```

确认后去掉 `--dry-run` 即写入本地队列。来源文件用主检出的路径（例如 `/Users/<you>/projects/ascend-sleuth/traces/<session>.yaml`），不要写相对当前 worktree 的路径。

状态有八种：`ready`（可提交）、`needs_answer`（缺根因与修复）、`needs_sanitize`（未脱敏）、`needs_source`（缺来源）、`non_diagnostic`（没有可判别现象）、`duplicate`（本地或评测集已有同来源）、`absorbed`（已进知识库）、`stale`（trace 已不在）。

### 批量回流

用户一次给多条 trace 时，逐条处理，不合并成一个样本：

1. 对每条 trace 跑 `sample new --from trace --dry-run --json`，汇总状态、重复与缺失字段。
2. 只对 `ready` 或补完 `needs_answer` / `needs_sanitize` 的候选去掉 `--dry-run` 建样本；`duplicate`、`non_diagnostic`、`stale` 留原状并报原因。
3. 逐条 `set-answer`、`check`、`review`，不因为批量就跳过复核；`review` 仍逐条通过或拒绝。
4. 报告总数、通过数、拒绝数与原因；没有通过的候选不算入 field。

批量只省重复输入，不省复核；`review` 不会因为「批量」自动 approve。

补答案只问两个问题：**根因和修复，与现场一致吗？这条能共享吗？**

```bash
python3 scripts/evolve.py sample set-answer --id <id> \
  --resolution '<根因与修复>' --confidence maintainer-reviewed --sanitized true
python3 scripts/evolve.py sample status --id <id> --json
```

规则：

- 诊断结束只产 feedback 候选，不直接产 evaluation；`proposed` 里的 agent 结论不是答案。
- 没走 sleuth 的案例先用 `to-postmortem` 抽症状/根因/修复，本 skill 只补样本字段，不重抽。
- 已进知识库的标 `absorbed`，转 regression，不进 evaluation。
- `sanitized: false` 能留本地 feedback；转 evaluation 或升 core 会被 `review` / `promote --to core` 拒绝。`sample status` 的 `needs_sanitize` 是投稿门槛，不是禁止本地反馈复核。
- 查重同时看本地队列、`eval/issue-replay`、`eval/holdout.yaml` 与 `knowledge/`；重复只提示，不静默丢弃。

## 步骤

1. **确认参数**：repo、labels、min-comments、limit、是否 dry-run；默认先 dry-run。
2. **dry-run**：

   ```bash
   python3 scripts/evolve.py sample ingest-issues \
     --repo <repo> --labels <labels> --limit <n> --dry-run
   ```

   先按标题说明哪些问题值得评测，附上原 issue 编号便于核对。把跳过原因按类别汇总。参数不对就回到第 1 步。

3. **正式导入**：去掉 `--dry-run`。默认 state 写当前检出的 `ingest-state.json` 的 `<source_id>/evaluation` 命名空间；样本库仍锚主检出。
4. **补答案**：逐条

   ```bash
   python3 scripts/evolve.py sample set-answer --id <id> --expected '<json>'
   ```

   答案来自维护者核过的 issue resolution/fix；不把评论里未确认的猜测当答案。

5. **复核**：`sample check --id <id>`，再 `sample review --id <id> --approve|--reject`。ingest 不自动 active。
6. **入池**：通过后是 active/field evaluation；需要 test 时 `sample draw-test`；需要 core 时 `sample promote --id <id> --to core`。
7. **停点**：达到 field/test 目标就停；候选拒绝、body 空、重复来源如实计数，不补假样本。

汇报进度时分开说找到了多少问题、有多少能用于评测、还有哪些缺答案。例如「找到了 6 条，其中 4 条已有可核对的答案。另 2 条只描述了现象，暂时不能用来评判回答对错。」按实际审核结果报告新增、拒绝、跳过数与原因。预览时说明尚未写入。

## 分支与失败

| 情形 | 行为 |
|---|---|
| gh 未安装/未登录 | 停下，给安装/`gh auth login` 修法；不写半份样本 |
| source 不可达/本地 cache 坏 | 退出 2；dry-run 也失败，不更新 state |
| PR 混入、已处理、label 不匹配、评论少、标题排除 | 跳过并计数；不创建样本 |
| body 空/太短/标题像 feature | 跳过；不进入候选 |
| 重复 source/id | 跳过；第二次运行幂等 |
| 候选没有答案 | 留 candidate；`review` 会拒绝，先 `set-answer` |
| review 拒绝 | 留 rejected；不进入评测池 |
| test 退休/失效 | 先 `absorb`，再 `draw-test` 按剩余槽位补齐 |
| 维护者拿不准答案 | 不猜；留 candidate 或拒绝，记原因 |

## 边界

- 只建 candidate；不自动 active、不自动 promote core、不自动合并。
- 不改 `knowledge/`、`references/`、case 草稿；case 沉淀走 `/issue-ingest`。
- 评论、关联 PR、resolution 不进入样本 `input`，防止泄题。
- 类型来自 `expected.namespace/category`，不拿 issue label 猜；`samples.strata` 配每层 test 目标。
- 所有人都能调用本 skill；写权限仍由 policy、CODEOWNERS、分支保护和人工 review 约束。
- 完整来源协议、过滤规则和 state 语义见 [evaluation.md](../../docs/mechanism/evaluation.md)。
