---
name: resume-diagnosis
description: >
  续接被打断的昇腾诊断（开会、上下文 compact 之后「继续上次那个」），或接手另一台机器
  打包来的交接包；也可只查一条已收尾案例的上游状态（issue / PR 动了没有）。
  前两种从 traces/ 里的记录恢复现场。
---

# Resume Diagnosis

诊断不是连续时段——你正跑 check 命令，被拉去开会，回来 agent 上下文已被 compact，诊断链路丢失。

> **Async Trace 已开启时（`trace_offload.enabled: true`）**：本 skill 里"手工写 trace、运行 trace_transition.py、直接修订 report.md"的步骤全部跳过，改为：
> 1. 旧 trace 和报告仍按下面步骤只读恢复现场；第一条 `trace_note` 带 `action: "resume"`、`resume_from: "<旧 trace 的 session_id>"`（或文件名 stem）、`step: 旧 current_step+1`、`scope: "full"`，`output` 写恢复到的步骤，`reason` 写依据；
> 2. 后续关键判断照常调用 `trace_note`（不用重复 `resume_from`）；后台把事件续写回原 trace，顶层 `session_id` / `harness_session` / `created_at` 保持原值，`resume` 事件自动带当前会话的 `harness_session`；
> 3. 全路收尾时 `trace_note` 带 `report: true`，后台在**同一份报告文件**上修订；不要手工改 `traces/` 下的 YAML 或报告文件，证据文件可写入 `traces/evidence/`，新证据通过会话里的命令输出与 `trace_note` 记录。
> 4. 未开启 Async Trace 时，继续按下面的手工流程执行。

## 接手外来交接包（跨机那一半）

上家把一单打包带过来时（典型：路由与验证在前一台机器上做到一半，真正的大日志在另一台机器上），**不要用 `/diagnose` 重开一单**——那会把它当新问题重新收集、重新路由，得到的是一份与上家不同的现场，而真实状态本来就在包里。

1. **落位（机械动作归脚本）**：`python3 scripts/import_trace.py <包.zip | 包.md | 包目录>`——它校验包、落到 `traces/`、比对知识库版本、点出缺件，并打印一屏交接简报。同名冲突时它落成 `<sid>-imported-<n>` 而**不自动合并**（两台机器为同一个问题各开一单是常态，要不要合并是判断，交人）；同一份包重复接手它不重复落位。
2. **读那句简报 + `traces/handoff/<sid>.yaml`**（外来单才有这个文件，是交接单的机器可读那一份）：来源主机与知识库版本、交接意图（继续定位 / 复核结论 / 转上游）、上家留下的待补材料（`needs`）、未纳入与未内联的清单。
3. **版本不一致照实说**：本机知识库与上家不同时简报会点出来——`excluded_cases` 里的 id 可能不存在、候选排序可能不同。以本机库为准执行，发现候选集与 trace 记的对不上就如实说明，别把差异当成上家写错。
4. **缺件不等于"证据已齐"**：简报点名的 `missing`（单文件 md 通道未内联的大文件、传输丢件）要在第一屏就讲清，并按 `needs` 索取；缺着它们把上家的结论当已验证继续往下推，是把"上家没验完的部分"冒充成已验证。
5. **然后照下面的主流程续接**——外来包接手只负责把现场放到本地，恢复现场与继续定位的规则一条不变。

## 只查上游（不续接）

已收尾的单不在可续接之列（`status: resolved` 不续接），但它可能带着上游锚点。这时要知道的是
"上游动了没有"，不是"上次查到哪一步"：这条路径**不续接、不写 trace、不改状态**，只做一次查证，
外加一句判断。

1. 跑 `python3 scripts/verify_upstream_outcomes.py --case <case-id>`。默认就是 dry-run，不写任何文件；
   `--case` 可重复，按名单一次查几条。案例没有上游锚点时它不发查询，只在汇总里报一行「不可对照」。
