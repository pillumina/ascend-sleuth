# 常驻注入 agent 指令逐条 claim 分类审计

审计对象：`CLAUDE.md`（135 行，22,692 B）、`AGENTS.md`（9 行，883 B）、`CONTEXT.md`（133 行，10,848 B），主检出 `/Users/daisy/projects/ascend-sleuth`，2026-12-07 版本。
分类：R=复述代码/类型/生成物可现查内容；E=机械可判规则；J=判断性规范。字数为 awk 按字符计（不含标题行与空行的杂项约 1,000 字未逐条归入）。

## CLAUDE.md

| 条目摘句 | 出处 | 类 | 处置 | 字数 |
|---|---|---|---|---|
| This file provides guidance…Claude Code | CLAUDE.md:3 | R | delete（工具自述，无信息量） | 102 |
| 常驻上下文的取舍：只放每次约束与指路 | CLAUDE.md:5 | J | keep | 361 |
| Overview：Agent Skills 诊断系统描述 | CLAUDE.md:9 | R | point-to-README.md（一行） | 220 |
| knowledge/skills repo，无 build/lint/test | CLAUDE.md:11 | R | point-to-README.md | 203 |
| 三个闭环表 + 入口 skill + 产出 | CLAUDE.md:19-23 | R | point-to-docs/mechanism/evolution-mechanism.md（闭环表是机制文档内容的复述） | 约700 |
| 判断动作属于哪个闭环最重要 + 链描述 | CLAUDE.md:17,25 | R | point-to-evolution-mechanism.md | 约400 |
| 两套传递机制：常驻整份注入 vs skill 按需读 | CLAUDE.md:29-33 | J | keep（内容放置判据，本文件自身的元规则） | 约430 |
| 判据：只在动作发生时需要→放写点 | CLAUDE.md:35 | J | keep | 约134 |
| Tier 1 triage-tree 两层结构、merge=union、主干重建 | CLAUDE.md:41 | R | point-to-triage-tree.d/00-protocol.md（字段与清单现查；"聚合是生成物"归 E） | 约550 |
| Tier 2 读侧视图字段清单 sig/tok 定义、为何不是 YAML、23449→16K 实测 | CLAUDE.md:42 | R | point-to-docs/adr/0004 + scripts/index_read_cost.py（字段清单可由 schema/索引文件现查；实测数字属硬编码、会过期） | 约1000 |
| Tier 2 两阶段流程、排序由 agent 判断 score 只破平 | CLAUDE.md:42 | E | convert-to-索引加载协议检查（rank_candidates.py --eval 已可现算对照；流程细节应在 diagnose skill） | 约450 |
| 改 case 只改本体、索引主干重建、本地预览 rebuild --check | CLAUDE.md:42 尾 | E | delete（已被 generated-guard + rebuild-generated.yml 强制， prose 重复 CI） | 约160 |
| Tier 3 postmortems grep fallback | CLAUDE.md:43 | R | point-to-diagnose skill | 60 |
| 域判断流程：domains.yaml、设备面证据、flow.md 查表 | CLAUDE.md:47 | R | point-to-domains.yaml + diagnose 流程附录（可现查） | 约620 |
| 负载类型由工程师事实确定，不由症状词判 | CLAUDE.md:49 | J | keep（判断性规范，机械不可判"事实来源"） | 约690 |
| Do not mix 三性质；词表训推共用 | CLAUDE.md:50 | E | convert-to-triage-tree.d 词表检查（可写"同一词不出现在两个 nature 分支"的静态检查） | 约400 |
| skill 名单不在此维护，由 _manifest.yaml 生成 | CLAUDE.md:52-54 | R | keep as 指路（一行即可；与 CLAUDE.md:120 重复，见矛盾清单#5） | 410 |
| Reference 消费点四缺口（数据/判断/修复/方法） | CLAUDE.md:58 | R | point-to-skills/diagnose 流程（消费点锚在流程里，复述流程内容） | 约717 |
| Reference 两种组织形态 | CLAUDE.md:60 | R | point-to-references/_types.yaml | 约180 |
| Reference 生命周期、kb/high-risk 双签 | CLAUDE.md:61 | E | delete（PR label 门已强制） | 约190 |
| 聚类规则 append-don't-create / relate-don't-merge | CLAUDE.md:62 | E | convert-to-新检查（扫描同族多文件/重复主题文件） | 约120 |
| 无图存储原则 | CLAUDE.md:63 | J | keep（设计原则，不可机械判） | 约80 |
| 词条字段定义指路 | CLAUDE.md:64 | R | keep as 指路 | 约70 |
| case schema 指路 | CLAUDE.md:68 | R | keep as 指路 | 约120 |
| 脱敏：knowledge/postmortems 私有面 | CLAUDE.md:71 | E | convert-to-PII 扫描检查（部分可机械化；现有 CI 无此门） | 约120 |
| 源码不落库，src-code 只作缓存 | CLAUDE.md:72 | E | convert-to-检查（knowledge/ 内不出现代码块/二进制） | 约130 |
| compat 软匹配 | CLAUDE.md:73 | R | point-to-docs/spec/case-schema.md（与 CONTEXT.md:55-57 重复，见矛盾#6） | 约120 |
| Severity gate 三档行为 | CLAUDE.md:79-81 | J | keep（诊断安全语义，每次诊断都要遵守；与 CONTEXT.md:51-53 重复，见矛盾#6） | 约250 |
| 高危停不是补丁；通知 owner 不是链路 | CLAUDE.md:83 | J | keep | 约250 |
| Platform dispatch 字段级差异、背景文档已废除 | CLAUDE.md:87 | R | point-to-skills/diagnose/references/platform-dispatch.md | 536 |
| trace 关键字段清单 | CLAUDE.md:93 | R | point-to-skills/diagnose/references/diagnosis-trace.md（字段清单可由 schema 文档现查，本条已自称"完整 schema 见…"却仍抄了半份） | 约620 |
| trace 用于误诊归因，case 错 vs 执行错 | CLAUDE.md:91 | J | keep（与 CONTEXT.md:43-45 重复，见矛盾#6；二选一保留） | 约200 |
| Eval golden 套件、top-3 命中断言 | CLAUDE.md:97 | R | point-to-docs/guide/eval.md | 约200 |
| 门禁分级指路 | CLAUDE.md:99 | R | keep as 指路 | 约60 |
| holdout 哈希封存 + reseal 强度注意 | CLAUDE.md:100 | E | convert-to-已有 CI holdout-integrity（删 prose；"CODEOWNERS 未落实"一句留 J 备注） | 约420 |
| 评审把手：measure 一条命令+期望 | CLAUDE.md:101 | E | delete（与 CLAUDE.md:130 完全重复，见矛盾#4） | 约244 |
| worktree 四规则（进 worktree、shared_dir 绝对路径、别写相对路径、串行收工） | CLAUDE.md:107-110 | E | convert-to-收工前检查（可写脚本：主检出 git status 必须干净、shared_dir.py 路径校验；规则 3 的后果说明缩为一句） | 约1100 |
| worktree 完整约定指路 | CLAUDE.md:112 | R | keep as 指路 | 约60 |
| Normative foundation 可追溯 | CLAUDE.md:116 | J | keep | 340 |
| 诊断不接触客户环境 | CLAUDE.md:117 | J | keep | 约150 |
| agent 永不代改生产 | CLAUDE.md:118 | J | keep | 约145 |
| 结构性状态数字现算、不硬编码、timeline 源/生成物 | CLAUDE.md:119 | E | convert-to-verify_metrics.py / index_read_cost.py（"生成物里不写数字"可加 grep 检查； prose 删） | 766 |
| 名单与数字由 _manifest 生成、docs-index 红 | CLAUDE.md:120 | E | delete（docs-index CI 已强制；且与 CLAUDE.md:52-54 重复，见矛盾#5） | 487 |
| 行文规范 + 五类自查 | CLAUDE.md:121 | J | keep 但缩（约 40% 可删：门清单列举与 writing-norms §1 细则复述可缩成指路；五类自查保留） | 2110 |
| 代号有生存范围、--scan 报越界 | CLAUDE.md:122 | E | delete（render_review_summary.py --scan 已强制） | 404 |
| 回复口吻三段骨架、删填充词、原值照抄 | CLAUDE.md:123-125 | J | keep | 1207 |
| Public/private separation | CLAUDE.md:126 | E | convert-to-.gitignore/CI 路径检查（已由 gitignore 半强制；加 CI 路径断言后删 prose；与 CLAUDE.md:71 部分重叠） | 248 |
| 生成物归主干、generated-guard、无流水线部署告诫 | CLAUDE.md:127 | E | convert-to-generated-guard（前半已被 CI 强制，删；"没有重建流水线的部署"告诫是 J 备注，留一句）；末句 no vector RAG 属 R | 1016 |
| Git gating 标签/双签/CODEOWNERS | CLAUDE.md:128 | R | point-to-docs/guide/git-workflow.md | 338 |
| Skill self-containment 禁引 ADR/日期/卡号 | CLAUDE.md:129 | E | delete（CI skill-self-contained 已强制， prose 重复 CI） | 约404 |
| 受控实验 measure 可复现 | CLAUDE.md:130 | E | delete（CI 已强制；与 CLAUDE.md:101 重复，见矛盾#4） | 274 |
| Check-admission criterion 原则六 | CLAUDE.md:131 | J | keep | 288 |
| 测试跨平台按 test-portability.md 判定 | CLAUDE.md:132 | R | point-to-docs/spec/test-portability.md | 约400 |
| 提交前必跑以 workflow 为准，不在此抄 | CLAUDE.md:133 | R | keep as 指路（正例：声明不抄且确实未抄；rehearse 演练一句保留） | 357 |
| ≤2 连续失败转人工 | CLAUDE.md:134 | E | convert-to-trace 步数检查（diagnose 循环可计数强制） | 约130 |
| Log clipping 只贴失败段日志 | CLAUDE.md:135 | J | keep | 约172 |

