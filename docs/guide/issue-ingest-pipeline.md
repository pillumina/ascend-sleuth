# Issue → Case 导入管道

本文是把上游 issue 批量导入成 case 的操作指南。读者是做外部来源沉淀的维护者。只处理本地已有材料的沉淀不必读，那条路径见 [to-postmortem](../../skills/to-postmortem/SKILL.md)。

## 1 做完得到什么

把上游 issue（GitHub 的 vllm-ascend、GitCode 的 cann 各仓等 closed issue）筛选、评估、沉淀为 case。自动化止步于产 draft，升格分场景（原则五：自动化产出建议，人做决定）。draft 默认进 inbox 批量审；owner 预授权的自动化源（本管道即配置的持续管道）产出的草稿 verification 链完整，可直接调 groom 升格，不等例行维护。知识生效点（draft → active）默认由人，自动化源的直接升格是 owner 预授权的例外。

管道流程是已落地部分；定时任务自动化是蓝图，见「定时任务设计（未落地，方案）」。

## 2 前置条件

- 一个源配置：labels / min_comments / limit。首次确认后写入 `ingest-state.json` 的 `sources.<source>.config`。
- `ingest-state.json` 状态文件：`processed` 记录已导入编号；`last_fetch_*_closed` 是拉取游标。
- `gh api`：评估阶段按需取单条 issue 的 body。

### 交互分级（skill 实践）

| 用户给到什么 | agent 行为 |
|---|---|
| 完整参数 | 直接执行（不打扰） |
| 框架名/仓库 | 查 config 复用；无 config 调查（label 体系/规模）→ 建议 → 确认 → 固化 config |
| 不明确 | 引导问框架 → 走半明确路径 |

config 固化：首次确认过的源配置写入 `ingest-state.json` 的 `sources.<source>.config`，同一仓库下次不再问同样的问题（与 case/先验沉淀同一哲学）。

## 3 步骤

1. 拉取。跑 `scripts/fetch_issues.py`：GitHub 源走 `gh api`，GitCode 源走 `gitcode api`（`--host gitcode`）；输出同一份精简缓存（`number`/`title`/`comments`/`closed_at`/`labels`/`state_reason`，不含 body）。GitCode 没有 `state_reason`，该字段为空，filter 只把它用于排序。

```bash
# 拉取 triaged 池（增量：--since 用上次游标）
python3 scripts/fetch_issues.py --repo vllm-project/vllm-ascend --state closed \
  --labels triaged --since 2026-08-27T00:00:00Z --output /tmp/issues.json
# 或只取指定编号（人已挑好的批次）
python3 scripts/fetch_issues.py --repo vllm-project/vllm-ascend \
  --issues 2767,3444,8359 --output /tmp/picked.json
```

两条路径的差别只有取哪些编号：

- 输出与池拉取同一份精简缓存（字段同上），后续过滤与幂等照常。
- `--issues` 与 `--labels` / `--since` 互斥；`--state` 对按编号取不起作用。
- GitHub 源的 PR 编号会被跳过并打印；GitCode 的合并请求编号走 issues 端点会 404，脚本按「编号或仓库不存在」报错。
- 编号不存在时直接报错，不静默少一条。
- 按编号取时，下一步 `issue_filter.py` 要加 `--no-cursor`。一小组指定编号的 `closed_at` 不代表池的时间边界，写进增量/补拉游标（`last_fetch_*`，分别记往新取与往早取的时间边界）会把它们挪坏。

2. 硬过滤 + 启发式排序。跑 `scripts/issue_filter.py`，产出候选 JSON（`--report`）。

```bash
# 硬过滤 + 启发式排序 + 候选报告
python3 scripts/issue_filter.py --cached /tmp/issues.json \
  --state ingest-state.json --source "github/vllm-project/vllm-ascend" \
  --labels triaged --min-comments 3 --limit 20 --report /tmp/candidates.json
```

3. 评估。subagent 按需 `gh api issues/<n>` 取 body，判断「可否沉淀 + 是否与现有 case 重复」。

