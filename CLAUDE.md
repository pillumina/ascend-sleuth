# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

> **常驻上下文的取舍**：本文件每次会话整份注入，成本与"这次用不用得上"无关。所以这里只放**每次都要遵守的约束**与**指路**；细节放各自的权威处，让需要它的那一刻去读。新增内容前先问：这条是每次都需要的吗？不是就放到写点（见 `docs/spec/writing-norms.md` §3）。

## Overview

ascend-sleuth is an Agent Skills-based diagnostic system for Huawei Ascend NPU training/inference issues. It structures support knowledge into an evolvable, multi-tier system so problem diagnosis improves over time rather than rotting.

This is a **knowledge/skills repo** — there is no build, no lint, no test suite, no application code. Everything is YAML case files, Markdown skill definitions, and Markdown postmortems.

## Architecture

### 三个闭环（读这套系统之前先分清）

系统由三个闭环构成，**混起来读是理解这套机制最大的障碍**。判断一个动作属于哪个闭环，比记住任何机制名都重要：

| 闭环 | 何时发生 | 入口 skill | 产出 |
|------|---------|-----------|------|
| **诊断闭环** | 每次问题（分钟级） | `diagnose`（被打断则 `resume-diagnosis`） | 修复建议 + `traces/<session>.yaml` |
| **沉淀闭环** | 定位结束 / 定期批量 | `to-postmortem`、`to-reference`、`issue-ingest` | `postmortems/inbox/` 草稿 → groom 升格为 case / reference |
| **演进闭环** | 内容流程收尾 / 全库体检轮 | `evolve-check`（只记信号）、`self-evolve`（只分诊） | signal → 分诊 → 确定性修复 / 内容 / 显式实验 / 高风险 EV 授权 → PR |

三者共用一条链：前两个产生数据，演进读数据改机制，改完回落。**机制地图、权威归属（每件事由哪篇文档说了算）与周度 runbook 在 `docs/mechanism/evolution-mechanism.md`——那是自演进元机制的唯一技术入口**。

### 两套传递机制（决定内容该放哪）

| 机制 | 何时进 agent 上下文 | 放什么 |
|---|---|---|
| 常驻指令（本文件、`AGENTS.md`） | 会话开始**整份注入** | 每次都要遵守的约束 + 指路 |
| skill（`skills/<name>/SKILL.md`） | 会话开始只注入 name + `description`，正文**按需读** | 某个流程的执行规则 |
| 子目录级指令文件 | 读到该目录的文件时才加载 | 该目录的局部约定 |

判据：一条内容只在某个动作发生时才需要 → 放那个动作的写点，不放在这里。

### Three-tier knowledge loading (controls context cost)

| Tier | Content | When loaded |
|------|---------|-------------|
| Tier 1 | `triage-tree.yaml` — routing in two layers: `workload_types:`（合法负载类型 + 每种负载类型目录面）then `natures:`（interrupt / precision / performance，性质词表**训推共用**，≤30 natures）。**聚合是生成物**：改词只改 `triage-tree.d/<性质>.yaml`（一性质一文件，清单在 `00-protocol.md` 的 `sources:`）；该目录走 `merge=union`，两人同一天加词两边都留；聚合 `triage-tree.yaml` 由主干 job 重建，不进 PR | Always |
| Tier 2 | `knowledge/<ns>/*.yaml` — structured case rules | Two-phase: read the **命中 (namespace × category) 的读侧视图** `knowledge/_index/<ns>__<category>.list` first（**一行一条 case**，字段 `id/category/title/symptoms 首条/sig/tok/compat/tags/score`；`sig`=quickly_check 字面量分支 ≤6、`tok`=全症状 token ≤12；完整 symptoms/quickly_check 在 case 本体。**为什么不是 YAML**：这份东西由人/agent 读，缩进/引号/嵌套要多花四成 token——同格实测 23449 → 约 16K，见 `docs/adr/0004` 的读侧一节与 `scripts/index_read_cost.py`）, filter candidates ≤5 by title/tag/symptom-summary（`sig`/`tok` 是判断证据；**排序仍由 agent 的相关性判断**，score 只破平——历史回放里 agent 判断的 top-3 命中优于任何机械排序键，现算：`python3 scripts/rank_candidates.py --eval` 打印同子集的三行对照）, then load the full body to verify with quickly_check. category 未定才回退 `<ns>.list`；全库总表 `_index.yaml`（嵌套 YAML，机器面）只在跨库比对时读。改 case 只改 case 本体；索引（读侧视图 + 总表）由主干 job 重建，不进 PR；本地预览跑 `scripts/rebuild_generated.py --check`（会写生成物；看完 `git checkout -- <生成物>` 还原，不要提交） |
| Tier 3 | `postmortems/` — raw investigation records | Keyword grep fallback when Tier 2 misses |