## AGENTS.md

| 条目摘句 | 出处 | 类 | 处置 | 字数 |
|---|---|---|---|---|
| 项目指令在 CLAUDE.md | AGENTS.md:3 | R | keep as 指路 | 171 |
| 写人读文本按 writing-norms（含完整适用面列举） | AGENTS.md:5 | R | point-to-docs/spec/writing-norms.md（**自相矛盾重复**#1：面清单已声明在 writing-norms §3，此处又抄一遍） | 299 |
| 回复口吻三段摘要 | AGENTS.md:7 | R | point-to-CLAUDE.md「回复口吻」（**自相矛盾重复**#2：同一规范两份常驻副本，漂移风险正是 CLAUDE.md:5 自己警告的） | 203 |
| 英文复述前两条 | AGENTS.md:9 | R | delete（**自相矛盾重复**#3：与 :3/:5 同义的第二份） | 181 |

## CONTEXT.md

| 条目摘句 | 出处 | 类 | 处置 | 字数 |
|---|---|---|---|---|
| 文件定位：术语表、用词以此为准 | CONTEXT.md:3 | J | keep（缩为一行） | 约60 |
| 领域术语词条（Case/Postmortem/Groom/Triage Tree/Namespace/Category/Dispatch Axes/Confidence/ref_knowledge/consumed 等） | CONTEXT.md:7-42,63-69 | J | keep（术语规范，不可机械化） | 约4200 |
| Severity / Soft Match / Trace 词条 | CONTEXT.md:43-57 | R | point-to-CLAUDE.md 对应节或 case-schema（**自相矛盾重复**#6：CLAUDE.md 已声明细节放权威处，术语表又整段复述了 severity 三档、compat 软匹配、trace 归因的机制内容而非仅术语定义） | 约900 |
| 理论术语（信念/证据/先验/止损/升级等） | CONTEXT.md:71-105 | J | keep | 1780 |
| 内代号速查表（A2-910B、S1/S2、EV 卡、格子、类视图…） | CONTEXT.md:107-124 | R | point-to-docs/glossary.yaml + 各权威处（该表自称"只解码"，但与 glossary.yaml 的 scope 机制平行存在两份代号登记，缩并为一处） | 2449 |
| 记账号不在此表，登记在 glossary.yaml | CONTEXT.md:125 | R | keep as 指路（正例：声明不抄且确实未抄） | 约160 |
| 机制术语去哪找：本表不定义机制 | CONTEXT.md:129-133 | J | keep（缩到一半；自我检讨叙述可删，留权威归属指路） | 约490 |

