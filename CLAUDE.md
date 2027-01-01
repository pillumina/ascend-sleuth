# CLAUDE.md

> **常驻上下文的取舍**：本文件每次会话整份注入，成本与"这次用不用得上"无关。所以这里只放**每次都要遵守的约束**与**指路**；细节放各自的权威处，让需要它的那一刻去读。新增内容前先问：这条是每次都需要的吗？不是就放到需要时才读的文件里（见 `docs/spec/writing-norms.md` §3）。

## Overview

ascend-sleuth 是昇腾 NPU 训练/推理问题的 Agent Skills 诊断系统。本仓是知识/skill 仓——无 build、无 lint、无测试套件，内容是 YAML case、Markdown skill 与 postmortem。系统概述见 `README.md`。

## 内容放置与加载

- **两套传递机制**：常驻指令（本文件、`AGENTS.md`）会话开始整份注入，只放每次都要遵守的约束 + 指路；skill（`skills/<name>/SKILL.md`）只注入 name + `description`，正文按需读。判断标准：一条内容只在某个动作发生时才需要 → 放那个动作发生时才会读的文件，不放在这里。
- **三层知识加载**：Tier 1 `triage-tree.yaml` 路由（改词只改 `triage-tree.d/<性质>.yaml`，清单见其 `00-protocol.md`）；Tier 2 `knowledge/<ns>/*.yaml`，先读读侧视图 `knowledge/_index/`（字段与读取成本见 `docs/adr/0004`，现算 `python3 scripts/index_read_cost.py`），候选 ≤5 后读本体用 quickly_check 验证；Tier 3 `postmortems/` 关键词 grep 兜底。诊断流程入口见 `skills/diagnose/SKILL.md`。
- **域判断先于负载/性质两维度**：按仓库根 `domains.yaml` 的域列表读 `knowledge/_index/<域名>.list`，命中前提是主证据在设备面；细节见 `domains.yaml` 与 diagnose 流程附录。
- **负载类型由工程师的事实确定**，不由症状词判：材料里写着→直接用；没写→问一句；一时不答→训练与推理都查并记 `workload_type: unknown`。
- **三性质 interrupt / precision / performance 决定诊断路径与 quickly_check 形态，不要混用**；词表训推共用一份。
- skill 名单不在此维护：由 `docs/_manifest.yaml` 生成到 README 的「skill 名单」节。
- Reference 层（`references/`）是先验知识，不参与候选路由与排序；组织形态见 `references/_types.yaml`；无图存储：关系是轻量单跳、词法可表达。
- Case schema 见 `docs/spec/case-schema.md`。
- 平台分派是 case 内按 `platforms` 键控的字段级差异，见 `skills/diagnose/references/platform-dispatch.md`。
- 每个诊断步骤往 `traces/<session_id>.yaml` 追加记录，用于误诊归因：区分 **case 错**（改知识 YAML）与**执行错**（改 skill 正文）。完整 schema 与证据写入要求见 `skills/diagnose/references/diagnosis-trace.md`。
- Eval 检查分级与通过条件见 `docs/guide/eval.md`。保留测试集的哈希封存已由 CI（`holdout-integrity`）强制；强度注意：`.github/CODEOWNERS` 已生效但首批规则只有单一维护者，"谁有权 reseal"仍需人工确认，别读成"已有人把关"。

## Severity gate

诊断输出的安全语义——不是通知机制：诊断系统只输出建议，不接管通知行为。

- `benign` → 直接给 fix
- `service-affecting` → 给 fix，但标注 `fix_side_effects`（如需要重启）
- `data-loss-risk` → **不给 fix**；输出"先停训练、保留现场、通知 owner"

高危 root cause 的正确动作是**停**不是补丁：给 fix 让工程师继续跑可能加速损坏——不确定就承认，高危就停。"通知 owner"是给工程师的一句话建议，不是系统对接 on-call/IM 的链路。

## Soft match

`compat` 版本匹配是**软**的：case 的 compat 区间与客户环境不匹配或无法比较，只把 case 降为定位线索，永不硬排除出候选集；`mismatch` / `unknown` 不再算命中，不能引用它的 fix（规则见 `skills/diagnose/references/steps/4-verify.md`）。

## Multi-agent collaboration (worktree 约束)

多 agent/session 可能并发操作同一仓库，共享检出目录是冲突根源。四条每次都要遵守的规则：

1. **改 tracked 文件的活进 worktree**：`git worktree add <路径> <自己的 kb/* 分支>`，禁止在主工作目录修改或提交；同一分支同时只能被一个 worktree 检出。
2. **未进 git 的运行时文件一律放到主工作目录**，且**用绝对路径读写**：`python3 scripts/shared_dir.py <名字>` 是唯一入口。
3. **别写相对路径**：worktree 清理对 gitignore 件无提示，而结算脚本读的是主工作目录那一份。
4. **串行与收工**：`ingest-state.json` 游标更新无锁必须串行；开工先 fetch，收工前提交或 stash。

完整约定见 `docs/guide/git-workflow.md`。

