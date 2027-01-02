# Git 工作流：审核、门控与合入

提交改动前，先确定分支、工作目录和哪些文件由工具自动生成。提交后，由分支保护、PR、CODEOWNERS、标签和 CI 共同决定谁来审核、哪些检查必须通过。本文面向提交或评审知识库改动的人，不涉及仓库改动链路的人不必读。

## 1 做完得到什么

改动合入 `main`，并通过「门控映射表」里与本次改动面相关的检查。所有知识库变更与 `knowledge-groom` 的例行维护批次都走 PR 合入。

## 2 前置条件

### 分支模型与分支保护

- `main` 已开启 GitHub ruleset（`main-protection`，禁止删除与强推、要求走 PR；当前单维护者阶段将审批人数设为 0 且未强制 CODEOWNERS 审批），`kb-checks` CI 从第一天就启用。
- ruleset 的 bypass 列表已配置 `DEPLOY_KEY` 对应的 deploy key。`GITHUB_TOKEN` 无法绕过保护；未配好时，合入后的生成物只能人工重建。

### 多 agent 并行与 worktree 约束

多个 agent 或会话并发修改同一检出目录，会导致未提交改动随 `git checkout` 串支，并覆盖 `ingest-state.json`、`metrics/timeline.yaml`、`postmortems/inbox/` 等共享状态。每个会话必须使用独立 worktree：

```bash
git worktree add ../ascend-sleuth-s<session> <自己的 kb/* 分支>
git worktree remove ../ascend-sleuth-s<session>
```

并行工作遵守五条边界：

1. **工作区隔离**：每个会话在独立 worktree 中检出全局唯一的 `kb/*` 分支；`.git` 对象库与 refs 仍全局共享。
2. **共享分支状态显式合并**：各分支的 `ingest-state.json`（`processed` 列表）按集合合并；索引等生成物直接重跑生成器，不逐行解冲突；清空 `postmortems/inbox/` 前先确认没有他人草稿。
3. **未跟踪运行文件锚定主检出**：在 git 2.39 实测中，被 `.gitignore` 忽略的文件不计入 dirty，`git worktree remove` 会静默删除它们而不提示 `--force`。因此跨会话复用的本地记录一律解析到主检出：
   - 锚定到主检出的目录与文件包括 `metrics/skill-exec-log.yaml`、`metrics/ev-measure-log.yaml`、`metrics/entry-activity.local/`、`src-code/`、`traces/`、`postmortems/inbox/`、`proposals/{sessions,tasks,reviews,experiments}/`、`learn-progress/` 与 `.s2-replay/evolve/`。
   - 路径唯一来源是 `scripts/exec_log_path.py`，agent 侧用 `python3 scripts/shared_dir.py <名字>` 查询绝对路径（`--list` 看全部）。
   - 写侧不要用相对路径写入 worktree，否则主检出上的面板和统计脚本都读不到，且 worktree 删除后记录直接丢失。读取 `traces/` 的脚本（`trace_metrics.py`、`trace_entry_activity.py`、兼容入口 `settle_trace_feedback.py`、`component_tally.py`、`replay_trace.py`、`metrics_snapshot.py`）默认读取主检出。
   - 留在 worktree 内、随清理消失的开发期产物包括 `.s2-replay/` 下除 `evolve/` 外的本地回放目录、`.ixn-replay/`、`.flow-replay/`、`.auto-fetch/` 与 `eval-reports/`，需要保留请在删除 worktree 前移出。
4. **无锁写入必须串行**：涉及 `ingest-state.json` 的拉取、`--mark-imported` 与游标更新没有文件锁，并发写会互相覆盖，必须串行执行。
5. **开工与收工纪律**：开工前先跑 `git fetch origin` 并核对当前 worktree 与分支；收工前提交或 stash，不留未提交改动。

### 诊断读侧的知识库同步

每次新建诊断单时，`trace_begin.py` 读取主检出 `.local/settings.json`（schema `ascend-sleuth-settings/1`，已被 `.gitignore` 忽略）的 `sync` 与 `identity` 段，并尝试拉取远端分支（超时 10 秒）。