## 自相矛盾重复清单

1. **AGENTS.md:5 ↔ writing-norms.md §3**：CLAUDE.md:121 与 writing-norms 均声明"各面的写点见其 §3"，AGENTS.md 又把适用面清单（定位报告、trace 字段、面板文案…）整段抄了一份——声明了不抄却抄了。
2. **AGENTS.md:7 ↔ CLAUDE.md:123-125**：「回复口吻」是单点规范，AGENTS.md 摘抄成第二份常驻副本；CLAUDE.md:54 自己论证过"重复一遍只是双份常驻成本加漂移风险"。
3. **AGENTS.md:9**：同一内容的英文第二份，纯冗余。
4. **CLAUDE.md:101 ↔ CLAUDE.md:130**：受控实验 measure「一条命令+期望」在同文件内写了两遍（Eval 节与 Key constraints 各一），后者已标 CI-enforced。
5. **CLAUDE.md:52-54 ↔ CLAUDE.md:120**：「skill 名单不硬编码、由 _manifest.yaml 生成」两处各写一遍，且 :120 又把 CI 规则 prose 化。
6. **CONTEXT.md:51-57 ↔ CLAUDE.md:73/79-83/91**：severity 三档、compat 软匹配、trace 归因的机制语义在术语表整段复述；CONTEXT.md:129 自己批评过"术语表被当成机制注册表"，这三条正是残留。
7. **正例（合规，特别标注为对照）**：CLAUDE.md:133「提交前必跑…不在本文件抄」与 CONTEXT.md:125「记账号不在此表」均声明不抄且确实未抄。