**返工知识 PR**。处理评审意见并成功推送后，即使本轮没运行 Groom，也要为已在本机登记的知识 PR 执行 `python3 scripts/groom_recheck.py --refresh-pr <原PR链接> --base <远端>/<目标分支> --head <已推送提交号>`。失败时说明已推送、登记未更新及原因，保留原 PR 和草稿。若案例内容变化（含诊断文字纠错），按 `skills/knowledge-groom/SKILL.md` 第 5 节只重评受影响的草稿。请用户重新确认变更项后，用完整清单和 `--pr-url` 更新同一 PR 的登记。

## Key constraints

- **Normative foundation:** design/implementation/evolution 改动必须可追溯到 `docs/spec/design-principles.md`；推导链在 `docs/spec/design-theory.md`。不可追溯的规则可疑。
- **Diagnose does not access customer environments.** 所有信息（日志、版本、报错）由工程师粘贴提供；信息不足时 agent 的职责是问清缺什么。
- **Agent never applies fixes to production.** 修复只是给人执行的建议。
- **私有面脱敏**：`knowledge/` 与 `postmortems/` 含客户数据，入库前脱敏；`src-code/` 只作本地分析缓存，知识库只记结论 + `source_ref` 指针。
- **No more than 2 consecutive failed case attempts** — fall back to human on the third.
- **Log clipping is mandatory.** 只把失败段日志 + 报错栈尾贴进上下文；完整 profiler 数据会撑爆约 120K token 的推理甜点区。
- **人读文本行文**：写任何给人看或给人审的文本按 `docs/spec/writing-norms.md`；一段只放一件事，按内容分段，不按字数或句数截断；动笔前读其「输出场景与适用边界」及 §1；解释陌生机制或配置时按需读 §7。提交前把改动段落对照 §1 再走一遍；改动碰到人读文本时，预核另给可读性、逻辑性、黑话三项判定。能自动检查的部分由各面的检查覆盖，不替代独立预核。给读者看的报告、issue、PR 正文不写本仓流程词（见 `docs/spec/terminology.md` §3.4）。五类高频自查：① 陌生简称说明实际作用，对方已理解的不重复解释；② 类比须有真实机制与边界；③ 无强调副词与自我评价；④ 同一事物不两个名字；⑤ 引用结论给出处（`文件:行号`、命令或编号）。
- **代号有生存范围**：`docs/glossary.yaml` 每条带 `scope`；判断规则、例外与自查命令见 `docs/guide/git-workflow.md` 的「人读性与代号约定」一节。
- **PR 正文防耗神**：第一屏说清四件事：解决什么、怎么看改前/改后、重点审哪几个文件与未改什么、隐式取舍与回退。验证输出超过 15 行放 `<details>` 折叠；不逐文件复述 diff；不写仓库外的本机路径。改前/改后按四类选写法：行为与 CLI 用短对照表，性能与成本用同条件数字表，界面给前后截图，纯内部重构首行写明外部行为不变。细则见 `docs/spec/writing-norms.md` 的「PR 正文防耗神」一节。
- **回复口吻** 先答眼前的问题。追问时沿用刚才的例子和数值，接着讲对方没想通的那一步。只要命令就给命令。解释陌生机制时，用具体场景说明谁拿到了什么、做了什么、结果为何变化。问配置就给能改的内容、实际效果和限制。比较用表，改动用代码块，顺序或关系复杂时再用步骤或图。给建议要说明哪条证据影响了选择、什么条件下适用、有哪些风险。证据不足就说还缺什么，区分事实、推断与假设示例。交接时重新核对证据。用自然、专业的中文，不把内部检查表当作答复，也不用刻意口语或比喻代替解释。实验报告按实际条件指代各组，标题、图表和正文都不显示 `T1` 一类的临时编号。其他必要的内部代号首次出现时配中文含义。字段、路径、命令、错误码与数值原样保留。详见 `docs/spec/writing-norms.md` §3「对话回复」与 §7、`docs/glossary.yaml`。
- **Check-admission criterion (what deserves CI):** only rules that are ①mechanically checkable, ②have deterministic consequences, ③proven recurrent (failed ≥2×) go into CI. Judgmental norms stay as execution instructions + review spot-checks — never fake-hardened (原则六).
- **自动生成的文件由主干重建**：索引等生成的文件由合入后的主干 job 重建，PR 只交源文件（`generated-guard` 挡手改）。没有重建流水线的部署必须保留旧纪律或手动跑 `scripts/rebuild_generated.py --sync`，否则新 case 不进索引。
- **Git gating:** KB changes land via PR — triage labels, `kb/high-risk` dual sign-off, CODEOWNERS review（见 `docs/guide/git-workflow.md`）；knowledge dirs never merge from upstream。
- **提交前必跑**：逐条命令以 `.github/workflows/kb-checks.yml` 与 `pr-template.yml` 为准，不在本文件抄一份。更重的端到端演练 `python3 scripts/rehearse_evolve_loop.py` 不进 CI，不替代逐条 `--check`。
- **测试跨平台**：`tests/` 与 `dsh-plugins/**/test/` 下新增与修改按 `docs/spec/test-portability.md` 判定。