当本地落后于远端时，同时满足五项条件才会执行 `ff-only` 快进合并：当前分支等于配置的 `branch`；`HEAD` 是远端祖先；`git status --porcelain -uno` 为空；无进行中的 merge、rebase 或 cherry-pick；`sync.auto_merge` 为开启状态。worktree 与 detached HEAD 绝不自动合并，以免把上游提交带入开发分支。

合并前会先检测未跟踪同名冲突：位于 `proposals/signals/` 下的冲突文件会自动归档到主检出 `.local/kb-sync-archive/<时间戳>/` 后继续合并；其余路径的冲突文件不移动，直接中止合并并返回 `untracked-collision`。

- **续接与同源校验**：续接诊断只 fetch 不合并，以免替换当前结论依赖的知识版本；需要查看远端变化时运行 `kb_drift.py` 或只读命令 `python3 scripts/kb_sync.py --show`。合并前还会校验 `sync.remote` 与归属仓 `identity.remote`（默认 `origin`）的 host 和 path 一致；不一致或显式配置的归属仓无法解析（`identity-unresolved`）时只 fetch 不合并，默认 `origin` 缺失时不拦截。写目标（提 PR 的远端与基线分支）独立配置，不做同源校验。
- **配置命令**：不要手改 `.local/settings.json`。查看状态用 `python3 scripts/kb_sync.py --show`；改同步项用 `python3 scripts/pr_status.py --set-sync`（支持 `--remote`、`--branch`、`--disable`、`--auto-merge off`、`--check-reminders on|off`、`--check-minutes`、`--check-full-access on|off`）；改归属仓用 `--set-identity --remote <名字>`；改提 PR 目标用 `--set-target --remote <名字> --base <分支>`。
- **自动与手动的边界**：`sync.enabled` 与 `sync.auto_merge` 只控制开单自动路径，不影响后台提醒（`kb_sync.py --check`）、手动同步（`kb_sync.py --merge --force`）与 `knowledge-groom`。整机离线部署在 `sleuth.config.yaml` 中设置 `sync.mode: "offline"`，所有联网同步自动跳过。合并后 `knowledge/` 立即生效，`skills/` 下次会话生效。
- **后台提醒与失败回退**：`check_enabled` 默认开启，`check_minutes` 默认 30 分钟（读侧夹紧到 5–720，写侧越界报 `E_ARGS`），定时路径每 60 秒至多轮询一次设置；`check_full_access` 默认开启，使后台只读 fetch 在受限部署上能读取 git 凭据。若 `--check` 因受限沙箱被拒写，脚本退回只读 `git ls-remote --heads` 探测是否有新提交（此时落后数未知）；凭据失败（SSH `Permission denied (publickey)`、`Host key verification failed.` 或 HTTPS 401/403、`Authentication failed`）不重探，直接记 `reason: credential`。
- **失败缓存**：失败结果缓存到 `.local/kb-sync-state.json`，记录脱敏后的单行 `fetch_error` 与来源 `source`（`check`、`manual` 或 `auto`，`--show` 显示为 `last_source`）。自动同步遇错后退避 10 分钟，`--force` 立即重试；后台检查连续失败 3 次或权限被拒时在状态条展开提示，成功一次即消除。

### 部署形态与目录归属

系统支持集中式（多团队共仓，按 `CODEOWNERS` 分审批权）与框架式（团队 fork 本仓，通过 `git fetch upstream && git merge upstream/main` 同步上游，改进以 PR 反提上游，内部知识不回流）。同步冲突按「fork 是否会写」分档处理：