2. 按结局说一句话，四种结局分开讲：
   - `上游确认`（issue 关闭为 completed / PR 已合入 / 旧 issue 由提交关闭）：内容被上游证实了。
     **这不等于你的部署已有这个修复**——要升级建议就先做落地实证（`skills/diagnose` 步骤 5 与
     `skills/diagnose/references/steps/5-deep-dive.md` 的「上游修复的落地实证」）。写回 `validation_record` 再加
     `--apply`；写回是知识库改动，走 PR。
   - `上游否定`且案例声明修复已合入（脚本把这条印成 `[矛盾]`，退出码 1）：停，交人判——是改锚点
     （指向修复 PR）还是改案例结论。dry-run 下脚本只把它列进「本次将写回」的计划，`--apply`
     并走 PR 之后才真的记 `inconsistent`——别说成「已经记了」。
   - `未验证`（issue 仍 open / 没有 PR 合入）：上游还没有结论。**不写任何字段**——「没证据」不是
     负结论。
   - `不可查证`（无 gh、未登录、网络失败、限流）：报查不到，不猜结局。
3. 结果只进对话，不进 trace：`resume` 事件只属于续接，这条路径一行 trace 都不写。

## 流程

**先看上次还在等什么，按 `feedback.case` 区分三种情况**：扫到的 state 文件里若有 `feedback.outcome: pending`，先看 `feedback.case` 是**真实 case id**、占位串 `pending-investigation`，还是**空值/缺失**（三种都出现过，定义见 `diagnosis_state.yaml.example`）。

- **真实 case id**（上次命中 case 并给了可应用 fix）：先点明上次的具体操作和要验证的现象，附案例编号和原标题。例如「上次建议关闭请求合并再测（`<case-id>`，<案例标题>）。试过后，请按原请求是否还会失败，回复 `解决`、`没解决` 或 `部分解决`。」尚未执行就保留待反馈状态，已提供结果则直接记录，不再问一遍。收到结果后，trace 记 `{action: feedback, case, outcome}`、把 `feedback.outcome` 从 `pending` 改成实际结果，再进入续接——**计数不在这里写**，由知识整理收尾的结算步骤落进条目使用记录。
- **占位串 `pending-investigation`**（没命中 case，只给了建议）：**不念这个占位串**（它不是 case id），也**不要求记 feedback 结算**（没有 case 可结算，结算脚本只会跳过它）。这类单等的是**现场材料**：按顶层 `last_action` 追问上次要求的那几项材料拿到了吗（没有它才退到最近一条 `evidence.missing`），把新证据接回诊断主循环。它**不是终态**——`status` 仍是 `in_progress`；结论出来时结果记在 `status` 与 `summary`，并把遗留的 `feedback.outcome: pending` 清掉（无命中单不用反馈轴承载结果，否则会出现「状态已结、反馈轴仍挂着」的两轴打架）。
- **空值/缺失**（写了 `outcome: pending` 却没填 `case`）：**一个字都别念**——照字面追问会问出「上次 的 fix 应用后解决了吗」，读者无从判断你在指哪一单。按占位串那一路处理（问现场材料、不记结算），并**顺手把这笔写清**：该单没命中就清掉 pending，确实在等材料就补成 `pending-investigation`。空值悬在那里，下次续接还得再猜一遍。

状态与结局词表见仓库根的 `trace-status.yaml`（**不是** `feedback_pending` 那个旧说法）。两条轴各管一件事：`status: resolved` 表示**诊断已收尾**（根因定位明确，或规避已验证而根因未定位——`ending.kind: workaround`），不表示 fix 生效；fix 行不行只由 `feedback.outcome` 记。命中单在给 fix 时挂 `pending`，这里追问后追加 `feedback` 事件改值——**改的是 outcome，不是给 status 补一句"修好了"**（status 早在收尾时就该落）。

其他待反馈的问题留在面板待办列表。开始新诊断时不追问旧问题。

**续接只清被续那一单，不顺手清算全库**：工程师开局说"继续上次那个"、或面板把某一单推过来时，只处理那一单的 pending。扫到**别的** session 还挂着 pending 时**一句话带过**（几笔、最早那笔挂了多少天、"面板待办面有『补反馈』入口"），不要求他当场逐笔回报。