### Two orthogonal problem dimensions

下面是软件域内的两个维度。域的判断在它们之前：诊断流程第 2 步（路由之前）按仓库根 `domains.yaml` 的域列表，读各域的索引视图 `knowledge/_index/<域名>.list`，用条目的签名匹配；命中的前提是主证据在设备面（`npu-smi` 健康/ECC/板卡、BMC/OS 设备日志、链路/供电计数器），框架日志里的设备错误码不换域；命中后按该域的流程附录（`domains.yaml` 的 `flow_appendix`，即 `skills/diagnose/references/hardware-flow.md`）查表（条目在 `knowledge/hardware/`，按层级分片），不命中落软件域；硬件表未命中退回软件流程。域与这两个维度正交。

- **Where** (training vs inference × framework) — determines which namespace directory to search. **负载类型不由症状词判，由工程师的事实确定**（材料里写着→直接用；没写→第 1 步问一句；给了框架名→对到库里目录；一时不答→训练与推理都查并记 `workload_type: unknown`）。落在 `triage-tree.yaml` 的 `workload_types:`，与 trace 的 `workload_type` / `workload_type_source` 一起可观测（早期 trace 里这两个字段叫 `side` / `side_source`；当前还没有读端，将来接入时两种都取）。
- **What** (interrupt / precision / performance) — determines the diagnosis path and `quickly_check` shape. Interrupt uses error-signature grep, precision uses numeric threshold assertions, performance uses profiler metric comparisons. **Do not mix these.** 这三个性质就是 `triage-tree.yaml` 的 `natures:` 分支：症状匹配只判性质，词表训推共用一份，所以同一个宽词不再需要在两侧各写一遍、也不用靠分支顺序决定谁先接住。

### Skills

skill 的名单、分组与"谁用得上"**不在此处维护**：由 `docs/_manifest.yaml` 生成到 README 的「skill 名单」节（`scripts/build_docs_index.py --check` 保证一致）。每个 skill 的触发条件以其 `SKILL.md` frontmatter 的 `description` 为准——那份摘要由 agent harness 在会话开始自动注入，此处重复一遍只是双份常驻成本加漂移风险。

### Reference layer (prior knowledge)

`references/` 放先验知识（与具体事故无关的事实 + 方法论），与 case 并列。**它不是第四层检索**——不参与候选路由与排序。它的消费点都锚在流程里的缺口上：**数据缺口**（还没有测量数据 → 工具词条的采集面，在候选加载前消费）、**判断缺口**（理解侧：证据里的码/签名/名/版本组合 → 步骤 2 收尾查表族；背景侧：平台 / 软件 / 工具事实 → 同一步收尾取背景层，**与候选是否命中无关**）、**修复依据**（候选命中后按 `ref_knowledge` 取，步骤 3 阶段 2.5）、**方法缺口**（候选全未命中 → 步骤 5 取流程）。各处都只读 `status: active`。

- **两种组织形态**（组织单位 = 校验单位）：数据集表（error-code / fault-pattern / env-var-table，一族/一域/一模块一个文件）与独立词条（fact: platform-fact / software-fact / tool / command-side-effect；flow: methodology）。
- **生命周期**：to-reference 产出 `status: active` → PR review 即闸门 → 合入即生效；诊断只读 main 上的 active 内容，未合入的分支不进诊断上下文。修订 active 内容属 `kb/high-risk`（双签）；退化信号（低解决率、`last_verified` 过期、来源失效）由观测与 groom 报出。
- **聚类规则**：家族按来源划分；append-don't-create（新错误码进既有 family 表）；relate-don't-merge（主题聚合走 `tags` / `related_references`，不合并文件）。
- **无图存储**：关系是轻量单跳、可用词法表达；图算法（若将来做 trace 挖掘）留在离线工具里。
- 词条的字段定义与产出规则见 `references/README.md` 与 `references/_types.yaml`，产出流程见 `skills/to-reference/SKILL.md`。

### Case schema (YAML in `knowledge/<ns>/`)

字段定义、口径与"哪些内容不允许进库"见 [`docs/spec/case-schema.md`](docs/spec/case-schema.md)（canonical 示例：`examples/sample-case.yaml`）。
每次会话只需记住三条跨切面约束：