| 归属档位 | 路径范围 | 同步与冲突规则 |
|---|---|---|
| 只接收 | `skills/`、`scripts/`、`docs/`、`examples/`、`tests/`、`dsh-plugins/`、`.github/workflows/`、`.github/PULL_REQUEST_TEMPLATE/`、根文档（`README.md`、`CLAUDE.md`、`AGENTS.md`、`CONTEXT.md`、`LICENSE`、`CODEOWNERS.example`、`diagnosis_state.yaml.example`）、机制记录（`proposals/ideas/`、`proposals/gates.yaml`、`proposals/component-aliases.yaml`）、评测集（`eval/holdout.yaml`、`eval/flow/`、`eval/interaction/`、`eval/issue-replay/`） | fork 不直接修改；若冲突则还原上游版本，把改进挪到反提 PR |
| 只在本仓 | `knowledge/`、`postmortems/`（含 `inbox/`）、`eval/golden/` 中的真实样例、`traces/` | 上游不合入本仓业务知识 |
| 两边都写 | `triage-tree.d/`、`references/`、`metrics/gates.yaml`、`trace-status.yaml`、`source-catalog.d/` | 追加型表项两边保留（`triage-tree.d/*.yaml`、`00-protocol.md` 与 `source-catalog.d/*.yaml` 已配 `merge=union`）；键控结构按语义合并 |
| 按部署快照源 | `metrics/entry-activity.d/` | 现役文件为覆盖式快照 `deploy-<部署>.yaml`（不配 `merge=union`）；同部署冲突时取任一侧后重跑 `trace_entry_activity.py --apply`。仅历史周文件 `20[0-9][0-9]-W*.yaml` 保留 `merge=union` |
| 单信号单文件 | `proposals/signals/` | 文件名由内容哈希生成，跨部署不撞号；同信号只更新 `occurrences` 与 `last_seen` |
| 每部署一份 | `sleuth.config.yaml`、`.github/CODEOWNERS`、`metrics/timeline.d/`、`metrics/field.d/`、`ingest-state.json`、`reference-ingest-state.json`、`eval/scorecard.yaml` | 冲突时一律保留本仓版本；部署标识保存在用户配置 `~/.config/ascend-sleuth/deployment-id`，不入 git |
| 自动生成物 | `knowledge/_index.yaml`、`knowledge/_index/`、`triage-tree.yaml`、`references/_summary-index.yaml`、`references/_procedure-index.yaml`、`references/_procedure-index/`、`references/errors/_code-gaps.yaml`、`metrics/entry-activity/`、`metrics/timeline.yaml`、`metrics/field.yaml` | 不逐行解冲突，还原基线后由脚本重建（清单见 `scripts/generated_plane.py`） |

未列出的路径默认按「只接收」处理；确实要写请先在本表登记。`ingest-state.json`、`eval/scorecard.yaml` 与 `metrics/timeline.d/` 仍将来源混在同文件内，待第二个真实部署接入数据时再按来源拆文件。

### fork 侧不产 EV 卡

`proposals/ideas/` 中的 EV 卡归上游统一编号，原因有二：`scripts/ev_proposal.py` 只按本地检出递增取号，fork 自产必然与上游重号；上游文档引用的卡号合入 fork 后会指向错误卡片。

fork 应在 `sleuth.config.yaml` 中显式声明 `evolution.role: signal-only`（唯一读取端是 `scripts/evolve_mode.py`，缺省值为上游模式 `maintainer`，另有 `off`）。该模式下照常记录信号与执行日志，但不产 EV 卡，机制缺口写进 MR 或 issue 反提上游。日常补案例、词条与方法论本就不产卡，EV 卡只用于高风险机制授权。

### Skill 自包含边界

`skills/<name>/SKILL.md` 必须做到脱离 `docs/` 仍能正确执行：运行时必需的阈值、上限、映射与检查单直接内联进 `SKILL.md` 或其 `references/`；`docs/` 只作为可选论证层引用，并注明「可选论证层」。新写或修改 skill 时，禁止新增执行必需的 `docs/` 依赖。

### 平台对应表

| 机制 | GitHub | GitLab | GitCode |
|---|---|---|---|
| 分支保护 | branch protection rule | protected branches | 保护分支 |
| 属主审批 | CODEOWNERS + require review | approval rules / CODEOWNERS | 评审规则 |
| 标签 | labels | labels | 标签 |
| CI | Actions | GitLab CI | 流水线 |

## 3 操作步骤

### 1 开分支与建 worktree

先执行 `git fetch origin`，从最新 `origin/main` 切出全局唯一的 `kb/<用途>` 分支并创建独立 worktree。收工前提交或 stash，不让未提交改动滞留工作区。

### 2 源文件与生成物分工

索引、路由聚合、reference 索引、timeline 与条目活动汇总均由脚本生成，分两种部署纪律（不要混用）：

