# skills/ 与根指令及权威文档的重复审计

审计对象：`skills/` 下 16 个 skill 的 SKILL.md 与全部 `references/` 子文档（约 528KB / 40 个 md）。
权威出处：`CLAUDE.md`、`docs/spec/case-schema.md`、`docs/spec/writing-norms.md`（三份全文读过）；
`docs/mechanism/*` 按条目抽查。范围只限「skill 正文复述了权威处已有内容」的切片，不动 skill 独有流程规则。

判定口径：剪枝标准不是体量，而是「同一规则写在两处会漂移」。处置两种：
- **delete-refer-to-canonical**：近乎逐字的语义复述，且执行时读得到权威处（CLAUDE.md 每会话注入；spec 文件在该动作的写点上可读）——删复述、留一句指针。
- **inline-is-right**：该切片是动作发生的写点，且带权威处没有的执行细节；保留（部分注明「增量规则留下、语义句可简」）。

既有约定的合法内联不判为问题：`writing-norms.md` §6 规定 `skills/**` 自包含，报告 / trace / 词条 / 诊断对话输出四面在 skill 内内联完整共用条目是合规例外——`skills/diagnose/references/report-template.md` 的完整副本与 `diagnosis-trace.md:242-249` 的节选属此类，**不列入下表**（列入只会诱导误删）。

## 重复清单