- `knowledge/` 与 `postmortems/` 含客户数据，属私有面，入库前脱敏；
- **源码不落库**：`src-code/` 是本地分析缓存（按版本平铺、锚主检出），知识库只记结论 + `source_ref` 指针；
- `compat` 版本匹配是**软**的：不匹配只降置信度，永不硬排除。

### Severity gate

诊断输出的安全语义——不是通知机制：诊断系统只输出建议，不接管通知行为。

- `benign` → 直接给 fix
- `service-affecting` → 给 fix，但标注 `fix_side_effects`（如需要重启）
- `data-loss-risk` → **不给 fix**；输出"先停训练、保留现场、通知 owner"

高危 root cause 的正确动作是**停**不是补丁：给 fix 让工程师继续跑可能加速损坏（诚实退化的延伸——不确定就承认，高危就停）。"通知 owner"是给工程师的一句话建议，不是系统对接 on-call/IM 的链路。

### Platform dispatch

平台差异是 case 内的**字段级**差异：一个 case 可有多段按 `platforms` 键控的 `diagnosis` 分支（如 `A2-910B` / `A3-910C` / `A5-950`）；无 `platforms` 字段视为跨平台。诊断 phase 2.5 注入匹配平台的背景摘要，未匹配的平台不给先验（每个 case 仍自带 `platforms` 键控的证据分支）。平台事实在先验层 `references/platform-facts/`（经 to-reference 带真实来源沉淀）。平台背景文档已废除（agent 生成、零外部来源）。

### Trace and misdiagnosis attribution

每个 diagnose 步骤往 `traces/<session_id>.yaml` 追加一条 `{role, ...}`。误诊归因靠它区分**case 错**（改知识 YAML）与**执行错**（改 skill 正文）；没有 trace 就无法归因，硬改可能弄坏本来正确的 case。

关键字段：`summary`（收尾整合的问题背景段，面板展开直接显示）、user 事件 `content` + `evidence`（`inline` / `files` / `sources` / `missing`——跨 agent 与会话自包含的关键，大文件落 `traces/evidence/<session_id>/`）、agent 事件 `output`（给用户）+ `reason`（决策依据）、`created_at` / `updated_at`（面板按后者排序）、`resume` 事件。**完整 schema、证据落盘铁律与行文要求**见 `skills/diagnose/references/diagnosis-trace.md`（与 `report-template.md`）。

### Eval

Golden-case 回归套件在 `eval/golden/`：公开仓只放构造示例，真实夹具进私有仓；LLM 非确定性 → 断言"top-3 命中"而非"必须第一"。

- **门禁分级（改哪里测哪里，不机械全量）**与判据强度：`docs/guide/eval.md`。
- **封存对照集** `eval/holdout.yaml` 按内容哈希钉住（`scripts/holdout.py --check`，CI `holdout-integrity`）：改内容或删除即红，合法改需维护者 `--reseal` 且 PR 带 `holdout-change` 标签。**强度注意**：哈希是硬门，但"谁有权 reseal"在 CODEOWNERS 落实前是半硬（有写权限者仍可打标签），别读成"已有人把关"。
- **评审把手**：受控实验的 measure 给“一条命令 + 期望”；高风险 EV 卡只记录授权/决策，不替代实验或 PR。`python3 scripts/ev_measure.py <卡号> --run` 对历史卡仍只证明效果，不证明价值。

## Multi-agent collaboration (worktree 约束)

多 agent/session 可能并发操作同一仓库，共享检出目录是冲突根源。四条每次都要遵守的规则：

1. **改 tracked 文件的活进 worktree**：`git worktree add <路径> <自己的 kb/* 分支>`，禁止在主检出目录修改或提交；同一分支同时只能被一个 worktree 检出。
2. **未进 git 的运行时件一律锚到主检出**，且**用绝对路径读写**：`python3 scripts/shared_dir.py <名字>` 是唯一入口（exec-log、`src-code/`、`traces/`、`postmortems/inbox/` 草稿、`proposals/{sessions,tasks,reviews,experiments}/`）。
3. **别写相对路径**：worktree 清理对 gitignore 件无提示、不报错（不是"会被 git 拦住"），而面板/周批/结算脚本读的是主检出那一份——"记录了但没人看得见"与"读不到就当成没有"会同时发生。
4. **串行与收工**：`ingest-state.json` 的游标更新无锁，必须串行；开工先 `git fetch <归属仓>`（默认 origin），收工前提交或 stash，不留未提交改动。

完整约定（不隔离的面如何在合流时解决、锁原语、worktree 清理）见 [`docs/guide/git-workflow.md`](docs/guide/git-workflow.md)。