- **自动部署（有合入后重建 job）**：PR 只提交源文件。CI 中的 `generated-guard`（`scripts/check_generated_untouched.py --base origin/<基线>`）拦截手改生成物；合入 `main` 后由 `.github/workflows/rebuild-generated.yml` 运行 `python3 scripts/rebuild_generated.py --check` 并自动提交。
- **手工部署（无合入后重建 job）**：二选一并在部署说明中写明。要么 PR 随源带上生成物并在提交前跑 `python3 scripts/rebuild_generated.py --check`；要么合入后由专人在 `main` 上跑 `python3 scripts/rebuild_generated.py --sync`（拉取、重建、校验、提交、推送一步完成；`--dry-run` 只预览不提交）。若无 `generated-guard` 且 `main` 受保护，可加 `--pr-branch chore/rebuild-generated` 推分支开 PR；有 `generated-guard` 时不可用该参数，必须把 `DEPLOY_KEY` 加入 bypass 或由有绕过权限的人跑 `--sync`。

`rebuild_generated.py --sync` 会拒绝非生成物的未提交改动和生成物目录下的未跟踪文件；若因分支保护推送失败，按终端打印的恢复命令把本地提交挪到分支。手工部署忘记重建会导致新 case 不进索引、新路由词静默不生效。

| 文件 | 谁提交 | 提交前命令 | 校验口径 |
|---|---|---|---|
| case 本体 `knowledge/<ns>/<cat>/*.yaml` | 人（PR） | 无 | `verify_case_draft.py --all` |
| 读侧视图与总表 `knowledge/_index/…` | 主干 job / 手工部署由人 | `rebuild_generated.py` | `build_index.py --check`（覆盖检查） |
| 路由性质 `triage-tree.d/<性质>.yaml` | 人（PR） | 无 | `build_triage_tree.py --check-sources` |
| 路由协议 `triage-tree.d/00-protocol.md` | 人（PR） | 无 | 同上（维护 `sources:` 与 `workload_types:`） |
| 路由聚合 `triage-tree.yaml` | 主干 job / 手工部署由人 | `build_triage_tree.py` | `build_triage_tree.py --check-coverage` |
| reference 索引 / timeline / 条目汇总 | 主干 job / 手工部署由人 | `rebuild_generated.py` | 各自 `--check` |

生成物刻意不写条数与日期（现算即可），避免并发合入冲突。CI 门采用「覆盖检查」（确认条目齐全且与源一致），不要求逐字节相同；如需归一化排序，可手动运行可选自检 `build_index.py --check --canonical` 与 `build_triage_tree.py --check`。

### 3 人读性与代号规范

以下约定覆盖文档、演进卡、技能、案例与 PR：

1. **机器字段不汉化**：YAML 枚举字段（`layer`、`status`、`method`、`authorization` 等）保持英文原值，它是脚本与 CI 的契约。
2. **首次出现即解码**：文档正文、PR 说明、报告中首次出现内部代号时写明「含义（代号）」，定位报告、issue 与 PR 正文按 [terminology.md](../spec/terminology.md) §3.4 使用自然中文。实验报告直接写实际操作与条件，不带临时组号。
3. **词表登记与作用域**：所有代号统一登记在 `docs/glossary.yaml` 并标明 `scope`（`["*"]` 仅给领域通用词，计划记账号只在对应计划文档内使用；EV 卡引用事项与信号代号例外，作用域含 `proposals/**`）。同一字面在多处含义不同（如 `` `A1` ``、`` `P0` ``）时，通过 `variants` 消歧，不改历史编号。
4. **跨文档引用写全名**：引用其他文档时写「文件名 §N」或小节标题，不写裸 `§N`。
5. **机械检查进 CI，文风判断归人工**：`docs-index` 校验 `docs/_manifest.yaml` 与文件列表一致；`code-glossary` 在 CI 中对本次新增或修改行运行增量校验，包括 `scripts/render_review_summary.py --scan-changed`（查未登记或越界代号，`docs/adr/` 豁免，`proposals/` 按行增量检查）和 `scripts/check_writing_norms.py --strict --base`（查机械行文规则，存量旧行不阻断无关 PR）。整体可读性与语气不进 CI，由审读与文档预核把关。本地批量审读可用 `scripts/render_review_summary.py --card/--diff/--scan` 渲染解码视图。

### 4 开 PR 与模板校验

`.github/PULL_REQUEST_TEMPLATE/` 下按变更对象分五类模板，随 fork 同步：