| # | skill | 重复段落摘句（文件:行号） | 权威出处 | 处置建议 | 估重复字数 |
|---|---|---|---|---|---|
| 1 | diagnose | `skills/diagnose/SKILL.md:99-101`「`benign` → 直接给 fix…`data-loss-risk` → 不直接给 fix，输出"先停训练、保留现场、通知 owner"。高危 root cause 的正确动作是 halt 不是 patch」——整节与 CLAUDE.md 几乎逐字 | CLAUDE.md:79-83 | delete-refer-to-canonical：留节名与一句「语义见 CLAUDE.md『Severity gate』」，删三条枚举复述。CLAUDE.md 每会话注入，执行时必在手 | ~230 |
| 2 | diagnose | `skills/diagnose/SKILL.md:84`「compat 不符只降排序分数、不硬排除；没填的维度跳过」 | CLAUDE.md:73；case-schema §3.9 | inline-is-right：步骤 4 执行判据的一句，留 | ~35 |
| 3 | diagnose | `skills/diagnose/SKILL.md:92` 与 `:130`「连续失败 ≤2（只计 fix 未解决）…转人工，不试第三个。候选被排除不计入」——同文件内两写 | CLAUDE.md:134 | inline-is-right（写点），但同文件两处留一处、另一处指针；「候选被排除不计入」是 skill 独有增量，必须留 | ~160 |
| 4 | diagnose | `skills/diagnose/SKILL.md:110` shared_dir 锚主检出理由句（「从 worktree 干活也不会写进一个主检出看不到的地方」） | CLAUDE.md:107-110 | inline-is-right：命令与「全程以此为准」是执行写点 | ~110 |
| 5 | diagnose | `skills/diagnose/SKILL.md:117-122` user/agent 事件字段、evidence 四档、`updated_at` 刷新——与 references/diagnosis-trace.md 字段节重叠（后者是 CLAUDE.md:93 钦定的 schema 权威） | skills/diagnose/references/diagnosis-trace.md | inline-is-right：本节自限定「只放每步都要守的规则」，字段词表已指 diagnosis-trace；重叠在增量规则的措辞而非语义 | ~200 |
| 6 | diagnose | `skills/diagnose/references/steps/4-verify.md:12`「任一维不匹配 → 标 `version_mismatch`、排序分数临时下调，case 仍是候选（不硬排除）；没填的维度跳过」 | case-schema §3.9；CLAUDE.md:73 | inline-is-right：`version_mismatch` 标记是执行增量；「不硬排除」语义与权威同源但一句即完，可留 | ~120 |
| 7 | diagnose | `skills/diagnose/references/steps/4-verify.md:39`「条目是 `data-loss-risk` 时整单只输出停训练、保留现场、通知 owner」 | CLAUDE.md:81 | inline-is-right：related_entries 场景的输出规则，权威处无此交叉情形 | ~40 |
| 8 | diagnose | `skills/diagnose/references/steps/3-cases.md:7` 读侧视图字段序「`id / category / title / symptoms 首条 / sig / tok / compat / tags / score`」+ sig/tok 定义 | CLAUDE.md:42（Tier 2 行同一清单） | delete-refer-to-canonical：字段序与 sig/tok 定义与 CLAUDE.md 双写，改视图字段要同步两处；留操作（读哪份文件、回退条件），字段清单指 CLAUDE.md Tier 2 | ~180 |
| 9 | diagnose | `skills/diagnose/references/steps/3-cases.md:8` 排序论证「历史回放里 agent 的相关性判断把期望 case 放进 top-3 的比例（19/19）高于任何机械排序键…`rank_candidates.py`」 | CLAUDE.md:42（同论据同数字） | delete-refer-to-canonical：论证与数字双写必漂移；留「排序由你判断、score 只破平」执行句，数字论证指 CLAUDE.md | ~150 |
| 10 | diagnose | `skills/diagnose/references/steps/3-cases.md:11`「为什么不是 YAML…要多花四成 token」 | CLAUDE.md:42（同理由同数字） | delete-refer-to-canonical：设计论证不属执行写点 | ~110 |
| 11 | diagnose | `skills/diagnose/references/steps/3-cases.md:16-21` category 决定 quickly_check 形态（含具体阈值例） | CLAUDE.md:50 | inline-is-right：带 `loss>1e3`、`comm_ratio>0.4` 执行例，权威处无 | ~120 |
| 12 | diagnose | `skills/diagnose/references/steps/2-route.md:20-22`「命中前提是主证据在设备面…框架栈里出现设备错误码不换域」 | CLAUDE.md:47 | inline-is-right：路由执行判据，含 `EI0002` 具体例 | ~90 |
| 13 | diagnose | `skills/diagnose/references/steps/2-route.md:48-49` 分层好处论证「全库实测 57 条…72 条」 | CLAUDE.md:41、CLAUDE.md:50 | delete-refer-to-canonical：设计论证与数字不属执行写点 | ~110 |
| 14 | diagnose | `skills/diagnose/references/steps/2-route.md:56-59` `workload_type_source` 四档枚举、`branch` 去前缀理由、历史 trace 不改写 | skills/diagnose/references/diagnosis-trace.md:44-56（同 skill 内权威） | delete-refer-to-canonical：该行已写「四档词表与判定见 ../diagnosis-trace.md」，仍复述了枚举与前缀理由；同 skill 内互相指路零成本 | ~150 |
| 15 | diagnose | `skills/diagnose/references/steps/2-route.md:66`「负载类型未知 → 训练与推理都查，trace 写 `workload_type: unknown`」——与步骤 1 第三写 | CLAUDE.md:49；1-collect.md:73-74 | delete-refer-to-canonical：三写；2-route 留一句「判定与记录见步骤 1」 | ~60 |
| 16 | diagnose | `skills/diagnose/references/steps/1-collect.md:7`「你不访问任何环境。所有信息…由工程师从客户那提供」 | CLAUDE.md:117 | inline-is-right：执行前提一句，写点必须在场 | ~55 |
| 17 | diagnose | `skills/diagnose/references/steps/1-collect.md:65-79` 负载类型判定 ①材料写着 ②问一句 ③框架名对目录 ④不答都查 unknown ⑤证据反转 | CLAUDE.md:49（同四分支） | inline-is-right：写点且多出第⑤档与话术；CLAUDE.md 侧是摘要（瘦身在权威侧做，超本次范围，注明） | ~380 |
| 18 | diagnose | `skills/diagnose/references/steps/1-collect.md:110`「滑出 smart zone（~120K token 推理最锐利）」 | CLAUDE.md:135 | inline-is-right：裁剪规则的执行写点；120K 论据句与 CLAUDE.md 双写，可简为一句 | ~200 |
| 19 | diagnose | `skills/diagnose/references/steps/5-deep-dive.md:122` 源码缓存「按版本平铺在 `src-code/<org>/<repo>/<tag>/`（缓存根在主检出、跨 worktree 共读；各版本目录互不干扰…）」 | skills/diagnose/references/src-fetch.md:28；case-schema §3.5；CLAUDE.md:72 | delete-refer-to-canonical：三写；留「统一走 `src_fetch.py`，布局与并发语义见 src-fetch.md」 | ~130 |
| 20 | diagnose | `skills/diagnose/references/steps/5-deep-dive.md:127`「『不落库』= 源码不随仓库提交、也不写进知识库…只记 `source_ref` 代码指针」 | CLAUDE.md:72；case-schema §3.5 | delete-refer-to-canonical：定义句三写 | ~80 |
| 21 | diagnose | `skills/diagnose/references/steps/5-deep-dive.md:133` `source_ref: {repo, ref, file, line}` 形态与「`repo` 写 `org/repo`，要能在 `source-catalog.d/` 解析到」 | case-schema §3.5（同条件同措辞） | delete-refer-to-canonical：留「记 `source_ref`，形态与可解析性判据见 case-schema §3.5」 | ~90 |
| 22 | diagnose | `skills/diagnose/references/steps/attribution.md:7-11`「case 错改库 / 执行错改 skill…trace 是堵这个洞的唯一手段」 | CLAUDE.md:91 | inline-is-right：归因执行写点，具体 trace 判读法（:8-9）是独有增量 | ~110 |
| 23 | diagnose | `skills/diagnose/references/platform-dispatch.md:3-6,30` 整篇——「平台差异是字段级…`platforms` 键控的 diagnosis 分支…平台背景文档已废弃…无平台字段视为全平台通用」 | CLAUDE.md:87（逐点对应） | delete-refer-to-canonical：整篇复述 CLAUDE.md「Platform dispatch」条；只留「检测当前平台」命令（:24-28）与一句指针。file 仅 30 行，是最大的单文件可剪对象 | ~450 |
| 24 | resume-diagnosis | `skills/resume-diagnosis/SKILL.md:89-102`「恢复后的约束」九条：severity 闸门、软匹配、连续失败 ≤2、证据铁律、trace 边界……整节复述 diagnose 与 CLAUDE.md；:102 自认「权威定义仍在 diagnose」 | CLAUDE.md:79-83,73,134；diagnose/SKILL.md | delete-refer-to-canonical：自declared 易丢项清单，但每条都已是双写；留节名 + 一句「约束同 diagnose，完整定义见该 SKILL」+ 仅 resume 特有的两条（`harness_session` 不覆盖、`resume` 事件）内联 | ~600 |
| 25 | resume-diagnosis | `skills/resume-diagnosis/SKILL.md:58` shared_dir 解析与锚主检出 | CLAUDE.md:108 | inline-is-right：续接第一个动作的写点 | ~80 |
| 26 | to-postmortem | `skills/to-postmortem/SKILL.md:123` `source_ref` 形态「`repo` 写 `org/repo` 且要能在 `source-catalog.d/` 解析到；`ref` 用触发版本对应的 commit/tag」 | case-schema §3.5 | delete-refer-to-canonical：与 #21 同源，条件逐字同 | ~90 |
| 27 | to-postmortem | `skills/to-postmortem/SKILL.md:124` `source_session` 语义「来源 session 自己回报的 resolve 记 `self_resolved`、不计入 `resolved`…结算只能退回『计入 resolved』」 | case-schema §3.2 | delete-refer-to-canonical：语义已在 case-schema §3.2 全量给出（含缺省回退与保守取舍）；且与 knowledge-groom:326 三写 | ~140 |
| 28 | to-postmortem | `skills/to-postmortem/SKILL.md:119` `upstream` 锚点语义「有锚点的 case 才靠上游状态自动确认…它判断不了『现场是否解决』，那只有现场能给」 | case-schema §3.8（末句逐字同） | delete-refer-to-canonical：留「只写来源那个 issue、正文顺带提到的不算」这条 skill 独有增量，其余指 case-schema §3.8 | ~150 |
| 29 | to-postmortem | `skills/to-postmortem/SKILL.md:125` triage 路由同步整段——性质文件清单、`merge=union`、聚合由主干 job 重建、无 job 部署的两种纪律（旧纪律 / `--sync`） | CLAUDE.md:41（Tier 1 聚合规则）；CLAUDE.md:127（生成物归主干两种部署纪律） | delete-refer-to-canonical：保留「产出报告给路由症状建议 + `needs-review` 标记」这一动作，删部署纪律复述（~250 字）与聚合机制复述 | ~380 |
| 30 | to-postmortem | `skills/to-postmortem/SKILL.md:129` `verify_case_draft.py` 检查清单（必需字段、三枚举、regex 可编译） | case-schema §5 | inline-is-right：起草时的操作命令写点，枚举值是执行判据 | ~120 |
| 31 | to-postmortem | `skills/to-postmortem/SKILL.md:134` 脱敏操作（`Bearer`/`sk-`/内网 IP → `[REDACTED]`） | CLAUDE.md:71（脱敏约束） | inline-is-right：CLAUDE.md 只有约束，模式清单是写点独有 | ~80 |
| 32 | to-postmortem | `skills/to-postmortem/SKILL.md:143` inbox 锚主检出 + 相对路径后果句 | CLAUDE.md:108-109（规则 2、3） | inline-is-right：落盘动作写点；后果句可简为「规则见 CLAUDE.md worktree 约束 2/3」 | ~90 |
| 33 | issue-ingest | `skills/issue-ingest/SKILL.md:119` pre-triage 用读侧视图「一行一条 case；category 未定回退 `<ns>.list`；已知 namespace 时不读全库总表」+ 候选比对法——与 to-postmortem:120 几乎同文 | CLAUDE.md:42；to-postmortem/SKILL.md:120 | delete-refer-to-canonical：两 skill 双写同一操作描述；留「分诊方法与证据格式同 to-postmortem 步骤 3 的 novelty 一节」 | ~150 |
| 34 | knowledge-groom | `skills/knowledge-groom/SKILL.md:326` 结算规则段内「来源 session 自己回报的 resolve 计 `self_resolved`、不计入 `resolved`」及 S1/S2 不混算语义 | case-schema §3.2、§3.3、§3.4 | delete-refer-to-canonical：语义三写（case-schema、to-postmortem:124、此处）；留脚本操作（dry-run/`--apply`/幂等/`--audit`），语义句指 case-schema §3.2-3.4 | ~200 |
| 35 | knowledge-groom | `skills/knowledge-groom/SKILL.md:328` S2 结算语义段「S2 对照的是外部 ground truth…与现场的 resolve 计数分开、不混算」 | case-schema §3.4 | delete-refer-to-canonical：同 #34 | ~180 |
| 36 | knowledge-groom | `skills/knowledge-groom/SKILL.md:339`「它判断不了『现场是否解决』——那只有现场回报能给」 | case-schema §3.8（逐字同） | inline-is-right：一句告警，防误读，留 | ~30 |
| 37 | knowledge-groom | `skills/knowledge-groom/SKILL.md:364` 步骤 8 内生成物两种部署纪律「保留旧纪律（跑同一条命令，生成物随 PR 提交），或…`rebuild_generated.py --sync`」 | CLAUDE.md:127（同两选项同措辞结构） | delete-refer-to-canonical：与 CLAUDE.md、to-postmortem:125 三写；留「无重建 job 的部署按 CLAUDE.md『生成物归主干』条二选一」 | ~200 |
| 38 | knowledge-groom | `skills/knowledge-groom/SKILL.md:445` 高风险双签 + CODEOWNERS 占位句 | CLAUDE.md:128；docs/guide/git-workflow.md | inline-is-right：groom 批审的执行闸门；「`CODEOWNERS.example` 占位」句可删（CLAUDE.md 已有，且含过期风险） | ~120 |
| 39 | knowledge-groom | `skills/knowledge-groom/SKILL.md:50` 索引分片行「一行一条 case；category 未定回退 `<ns>.list`；不读全库总表」 | CLAUDE.md:42 | inline-is-right：groom 预分诊的退化路径操作 | ~80 |
| 40 | to-reference | `skills/to-reference/SKILL.md:11,197,213,235,237,256-257` 「PR review 即审核闸门——合入即生效 / 未合入的分支不进诊断上下文 / 无中间 draft 态」同一语义在文内出现 7 次 | CLAUDE.md:61 | delete-refer-to-canonical：权威语义一次 + 文内指针即可；7 处复述约 7×60 字，留「产出词条」一节的定义处，其余删 | ~420 |
| 41 | to-reference | `skills/to-reference/SKILL.md:53`「修订 active 内容 = 修改已生效知识 → `kb/high-risk` 双签」 | CLAUDE.md:61、CLAUDE.md:128 | inline-is-right：修订路径的执行闸门一句 | ~40 |
| 42 | reference-ingest | `skills/reference-ingest/SKILL.md:134`「append-don't-create / relate-don't-merge」 | CLAUDE.md:62 | inline-is-right：指名 to-reference 已声明「本 skill 不重复」，此为两句执行提醒 | ~50 |
| 43 | ask | `skills/ask/SKILL.md:72`「`compat` 不符只降置信度」 | case-schema §3.9 | inline-is-right：快答面的一句读数规则 | ~15 |
| 44 | 6-deliver | `skills/diagnose/references/steps/6-deliver.md:30`「一段不超过 3 句」 | writing-norms §1（经 CLAUDE.md:121）；writing-norms §3 诊断对话输出行 | inline-is-right：诊断对话输出属 writing-norms §6 的内联例外面，写点在 6-deliver | ~20 |
| 45 | 6-deliver | `skills/diagnose/references/steps/6-deliver.md:41`「版本匹配按软匹配规则（compat 不符只降排序分数）」 | case-schema §3.9 | inline-is-right：输出强度标注的一句 | ~30 |