## 小结

按字符数（不含共享标题约 1,000 字的杂项）：

| 类别 | CLAUDE.md | AGENTS.md | CONTEXT.md | 合计 | 占比 |
|---|---|---|---|---|---|
| R（复述/指路对象） | 9,635 | 854 | 3,709 | **14,198** | 42% |
| E（机械可判） | 6,268 | 0 | 0 | **6,268** | 18% |
| J（判断性保留候选） | 6,021 | 0 | 6,649 | **12,670** | 37% |

- 三文件常驻合计约 34,146 字；R+E 约 20,466 字（60%）理论上可删或转为检查/指路。
- E 中约 3,900 字已被现有 CI 强制（generated-guard、docs-index、skill-self-contained、holdout-integrity、--scan、受控实验门），其 prose 属"重复 CI"可直接删；其余约 2,300 字需新检查（PII 扫描、词表不重叠、同族文件、trace 步数、收工干净检查）。
- **CLAUDE.md 理论可删下限**：保留 J（6,021 字）+ 约 18 条指路行（每条约 60–100 字，约 1,500 字）+ 标题约 600 字 ≈ **8,100 字 ≈ 11–13 KB**（现状 22.3 KB），可缩约 **45%–50%**。
- CONTEXT.md 下限 ≈ 6,600 字 J + 指路 ≈ 7,000 字（现状 10.8 KB → 约 7 KB）；AGENTS.md 下限 = 1 行指路 ≈ 180 字（现状 883 B → 约 250 B）。