| 模板 | 适用场景 | 必含核心区块 |
|---|---|---|
| `methodology` | skill、脚本、文档、评测框架 | `背景与改动`、`审阅提示`、`验证`（兼容在途旧 5 节） |
| `knowledge_intake` | 新 case / postmortem 转正 | `背景与动机`、`初筛结论`、`脱敏自查`、`完整性` |
| `knowledge_modification` | 修改已有 case 高风险字段 | `背景与动机`、`触发条件`、`变更依据`、`双签`、`影响与回退` |
| `reference` | `references/` 词条变更 | `背景与动机`、`变更类型`、`词条清单`、`来源与验证状态`、`查重与归类` |
| `structure` | triage-tree / 命名空间重构 | `背景与动机`、`变更类型`、`依据`、`迁移检查单`、`双签` |

`pr-template` CI 运行 `scripts/verify_pr_body.py`，缺失上表必含区块即判红。后四类模板同时提供推荐填写的 `审阅导读` 节以减轻审阅负担，但该节不参与强制拦截。提交前先在本地自检标题与文风：

```bash
python3 scripts/verify_pr_body.py --strict-style --title '<PR 标题>' < 正文.md
```

严格模式同时检查标题长度（去掉 `type(scope):` 后不超过 35 字且不用 `+` 拼接多件事）、正文散文长度（不超过 2000 字）、单段长度（不超过 220 字）、禁用词与本地路径泄漏。模板元数据写在 HTML 注释中，正文从首个 `## ` 标题开始；标签不会随模板自动打上，需用 `gh pr create --label` 显式指定。

### 5 审批、标签与高风险双签

知识沉淀流转路径为 `draft(inbox/) -> triaged(三分类标签) -> reviewed(人审) -> merged(升格或转正)`，被拒条目关闭并留记录。常用标签如下：

| 标签 | 作用对象 | 含义 |
|---|---|---|
| `kb/new-pattern` | inbox 条目 / PR | 预分诊为新根因，建议升格 Tier 2 |
| `kb/variant` | 同上 | 已有 case 的变体，建议并入扩展 `compat` |
| `kb/covered` | 同上 | 已被覆盖，仅转正 Tier 3 底稿 |
| `kb/needs-structurer-review` | 条目 | 校验失败，格式或结构可疑 |
| `kb/needs-human-review` | 条目 | 语义不明，需人工介入 |
| `kb/high-risk` | PR | 触及高风险清单，需要双签 |
| `kb/groom-report` | issue | 周期知识整理摘要归档 |
| `kb/stale` | issue / 条目 | inbox 停留超两周，标红催办 |

以下六类变更（与 `skills/knowledge-groom/SKILL.md` 同步）必须打 `kb/high-risk` 并在正文写明触发条款：新建 `common/` 权威记录、新建框架命名空间、修改 `expected`、修改 `fix_on_mismatch`、修改 `compat` 区间、通过 `score_override` 手动覆盖排序分数。

`.github/CODEOWNERS` 已在主干生效，当前规则统一指向 `@pillumina`；`CODEOWNERS.example` 保留为分权后的双组审批示范。由于平台原生不校验审批人是否分属不同小组，且当前 `main-protection` 规则集未开启强制 CODEOWNERS 审批，双签与 required review 现阶段均属「需人工确认」。

### 6 合入与通知

审批通过后合入 `main`。自动部署无需额外操作，手工部署按步骤 2 执行重建。

- **周期整理与积压通知**：维护摘要写入变更 PR 正文并 `@` 对应 owner，同时开 `kb/groom-report` issue 归档；停滞超两周的 inbox 条目开 `kb/stale` issue 催办。
- **待回访反馈不入 git**：`traces/*.yaml` 中的 `feedback`（`outcome: pending`）与 `feedback_pending_since` 可能含客户现场信息，受 `.gitignore` 保护，只通过续接扫描与面板待办展示，不得搬进 issue；新诊断首屏也不追问历史积压的 pending 单。

### 7 fork 首次同步检查单

1. 执行 `git fetch upstream && git merge upstream/main`，核对 `git status`，冲突应只落在「两边都写」档位的路径。
2. 若「只接收」路径冲突，还原上游版本，将改动移入反提 PR。
3. 「每部署一份」保留本仓版本，「自动生成物」不手解，交由脚本重建。
4. 本地跑 `python3 scripts/rebuild_generated.py --check` 与 `python3 scripts/verify_proposals.py --check` 确认通过。