## Key constraints

- **Normative foundation:** all design/implementation/evolution changes must be traceable to `docs/spec/design-principles.md` (the normative articles); the derivation chain lives in `docs/spec/design-theory.md` (four axioms → formulas → principles). An untraceable rule is suspect; an unexplainable real-world choice indicts the theory.
- **Diagnose does not access customer environments.** All info (logs, versions, errors) comes from the engineer pasting it. The agent's role is to ask for what's missing when information is insufficient.
- **Agent never applies fixes to production.** Fixes are suggestions for the human to apply.
- **知识库结构性状态**：实时数字**现算**——条数 `python3 scripts/index_counts.py`；容量线按**实读 token** 判（类视图与 ns 兜底视图各一条线，软 8000 / 硬 20000，政策在 `metrics/gates.yaml`），现算 `python3 scripts/index_read_cost.py`（同一张账还报先验层与阶段二候选全文，那两项只量不判）（生成物里不写数字——数字进 git 就会在并发合并时撞行或漂移；面板与体检脚本走同一条现算路径），**不在此硬编码**（条数随 KB 增长腐烂）；指标时序数据的**源**在 `metrics/timeline.d/<期号>.yaml`、**生成物** `metrics/timeline.yaml` 由 `scripts/build_timeline.py` 重建（读侧只读它），口径见 `docs/guide/metrics.md`。
- **人读面的名单与数字同样不硬编码**：skill 名单与文档目录由 `docs/_manifest.yaml` 生成，落点写在清单的 `blocks:` 段（名单落 `README.md` 的「skill 名单」节，文档目录落 `docs/README.md` 的「文档目录」节）。`scripts/build_docs_index.py` 负责生成与 `--check`，进 CI `docs-index`：**生成物不一致、`docs/` 下有未登记文档、或生成标记出现在非落点文件即红**。手写数字会腐烂且不报错。
- **人读文本的行文规范**：写任何给人看或给人审的文本——定位报告、trace 的 `summary`/`output`/`reason`、面板文案、EV 卡、case/reference 词条、postmortem、诊断对话输出、PR body、方案文档（`proposals/*.md`）、`docs/` 与 skill 正文——按 `docs/spec/writing-norms.md`：共用条目、必须保留的原值、每一面"共用还是定制"的判定都在那一篇，各面的写点见其 §3。**一段只放一件事**：给人读的文件里一段不超过 200 字，回答里一段不超过 3 句，超了就拆段或改成列表——长段落是 agent 压缩语义留下的主要痕迹，读者扫不到落点。**动笔前读它的 §1，提交前把改动段落对照 §1 再走一遍**。行文是判断性规范，不进 CI，靠这一步与独立预核（定义见 `docs/guide/git-workflow.md` 的「评审把手」一节）保证：改动碰到人读文本时，预核要另给可读性、逻辑性与黑话三项判定，逐项写结论。机械可判的切片分散在各面自己的门里，与行文相关的有 `docs-index`（即 `python3 scripts/build_docs_index.py --check`）、`render_review_summary.py --scan`、skill 正文的 `skill-self-contained`、面板文案的 `panel_render_check`（该列还列着 `build_index.py`、`verify_metrics.py` 这类与行文无关的门）；它们不替代独立预核。本仓反复出现的是下面五类，自查先看它们：① 自造代称与裸标识符：新简称、字段名、枚举值、脚本名、代号有没有在第一次出现处给中文含义（新简称按 §1 第 3 条；字段名与枚举值是 §2 第 1 类的原值，正文照原样保留，需要时在展开的技术视图或 tooltip 里给出，不替换正文用词）；② 有没有比喻与拟人（第 4 条）；③ 有没有强调副词与自我评价（第 6、8 条，如"恰好""唯一真实""如实标注"）；④ 同一个东西有没有两个名字（第 10 条）；⑤ 引用别人的结论有没有给出处（第 11 条，写 `文件:行号`、命令或编号，不写"有观点认为"）。
- **代号有生存范围**：`docs/glossary.yaml` 每条带 `scope`。记账号（roadmap 事项、治理缺口、触发信号、落地阶段）**只在各自的计划文档里裸用**；PR body / EV 卡 prose / 机制文档要引用就写中文含义（`scripts/render_review_summary.py --scan <文件或目录>` 会报越界）。`docs/adr/` 与 `proposals/` 是只追加档案，豁免且不追溯。
- **回复口吻**：开口直接说结论——一句话说完结果，或一句话说完接下来做什么，不要写「先说结论」「下面分三点」这类提示词。之后按顺序写这三段：怎么做、取舍与风险、要你确认的点；没有的段跳过，段名也不写进回复——这三段是骨架，不是标题。「怎么做」只写步骤与命令，不复述开头那句；能自己定的决定自己定、把依据写出来，只有你替不了的才留到第三段。一句话能答完的问题，说完就停。
  内部代号与只有读过 `docs/` 才这么说的词（卡号、事项号、机制名这类本仓简称，「口径」「判据」这类词），第一次出现都要先写中文含义，代号放括号里；能说「数怎么算」就不说「口径」，能说「看什么」就不说「判据」。
  「首先」「其次」「值得注意的是」「总而言之」这类词，划掉后句子仍然成立，就该删；「已如实标注」「严格遵循」这类自我评价直接删。原值照抄：字段值与枚举、路径与命令、报错原文、`文件:行号`、编号与数字、算子名、已成术语的比喻（如「体检」）。