未发现与权威文档重复的 skill：`doc-standards`（SKILL 与三个 references 明确声明「不内联 writing-norms，只指路」，`repo-anchors.md:48-60` 有边界表）、`doctor`、`eval-ingest`、`preload-panel`、`evolve-check`、`evolve-drive`、`self-evolve`、`skill-review`——这些只有对 worktree/主检出/脱敏的操作性引用，属写点用法，不构成规则复述。

## 小结

- **总重复字数（估算）**：约 **5400 字**（占 skills/ 全量约 52.9 万字的 ~1%；按上表 45 条累加）。
- **前 5 个最大重复源**：
  1. `skills/knowledge-groom/SKILL.md`（~780 字：#34/35/37/38 —— 结算与 S2 语义、生成物部署纪律三写）
  2. `skills/to-postmortem/SKILL.md`（~840 字：#26-29、31-32 —— case 字段语义复述 case-schema、triage/生成物纪律复述 CLAUDE.md）
  3. `skills/to-reference/SKILL.md`（~460 字：#40/41 —— 同一生命周期语义文内七写）
  4. `skills/resume-diagnosis/SKILL.md`（~680 字：#24/25 —— 「恢复后的约束」整节复述 diagnose）
  5. `skills/diagnose/references/`（~1700 字合计，最大单片是 platform-dispatch.md 全篇 ~450 字 #23，其余为 3-cases/2-route/5-deep-dive 对 CLAUDE.md Tier 2 与 case-schema 的论证与字段复述）
- **最值得动的三处**（漂移风险 × 收益）：① platform-dispatch.md 整篇对 CLAUDE.md:87 的逐点复述；② `self_resolved`/`validation_record` 语义在 case-schema §3.2-3.4、to-postmortem:124、knowledge-groom:326/328 的三写；③ 生成物归主干两种部署纪律在 CLAUDE.md:127、to-postmortem:125、knowledge-groom:364 的三写。
- **不需要动的**：report-template.md 的 writing-norms 完整副本与 diagnosis-trace.md:242-249 节选（writing-norms §6 钦定的合规内联，有同步义务条款）；doc-standards 全组（显式互指不互抄）。