## 4 怎么确认做对了

平台与 CI 能硬性强制的是审批记录、YAML 语法与自动部署下的生成物新鲜度；脱敏是否彻底、根因是否正确、严重度是否恰当仍靠流程约定与抽查。

### 门控映射表

每道门的具体命令与参数以 `.github/workflows/kb-checks.yml` 为准，可运行 `grep -n -B2 "run:" .github/workflows/kb-checks.yml` 现查，本文不抄录命令以免过期。

| 检查项 | 机制 | 实际强度 |
|---|---|---|
| YAML 语法与生成物新鲜度 | PR 重建并跑 `--check`；`main` 由 `rebuild-generated` 提交 | 强制（自动部署）；手工部署为约定 |
| 命名空间变更审批 | `.github/CODEOWNERS` + ruleset required review | 开启强制审批后生效 |
| 高风险双签 | `kb/high-risk` 标签 + 共享资产 owner 审批 | 需人工确认（单维护者阶段尚未分权） |
| 脱敏与 severity 纪律 | `to-postmortem` 流程 + `knowledge-groom` 抽查 | 约定 |
| skill 改动 eval 回归 | 按 [eval.md](eval.md) 分级回放；改输出契约另做盲辨 | 约定至需人工确认 |
| eval 观测新鲜度 | `eval-scorecard` 校验固定回归样例哈希 | 哈希为强制；目标 case 变更仅提示复核 |
| 统计脚本正确性 | `unit-tests` 按改动筛选单测（见 `scripts/select_unit_tests.py`） | 强制（覆盖充分度靠人工把关） |
| EV 卡预测可复现 | `proposal-audit` 校验 `predicted_effect.measure` 结构 | 结构为强制；命令有效性为约定 |
| 面板契约 | `panel-checks`（含其读取的 `skills/**`、`docs/**`） | 强制（断言质量靠人工把关） |
| 对照集防削弱 | `holdout-integrity` 哈希校验 + `holdout-change` 标签 + CODEOWNERS | 哈希为强制；单维护者阶段需人工自律 |
| 负载类型覆盖 | `eval-scorecard` 内置 coverage 步骤（见 `eval_workload_type_coverage.py --help`） | 某负载类型归零为强制；格级缺口仅提示 |

### CI 触发结构

`.github/workflows/kb-checks.yml` 是全仓校验事实源；本地起手检查至少跑 `python3 scripts/rebuild_generated.py --check`，完整端到端演练跑 `python3 scripts/rehearse_evolve_loop.py`（不含 `pr-template`）。修改 CI 时需同时照顾两层过滤：

- **粗网（workflow 级 `paths:` 与事件）**：`push` 仅在 `main` 触发，`pull_request` 命中目录 glob（`scripts/**`、`knowledge/**`、`.github/workflows/**` 等）以及根级配置与文档（如 `README.md`、`CLAUDE.md`、`domains.yaml`、`sleuth.config.yaml`、`.gitattributes`、`triage-tree.yaml`、`trace-status.yaml` 等，完整清单见 `.github/workflows/kb-checks.yml`）时触发。粗网宁宽勿漏，防止新增脚本静默跳过 CI。
- **细网（`changes` job 的分组输出）**：产出 11 个分组布尔量（`docs`、`knowledge`、`postmortems`、`references`、`metrics`、`proposals`、`eval`、`bench`、`skills`、`code`、`panels`）、全量标记 `all` 与变更文件列表 `code_files`。各 job 按实际读取目录声明 `if:` 条件；无法比对 diff 时一律退化为全量 `true`，绝不静默当成零改动。
- **脚本改动与单工作流设计**：校验类 job（如 `index-freshness`、`case-structure`、`reference-validation`、`metrics-validation`、`proposal-audit`、`docs-index`、`holdout-integrity`、`eval-scorecard` 等）均包含 `code` 条件，避免改坏验证脚本却无人复验。全仓维持单 workflow + job 级 `if:`，确保被跳过的 job 上报 `skipped` 而非缺失；后续在 ruleset 中配置必需检查时，必须把 `changes` 本身列入 required check，防止 `changes` 失败导致下游全部 `skipped` 被误判放行。