- **Public/private separation:** `skills/`, `references/`, `examples/` are methodology (public). `knowledge/` and `postmortems/` with real content contain customer data and must stay private. `.gitignore` enforces this boundary for `traces/` files.
- **生成物归主干（并发提交不再冲突）**：索引、路由聚合、reference 索引、timeline、条目使用记录都由**合入后的主干 job** 重建并提交（`.github/workflows/rebuild-generated.yml`，核心 `scripts/rebuild_generated.py`）。PR 只交源文件；`generated-guard`（生成物守卫）挡手改生成物；门是覆盖检查（能从源产出齐全生成物），不是逐字节相同。生成物里不写数字（条数/容量/日期现算）仍是前提。**没有合入后重建流水线的部署**：没有这个 job 就不会自动重建；要么保留旧纪律（PR 带生成物 + 本地跑 `rebuild_generated.py --check`），要么在 main 上跑 `rebuild_generated.py --sync`（拉取、重建、提交、推送一条命令）。不重建的后果是新 case 不进索引、新路由词不生效，不是只慢一步。部署形态与两种纪律见 `docs/guide/git-workflow.md`。Retrieval is deliberately lexical/structural — no vector RAG (see `docs/adr/0002`).
- **Git gating:** KB changes land via PR — triage labels (`kb/new-pattern|variant|covered`), `kb/high-risk` dual sign-off, CODEOWNERS-based review (see `docs/guide/git-workflow.md`; `CODEOWNERS.example` is a placeholder until owners are named). Deployable centralized or as a framework fork — knowledge dirs never merge from upstream.
- **Skill self-containment (CI-enforced):** skill files (`skills/**`) must not reference ADR numbers (`ADR-\d{4}`), dates (`20\d\d-\d\d`), or EV card numbers (`EV-\d{4}-\d{3}`) — ADRs get revised/absorbed; a number anchor makes skill behavior look externally defined; dates read as facts; card numbers rot. Behavior rules must be inline; traceability belongs to git/PR/card history.
- **受控实验的预测必须可复现 (CI-enforced):** 行为质量改动在实验提案/experiment 的 `measure` 里带一条命令 + 期望（`expect_exit` / `expect_stdout` 至少一项），或如实声明不可度量。高风险 EV 卡只记录授权与历史，不替代实验结论。
- **Check-admission criterion (what deserves CI):** only rules that are ①mechanically checkable, ②have deterministic consequences, ③proven recurrent (failed ≥2×) go into CI. Judgmental norms stay as execution instructions + review spot-checks — never fake-hardened (原则六).
- **测试跨平台**：`tests/` 下的新增与修改按 `docs/spec/test-portability.md` 判定（显式 UTF-8、路径断言归一、字节级夹具、平台专有 API 跳过、外网用例默认 skip）；对应的静态检查与 Windows 单测已进 CI，判定强度与覆盖边界以那篇 §5 为准。
- **提交前必跑**：逐条命令以 `.github/workflows/kb-checks.yml` 与 `pr-template.yml` 为准（**不在本文件抄一份**——抄了会腐烂且不报错）。另有更重的端到端演练 `python3 scripts/rehearse_evolve_loop.py`：它在临时副本里真跑一遍闭环、并逐条复跑 CI 命令；**但它自己不进 CI，也不能替代上面逐条 `--check`**。`verify_exec_log.py` 不进 CI（exec-log 是运行时件）。
- **No more than 2 consecutive failed case attempts** — fall back to human on the third (serial protection against misdiagnosis cascades).
- **Log clipping is mandatory.** Only paste failed-rank logs + error stack tails into context. Full profiler data overwhelms the ~120K token reasoning sweet spot.