0. **先解析 trace 目录**：`python3 scripts/shared_dir.py traces` 打印的绝对路径就是本会话要读写的 `traces/`（锚在**主检出**、跨 worktree 共读）——下面所有 `traces/…` 读写都以它为准，别写相对 `traces/`。
   解析后**先同步再比漂移**：`kb_drift.py` 会先调 `kb_sync.py` 做一次 fetch（只拉不合——诊断正在进行，不改工作区），再比 `kb_rev..远端分支` 与 `git status -- knowledge/`。

   输出分两种说清：
   - 「远端已合入这单用过的 case」；
   - 「本机未同步（落后未合并，旧内容下的结论仍成立，同步后要重验）」。

   后者给显式命令 `python3 scripts/kb_sync.py --merge --force`（跳过失败缓存直接试 ff-only，失败即报）。有漂移就先点出「这条 case 变了、按新内容重验」，再继续；没有 `kb_rev` 的旧单报「不可比」，不阻塞。
1. 读活跃的 `traces/*.yaml`（每个并发诊断一个文件；模板见 `diagnosis_state.yaml.example`，含 `trace` 数组）。**多个时列出让工程师选续接哪个**
   - **先看有没有配套的人读报告** `traces/<session_id>.report.md`（diagnose 步骤 6 产出）：它把结论、证据链、源码分析、机制图、修复方案、**当前状态与下一步**、**沉淀候选**集中在一处。先读报告能最快恢复"这单在查什么、停在哪、待回报什么"，也直接告诉你**这次能沉淀什么知识**（顶层 `sediment_candidates` 是同一份内容的结构化版本）。读报告**不替代**读 trace：报告的结论要用 trace 的 `reason`/证据核对，两者冲突时以 trace 的现场记录为准并记下冲突。
   - **续接时修订原报告**。Async Trace 开启时由后台按 `trace_note` 修订，不手工改文件。把新证据并入第 3 节，更新第 7 节的进展。判断改变时同步改第 1、6 节，必要时补第 4、5 节。更新基本信息里的「最后更新」，在第 10 节追加一行修订记录。详见 `skills/diagnose/references/report-template.md` 第 2 节。
   - 报告不存在（老 session 或未走完步骤 6）→ 照下面第 2、3 步从 trace 恢复，不视为异常。
2. **恢复完整现场（读 trace 全轨迹，不只元信息）**：
   - 按上次实际查到的情况接着说。把 `session_id`、`status`、`current_step`、已排除的案例（`excluded_cases`）、当前案例（`active_case`）和 `last_action` 串成简短说明，保留编号与含义，不逐个念字段名。
   - `last_action` 是**当前**提问：按它追问上次要的材料或决定拿到了吗；历史 `evidence.missing` 只作背景，不逐条重问。拿到回答后改写或清空 `last_action`，再继续。
   - **读 trace 数组恢复对话上下文**：上次问了用户什么、用户已回答了什么、已排除哪些候选及原因（`reason`）——续接是**接着上次的对话继续**，不是从头开始（用户已提供的信息不重复要）
3. **证据确认（跨 agent/session 的关键——agent 无法自证摘要够，必须用户裁决）**：
   - **复述证据清单**：每个 user 事件的 `content`（摘要）+ `evidence`（内联了什么 / 引用了哪些文件 `files` / 来源 `sources` / 已知缺口 `missing`）
   - **问用户："证据齐全吗？有遗漏吗？"**——跨 agent 时新 agent 只见过摘要，无法判断摘要是否等于原文；`missing` 字段自动列出已知缺口。用户确认齐全 → 继续；用户补充 → 更新该 user 事件的 `evidence` 后再继续
   - **文件证据可读**：`evidence.files` 是相对仓库路径（`traces/evidence/<session_id>/`），同工作区可直接读；读不到 → 问用户要