### 评审把手与独立预核

CI 只证明内部自洽，不证明改动值得合入（避免 [records.md](../mechanism/records.md) §3.1 描述的「橡皮图章」）。评审时可用两项独立把手：

1. **EV 卡效果复验**：运行 `python3 scripts/ev_measure.py <card-id> --run` 执行预测判据（退出码 `0` 符合、`1` 证伪、`2` 无法判定），`--audit` 盘点全库覆盖度（`verify_proposals.py` 的 `MEASURE_CUTOVER` 之前旧卡豁免）。该命令验证效果是否出现，不代替人判断价值。
2. **提交前独立预核**：运行 `python3 scripts/precheck.py policy --base origin/main` 获取模式、档位与上限。哪些改动面会进哪一档，以该命令的输出为准；指南这里只列主要触发面：脚本/机制面的 `scripts/**`、`dsh-plugins/**`、`.github/workflows/**`、`eval/**`、`tests/**`、`proposals/**`、`docs/spec/**`、`docs/mechanism/**`、`metrics/gates.yaml`、`triage-tree*` 与 `docs/guide/git-workflow.md`，文档面的 `AGENTS.md` 等根人读文档，以及配置类的 `sleuth.config.yaml`、`.gitignore`。`selfcheck` 模式只跑自动检查；需要独立判断时由另一会话先读 diff 与代码、再读 PR 正文，按档位输出报告（开头一句中文结论 + `MERGE_READY: yes/no`，按阻断级、重要级、建议级列出带 `文件:行` 与可复跑命令的证据，元信息放文末）：

| 档位 | 模式 | 轮次与上限 | 核心核查点 |
|---|---|---|---|
| 文档档（`docs`） | `light` | 1 轮，最多 3 条，3000 字符 | 可读性、逻辑性、黑话三项逐行给结论；核对 `writing-norms.md` §1、可验证声明、代号登记与 skill 内联边界 |
| 内容档（`content`） | `light` | 1 轮，最多 3 条，3000 字符 | 实跑 `route_check.py` 与 `quickly_check.expected`；与相邻 case 查重；核查脱敏 |
| 脚本/机制档（`script`） | `full` | 1+1 轮，最多 5 条，6000 字符 | 构造并实跑反例；查门禁漏洞、临时残留、受影响文档与跨平台断言 |

预核按五类缺陷排查：文案与代码相反、入口或补救动作缺失、断言未校验真实行为、跨平台路径与换行遗漏、错误与回退路径未测。第 2 轮起只审增量 diff，同问题重复即止；未决项写入 PR 预核段交 reviewer 裁决。每季度跑 `python3 scripts/precheck.py audit --dir <主检出 proposals/reviews>` 审计实效，连续 3 批零采纳或采纳率低于 30% 时把文档档降为纯机器自检。预核属判断性工作，不进 CI，也不替代双签和 reviewer 随机抽审。

## 5 出错了怎么办

| 故障或冲突 | 处理方式 |
|---|---|
| `triage-tree.d/` 冲突 | 已配 `merge=union`，极少冲突；若出现标记，两边新增行都保留并删标记，聚合交主干 job 重建 |
| 生成物冲突 | 生成物不进 PR；旧分支误带时先 `git checkout origin/main -- <生成物>`，自动部署交主干 job，手工部署跑 `rebuild_generated.py --check` |
| `metrics/entry-activity.d/deploy-*.yaml` 冲突 | 取任一侧解决冲突标记，再跑 `python3 scripts/trace_entry_activity.py --apply` 重算 |
| case 本体冲突 | 唯一需要人工按语义合并的文件（并发冲突对比实验可跑 `python3 tests/test_concurrent_submit.py`） |

自动部署建议开启「合并前分支须为最新」，让内容冲突在合入前尽早暴露。

## 6 怎么退回去

- **未合入改动**：提交或 stash 后，用 `git worktree remove ../ascend-sleuth-s<session>` 删除独立 worktree。
- **fork 同步出错**：「只接收」面还原上游版本，「每部署一份」保留本仓版本，「生成物」直接重跑生成器。
- **已合入回滚**：不在本文范围，按平台标准 revert PR 流程处理。