4. 沉淀。通过的走 `to-postmortem` / `to-reference`（自动路径产 draft → `postmortems/inbox/` 或 `references/<type-dir>/`）。

5. 标记。跑 `issue_filter.py --mark-imported`，追加 `ingest-state.json` 的 `processed`（幂等）。

```bash
# 评估通过、沉淀完成后标记已导入（幂等）
python3 scripts/issue_filter.py --state ingest-state.json \
  --source "github/vllm-project/vllm-ascend" --mark-imported 14660,14655
```

6. 转正。升格分场景：draft 默认进 inbox，owner 批量审（groom，人工例行维护）→ active；owner 预授权源（本管道）的 draft 可直接 groom 升格 → active。

### 池选择

| 池 | 信号 | 建议 |
|---|---|---|
| `triaged` | 维护者确认过（555 条 closed） | 主池，信噪比最高 |
| `bug` | 全 bug（1581 条 closed） | triaged 不够时扩展 |
| 全部 closed | 含 feature/question | 不推荐（噪音） |

### 幂等与可重复

- `ingest-state.json`：`processed` 记录已导入编号（硬排除，重复跑不重导）；`last_fetch_*_closed` 是拉取游标（增量参考）；`config` 固化用户确认过的源配置（labels/min_comments/limit，同一仓库下次不重问）
- `--mark-imported`：沉淀完成后自动追加 processed（脚本化，不靠手工）
- 拉取无状态、过滤纯本地，管道可重复执行，结果稳定

### Token 节省设计（分层）

| 层 | 做法 | Token 成本 |
|---|---|---|
| 拉取 | `fetch_issues.py` 精简字段（不含 body），重定向文件 | ≈0（不进 context） |
| 硬过滤+排序 | 纯机械：label 池 / 评论数 / 标题 / 启发式（triaged>bug、state_reason=completed、评论数） | 0 |
| 评估 | 只对候选按需取单条 body，判断价值 | ~1-2K/条（花小钱过滤） |
| 沉淀 | 判断通过的才提炼 | ~3-5K/条（产资产，值得花） |

### 定时任务设计（未落地，方案）

状态：蓝图。

自动化的正确边界：拉取 + 硬过滤 + 候选报告是机械的（检查准入判据 ✓），评估与沉淀是判断性的（不进自动化）。

候选载体（GitHub Actions schedule，如每周一 08:00）：

1. `schedule: cron('0 8 * * 1')` 触发 workflow
2. `gh api "repos/vllm-project/vllm-ascend/issues?state=closed&labels=triaged&since=<游标>"`（GITHUB_TOKEN 可读公开 repo）
3. `scripts/fetch_issues.py` 拉取精简字段 → `scripts/issue_filter.py` 硬过滤 → 候选列表
4. 候选写入 issue 注释或 PR（如候选清单文件 `docs/ingest-candidates.md` 随 PR 提交；该文件当前不在本仓，属运行时新建），人看候选后触发评估+沉淀

不做的是：自动评估价值（读 body 判断）、自动沉淀（draft 前的判断环节留给 agent + 人）。转正例外：owner 预授权的自动化源产出的 draft（verification 链完整 + pre-triage 判别完成）可直接调 groom 升格，是预授权下的批量执行，非绕过人审（聚合 PR 仍人审合入）。

启用条件（按需）：管道经人工跑通 ≥2 轮且候选质量稳定后，再落地定时任务。

## 4 怎么确认做对了

- 拉取产出缓存 JSON，含 `number`/`title`/`comments`/`closed_at`/`labels`/`state_reason`，不含 body。
- 过滤产出候选 JSON（`--report`）。
- 标记后 `ingest-state.json` 的 `processed` 追加编号；重复执行不重导。

## 5 出错了怎么办

无。原文没有记录失败现象与处置；管道的幂等设计使重复执行不产生重复导入。

## 6 怎么退回去

无。原文没有给出回滚步骤；状态更新是向 `processed` 追加编号，原文没有给出撤销标记的命令。