4. **续接必写 trace（与 diagnose 同要求，续接关键；Async Trace 开启时改用开头的 `trace_note` + `resume_from` 流程）**：确认续接开始后，往 `traces/<session_id>.yaml` 追加一条 `{role: agent, action: resume, harness_session: "$DSH_SESSION_ID", step: <current_step+1>, output: "续接 <session_id>，恢复到 step <N>"}`，**并刷新顶层 `updated_at: <ISO 时间>`**——这是诊断面板"最新活动置顶"的依据（续接 = 该 session 又活跃了）；后续续接中的关键决策同样带 `reason`（与 diagnose 的 trace 要求一致）。`harness_session` 写当前会话号，**顶层 `harness_session` 保持原始值不覆盖**：前者让状态条与跳转知道这一单在哪个会话被接手，后者继续用于成本 / 工具调用归因。续接中更正旧结论或来了新证据时，按三步走：
   - **先追加一条 user 事件**：`content` 写摘要，`evidence` 把新证据落进 `traces/evidence/<session_id>/`（铁律与 diagnose 相同，不写指纹）。
   - **再走 content 写入口**改 `summary` 与现场侧 / 日志过程 / 上游查证三段（`incident_timeline` / `failure_process` / `upstream_timeline`）：`python3 scripts/trace_transition.py <session_id> --field content --content-file <json> --by agent --json`。`kind` 取 `fact_corrected` / `conclusion_overturned` / `scope_changed` 等，`reason` 写触发来源；写入口按 id 比对自动生成一条 `revisions`。
   - **最后修订报告**：对应小节、基本信息「最后更新」、第 10 节修订记录各改一处；旧结论降级标注，不删。

   **不要手改 YAML**：手改没有修订记录，`hashes` 对不上，`verify_trace_status.py --all` 会报出来。改当前值只走 content 写入口这一条路。

5. 等人执行上次要求的命令并贴回输出，从 current_step 继续

## 恢复后的约束（继承 diagnose，不降低）

resume 只负责**恢复现场**——恢复后继续的是 `/diagnose` 的完整诊断循环（步骤 2-6），**不是更松的模式**。severity 闸门、版本软匹配、证据落盘铁律、连续失败 ≤2 等 diagnose 约束全部同样生效，完整定义见 `skills/diagnose/SKILL.md`（冲突时以 diagnose 为准），此处不逐条复述。仅续接特有的两条：

- `harness_session` 字段是续接的现场标记，恢复时不覆盖它；
- `resume` 事件只承载诊断状态（恢复到哪步、待办什么），不掺流程改进内容。

## 不要做

- 不要从头重新收集症状——state 文件里都有
- 如果 `session_id` 和当前不匹配，提示"该问题可能已被其他人接手——是否继续？"（并发检测，脆弱机制，只作提示不硬阻塞）
- **不要在这份 trace 里记录本 resume 期间发生的流程/设计讨论**（与 diagnose 的"trace 边界"一致——那是自演进信号，走 EV card / 自演进通道，不污染本问题的诊断 trace）。`resume` 事件只承载诊断状态（恢复到哪步、待办什么），不掺流程改进内容
- 续接中若需源码分析，按 diagnose「源码分析」一节走 `scripts/src_fetch.py`，退出码契约以那里为准；不自行决定 clone 到哪、不重复拉取

## 状态文件生命周期

case 标 `resolved`/`escalated` 时**留在 `traces/` 原位**（用 `status` 字段标记结单，**不挪去 `postmortems/history/`**——诊断面板与 `ascend_trace_status` 都只读 `traces/`，挪走会看不到/打不开）。`traces/` 持有全部诊断记录（进行中 + 已结单），**判"可续接"看 `status`**：只把 `in_progress`/`feedback_pending` 的当活跃可续接；`resolved`/`escalated` 的只作参考不可续接（不再提示"续接"）。**trace 历史不删**——它是路由准确率、执行保真度等指标的数据源（见 docs/guide/metrics.md）。`postmortems/` 只放知识 postmortem 工件（.md，Tier 3），不是 trace 的归档处（trace 是 gitignored 机密记录）。

**与诊断面板的联动**：resume 是 trace 的写入方之一——续接追加 `resume` 事件 + 刷新 `updated_at`，使该 session 在面板"更新 X 前"重置、置顶。面板"继续诊断"按钮 → 复制指令 → 本 skill 触发 → 续接写 trace → 面板刷新可见活动。任一环缺失（如续接不写 trace）衔接断，面板不反映续接。
