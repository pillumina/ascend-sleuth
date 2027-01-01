# ascend-sleuth Roadmap

哪些工作现在能开始，哪些还缺数据，怎样判断已经完成？每项计划都列出启动条件和验收标准。

是否启动取决于指标和诊断记录提供的证据，日期只供安排工作时参考。统计方法见 [metrics.md](../guide/metrics.md)。机制细节见 [docs/mechanism/](../mechanism/)。依据见 [design-principles.md](../spec/design-principles.md) 第八、十一条。

阅读方式：五个维度回答"哪类改进"（架构 / 可演进性 / 可维护性 / 可观测性 / 流程合理性）。阶段视图回答"何时做"（落地阶段〔Phase〕0 → 1 → 2，由闸门衔接）。阶段语义速查回答"现在该做哪些"（闸门快照，季度刷新）。完成记录回答"已做到哪"（落地即登记）。事项 ID 稳定，供 groom 报告和 issue 引用。

## 1 目标与完成判据

闸门驱动的依据与 [ADR-0002](../adr/0002-retrieval-no-rag-lightweight-index.md) 的原则一致：升级由数据触发，而非由技术趋势触发。全部事项的立项依据与闸门设计派生自[设计原则](../spec/design-principles.md)第八、十一条。

### 1.1 阶段与出口条件

**Phase 0 · 冷启动（当前）**：目标是让所有机制吃进第一批真实知识。

事项：播种 10-30 条高频 case（或 wiki 批量导入进 inbox）、M1、O1 启动。

出口条件（全部满足）：
- [ ] 在库 case ≥20 条
- [ ] 完成 ≥1 轮真实 to-postmortem + knowledge-groom 全流程
- [ ] 分支保护与 CODEOWNERS 强制检查生效（M1）
- [ ] 指标双周节奏建立（O1）

> 现状注：① case 总数已远超 20 ✓（实时数现算：`python3 scripts/index_counts.py`）；② W36/37 多轮 issue-ingest → to-postmortem → groom 转正已跑通 ✓；④ 指标行 W35–W37 已按批回填（live / replay / 容量），双周节奏待更长观察窗确认；**剩余阻塞 = ③ M1（CODEOWNERS / 分支保护），依赖下方人事决策**——建议季度校准将出口判据收敛为「M1 + 人事决策落地」，避免已满足的数据项长期悬空。

**Phase 1 · v1.5 池**：各事项由自身闸门独立解锁，无统一开始时间。**开放中**：E1（事件）、E2（trace ≥20；检索层前置通道已启动：`.s2-replay/arena/e2-candidates.md`，EV-2026-019/020）、M2（fixture ≥5——golden 条数现算 `ls eval/golden/*.fixture.yaml \| wc -l`；与 arena golden 无回归共用 replay 工具链）、O2、A1、A4、M3、M4、O4、O5、P2，及 v1.5 登记行 O6、O7（此前漏列于池清单；闸门均已开——真实诊断与 live 指标期已积累）。**落地/完成即移出池**：M5（EV-2026-028，观察窗中）、E8、O8（首级）——见完成记录；A2 的 F1–F5 子流已落地，A2 整体转观察窗。

**Phase 2 · v2 池**：入口条件：trace ≥100 个 session，且 Phase 1 完成 ≥3 项，且指标趋势稳定（连续两个季度可解读）。事项：E4、E5、A3。

**推迟项**：E3（embedding 预分诊），闸门见事项表；落地设计已锁在 ADR-0002，届时直接实施不重新论证。

## 2 现状

### 2.1 现状基线（v1，已就绪）

> v1 基线是**冻结快照**（首批机制就绪清单，历史产物），不代表当前全量机制。references 先验层、元层 eval 台（arena）、交互型 replay（ixn）等 v1.5 机制见各维度表与完成记录。

| 维度 | 已就绪 |
|---|---|
| 架构 | 三层检索、生成索引 `_index.yaml`、triage-tree 路由、字段级平台分发、软版本匹配、双部署模式 |
| 可演进性 | 现场反馈闭环（`feedback_pending` 结构化捕获，现场解决计数写入条目使用记录）、intake 队列、三分类预分诊 |
| 可维护性 | groom 例行维护处理、git 门控（标签/CODEOWNERS/双签）、kb-checks CI、golden eval 框架 |
| 可观测性 | trace 词表、`trace_metrics.py`、`metrics/timeline.yaml` 数据、`docs/guide/metrics.md` 指标定义、容量表 |
| 流程 | severity 闸门、串联保护（两次未解决转人工）、日志裁剪、脱敏、随机审序 |

### 2.2 完成记录（事项落地登记）

落地/达成即从阶段池移出（维度表行保留并标状态）；本记录供 v2 入口「Phase 1 完成 ≥3 项」等计数引用。此前完成状态散在行内批注与本地 gitignore 的 `proposals/reviews/`（如 Q4-prep）——本记录使完成会计入库可审计；数据事实以 EV 卡 / commits / timeline 为准。

| 事项 | 落地内容 | 载体 / 日期 | 残余 / 观察窗 |
|---|---|---|---|
| A2 加载协议子流（F1–F5 + 读侧换形态） | 索引分片、行瘦身、category 分片 + 阶段二 top-2、行宽压缩；YAML 分片 → 一行一条的读侧视图（该格 23449 → 16442 tok）；容量线由条数改为读入 token | EV-2026-022/023/024/025/029/030/160/161/162，2026-09 | A2 整体未完成：拆分裁决转观察窗；阈值已按实测固化，见 A2 行与 ADR-0004 读侧一节 |
| M5 | groom token 治理落地（脚本先行 + 信号触发；~129K → 目标 <30K） | EV-2026-028，2026-09 | 真实 groom 单次 token 实测待首次真实 groom（观察窗：`.s2-replay/arena/groom-m5-pending.md`） |
| E8 | arena 元层台 + 端到端门控首跑 | EV-2026-013/014，2026-09-04 | test/selection 分离（按判定池＝未吸收样本的条数触发）；见 `docs/mechanism/evaluation.md` §3.7 |
| O8 首级 | interaction-replay harness v1 + 首批 staged n=10 出分进 timeline；见 O8 行数据 | EV-2026-012/016/017/018，2026-09-04 | 常态化：分数进趋势的样本门槛见 `docs/mechanism/interaction-replay.md` 3.6（样本集已冻结扩容，`held_out` 条数不再增长）；timeline 行分母/小样本标注待按 O1 补正 |
| A2 读入账 + 兜底视图接线 | `index_read_cost.py` 报"一次诊断的读入账"四分项（类视图 / 兜底视图判线；先验层 / 阶段二只量不判）；ns 兜底视图接上同一条容量线（`fallback_read_soft_tok` / `fallback_read_hard_tok`，现读数 24270 tok 超硬线） | EV-2026-163，2026-09-29 | 兜底视图的"窄列两步法"未做（下一杠杆）；先验层/阶段二的线待攒到期数（准入判据第三条） |
| L2 先验层消费点（背景） | 背景层解绑"候选命中"：时点提前到步骤 2 收尾、先于候选加载，命中与未命中两条路径都到（未命中路径可达先验 43 → 184 条）；`background` 与 `fix` 拆成两个 purpose；`reference_purposes` 进 live 快照 | EV-2026-164，2026-09-29 | 效果观察窗：`reference_purposes.background` 在未命中单上的占比（需下几期数据）；`ref_knowledge` 回链覆盖率 12/168 属沉淀侧债 |
| 评测能力基准与真实诊断回流（背景） | 四套能力基准题（`inference-v1`、`expert-qa-v1`、`pr-lookup-v1`、`field-scene-v1`）入库；离线现场包规范（RawCaseBundle v1）入库。题量与运行协议见 `eval/bench/README.md`；包契约见 `docs/spec/raw-case-bundle.md` | PR #792 / #898 / #928，2026-12–2027-01 | 四层归属与门禁清单见 `eval/README.md`；目标态待开放 RFC #890 / #915 / #922 定稿 |

> 计数口径：E8、O8 首级为自身闸门已达成的完成项；M5 落地但验收观察窗未闭合——严格口径当前计 2 项、含 M5 宽松计 3 项，是否计入 v2「Phase 1 完成 ≥3 项」由 owner 季度校准确认。

### 2.3 阶段语义速查（闸门快照）

> 阶段名只是**分组**，不裁决——**做不做由闸门数据定**。阶段列词表 = 时机 {Phase 0, v1.5, v2, 按闸门, 按事件, 常设, 推迟}；状态（已完成 / 首级达成 / 观察窗）不进阶段列，记行内与完成记录。下表是 **2026-09-04 闸门快照**（数据口径：`knowledge/_index.yaml` 头注 + `metrics/timeline.yaml` + traces/、eval/golden、postmortems/ 目录计数，读时取最新）。由常设检查点的季度校准用 metrics 复核后刷新；判断会过期，读时先看日期。

| 归属 | 事项 | 现在的判断 | 依据（闸门 vs 现状） |
|---|---|---|---|
| **现在就做**（闸门已开） | M1 CODEOWNERS 转正 + 分支保护 | 做（前提：人事决策落地） | Phase 0 唯一剩余出口阻塞（owner 人名 / 维护人未定） |
| | M2 fixture replay 半自动化 | 做并收尾登记 | 闸门已开：golden 条数现算 `ls eval/golden/*.fixture.yaml \| wc -l`，已 ≥5；replay 工具链与 arena golden 门已共用，缺首份改前/改后报告收尾 |
| | O5 容量趋势预测 | 做 | 闸门已开：容量线自 2026-W36 起长期有格子压线（现按读入 token 判，见 A2 行） |
| | O6 诊断报告 / O7 健康报表 | 做（或登记已交付形态） | 闸门已开：真实诊断与 live 指标期均已积累；交付状态待登记 |
| | O8 常态化（口径补正） | 做 | 首级已达成；timeline 行缺分母/小样本标注，常态 trend 未达；样本集已冻结扩容，趋势门槛见 `docs/mechanism/interaction-replay.md` 3.6 |
| | A2 拆分裁决（owner 定夺要不要按平台轴切） | 做 | 裁决悬空：容量线已按读入 token 统一（16442 / 8000 / 20000），平台轴是下一杠杆、未启用；**兜底视图已超硬线（24270 tok）**，动作序列已写明（行宽/字段 → 窄列两步法 → 平台轴） |
| | S1 反馈闭环（O3/E1/M3/Q4 自评共同前置） | 做 | 捕获 0/3——无反馈则现场反馈闭环与 2026-Q4 自评数据前提全部空转 |
| **等闸门**（数据/事件未到，暂不做） | A1 Tier3 frontmatter | 等 | postmortems 128 <300 |
| | E1 agent 自起草候选 case | 等 | 首次"Tier-2 未命中但最终解决"事件（未记录触发） |
| | E2 router 从 trace 错例演进 | 等 | trace 可归因 12 <20（前置 E2 通道候选已在跑） |
| | A4 / P3 / P4 / E6 / E7 | 等事件 | 各自事件闸门（非单调 case / fork / 紧急 / L2 rejected 簇 / 可复述成功模式） |
| | M3 fixture 自动生成 | 等 | 首个 resolved+feedback 确认 trace（反馈 0 卡死） |
| | M4 groom 报告留档规范 | 待确认 | 首轮真实 groom 是否已完成未验证 |
| | O2 指标按团队分账 / O4 eval 覆盖报告 | 等 | O2 需真两组分账；O4 挂 M2 收尾后 |
| | P2 双签核验自查单 | 等 | M1 完成后 |
| **v2 池**（入口未达，不做） | E4 trusted auto-promotion；E5 trace 结构挖掘；A3 第二拆分轴 | 不做 | A3 例外：格子按批式增速可能提前破 100，按格子口径持续监控。v2 入口：trace ≥100 + Phase 1 完成 ≥3（严格口径 2 项）+ 两季稳定 |
| **推迟项**（设计锁定，暂不做） | E3 embedding 预分诊 | 不做 | 闸门：inbox 周均 ≥4 持续 4 周；covered/variant >50%——inbox 现 0 |
| **待定**（理论预言，不做） | VPI 序提问 / 校准度量 / 先验超参显式化 / 多样性审计 / 参数治理 / PR 描述机器层生成（部分落地）；零执行评估（前置记录已落地，评估本体未落地，见 3.6）；评估池扩容（分流与运行期重判已落地，扩容未落地，见 3.6） | 不做 | 需先有使用检验（设计理论 §8 修订门槛） |
| **明确不做**（永久） | 向量检索 / RAG / ANN / 联邦协议 | 不做 | ADR-0002 触发条件未达前不进任何池 |
| | 使用 / 协作 / KPI 类观测指标 | 不设计不采集 | 触发条件（首个集中式多用户部署 / 首个真实双人协作 PR）未达 |

## 3 工作项

### 3.1 架构

本维度关注系统结构在规模与时间压力下是否持续成立。

| ID | 事项 | 需求 / 验收标准 | 入口闸门 | 阶段 |
|---|---|---|---|---|
| A1 | Tier 3 postmortem frontmatter 结构化 | `postmortems/**/*.md`；加 frontmatter（framework / category / platform / case-id / keywords）；诊断 Tier 3 检索先按字段过滤再 grep；to-postmortem 产出自动带 frontmatter；存量文件一次性补齐 | Tier 3 语料 >300 篇，或 tier3 检索频繁但挽救率指标偏低 | v1.5 |
| A2 | 格子容量治理（ADR-0004：category 子层；2026-09-29 起**按阶段一实读 token 判**，不按条数） | 被治理的量只有一个：**查一次问题要把命中格子读进来多少字**（现算 `scripts/index_read_cost.py`）。两条线在 `metrics/gates.yaml`：评估线 8000（到线→评估能否再省：先看行宽/字段）、硬线 20000（= 常驻指令面量级→强制处理，先瘦身再评估平台轴切分）。**条数已退出政策面**（`gates.yaml` / `build_index.py` / `index_counts.py` 里都不再有条数阈值），只作容量视图的显示值与增长观察。**当前读数**：`inference/vllm-ascend × interrupt` 16442 tok / 93 条（超评估线、未到硬线）——不拆，转观察窗。**下一杠杆（数据已备，未启用）**：平台轴切读集——实测 A5+未声明 38 行≈6.5K、310P 40 行≈7.0K、A3 54 行≈9.6K、A2 59 行≈10.3K；17 条固定回归样例里「输入提到的平台」与「case 声明平台」冲突 0 条；代价是 30/93 条未声明平台的 case 永远要读、且要动分片命名与读侧选片规则。**两条读取路径各判一条线（2026-09-29）**：类视图（category 已定）与 ns 兜底视图（category 未定才读）用同一套推导的 8000/20000；后者单列 dimension `capacity_fallback_read_tok`——此前它只存在于一句"更贵、要治得另立项"的注释里，等于不在任何线上。**当前读数**：兜底视图 `inference/vllm-ascend` 124 条 **24270 tok（超硬线 1.2 倍）**，动作是"先看行宽/字段，再看窄列视图两步法，最后才是平台轴切分"，未启用。**先验层与阶段二候选全文只量不判**（先验层看**检索残量**：平台 × 性质两刀切完剩多少行，现算；阶段二：单条中位 1432 tok、最贵 5 条合计 17999 tok）。它们的退化形态不是"读太多"（检索式读取，成本不随库线性涨），而是"翻不到"。准入判据第三条（已复发 ≥2 次）无证据：先有数。依据与实验见 EV-2026-160/161/163；容量复测历史见 EV-2026-006/022~025/029/030，此处不重复搬运。| 任一读入视图实读 token 超硬线（**含 ns 兜底视图，现已超线**）/ 检索质量恶化（候选溢出率 >20%） | 按闸门 |
| A3 | 第二拆分轴（硬件 platform）ADR | 格子拆分后仍超限时写**新 ADR（编号 0009+——ADR-0003 已被「平台可移植性（git 托管平台）」占用，勿复用号）**。论证**硬件平台**轴（A2-910B / A3-910C / A5-950…，与 ADR-0003 的 platform 术语区分）或索引分片的取舍。| 某 (framework×category) 格子 >100 条（vllm-ascend interrupt 增速见 `metrics/timeline.yaml` 的容量期，别引用本文的数字；**触发单位按 ADR-0004 格子口径计，非整 namespace**——vllm-ascend 整 ns 107 条已达字面 >100，勿误触发） | v2 |
| A4 | 非单调版本兼容实测 | 真实非单调 case（如 2.7 失效、2.8 恢复）出现时，groom 的 `_archive/` 复活检查跑通全流程。结论记录进 ADR | 首个真实非单调 case 被 groom 处理 | 按事件 |
| A5 | 容量推演重算 | 用实测过滤率、退休率、增速重算 ADR-0002 的稳态规模与容量结论；确认或修订"不上 RAG"决策及触发条件 | 第 6 个月，或 metrics 首次给出完整过滤/退休数据 | 常设 |

### 3.2 可演进性

本维度关注学习闭环是否随使用持续变准。

| ID | 事项 | 需求 / 验收标准 | 入口闸门 | 阶段 |
|---|---|---|---|---|
| E1 | agent 自起草候选 case | Tier-2 未命中但最终解决的 session，diagnose 产出含候选 case 的 postmortem 落 inbox（初始分数低）；groom 按正常三分类验证；采纳率进 metrics | 首次发生"Tier-2 未命中但最终解决" | v1.5 |
| E2 | router 从 trace 错例演进 | groom 从 trace 提取路由错例（`triage.routed` 集合 vs 命中 case 实际 namespace；**只收 token 在场而分支没接住的那一类**——`trace_metrics.py` 的 `triage_miss_classes` 分流，纯自由语言的语义路径不进池），产出 triage-tree 修订建议（diff 形式），走 `kb/high-risk` 双签合入；修订后用 `trace_metrics.py` 复测路由准确率并记入 metrics | trace ≥20 个可归因 session（`hit.case` 与 `triage.routed` 齐全；**计数口径 = 真实 diagnose trace，S2 replay result 不计入**。与 S2 池独立，防同池自我优化，见 mechanism/status.md 的「未建与空转」） | v1.5 |
| E3 | embedding intake 预分诊 | 按 ADR-0002 既定设计落地：`semantics.text_hash` + `model` 字段 + `.embeddings/` sidecar（人审文件 diff 保持干净）；embedding 经 API 生成、本地暴力余弦，**不引入向量库**；预分诊输出三分类 + 相似度证据，人审环节不变 | inbox 周均 ≥4 条持续 4 周，或 covered/variant 占比可观测地 >50% | 推迟项 |
| E4 | trusted auto-promotion | 近重复 + quickly_check 通过 + 连续 N 次兄弟命中未误诊的新 case 可自动升格；标 `auto_promoted: true`，进月度抽审 | v2 入口条件（见阶段视图） | v2 |
| E5 | trace 结构挖掘 | 从 trace 语料报告低判别力 quickly_check、噪声 triage 分支、高验证耗时 case，产出结构改进建议 | v2 入口条件 | v2 |
| E6 | proposal 影响视图（skill-impact 语义） | `ev_proposal.py --impact`：按组件聚合历史尝试（提案×验证结果×结局）；产卡前必查，防同组件重提被拒方案 | **已落地**：组件键优先取 `target_component`、缺省回退到卡文本指到的改动位置（面板同源归因）；实测输出「89 个组件 / 117 张卡、20 个被 ≥2 张卡改过、其中 1 个有结局分歧」，有分歧的组件会被标出 | 已完成 |
| E7 | 成功模式提取信号 | evolve-check T 表加成功向信号 T8：本轮某流程/组件多次成功且成功路径可复述（对照成功 vs 失败执行差在哪）；产 L2 卡固化成功模式（来源：WikiSkill maintainer 成败对照分析 §3.2.2/E.2；机制决议见 EV-2026-009） | 常态运行中首次出现可复述成功模式（无信号即止，不预设轮次） | 按闸门 |
| E8 | 元层 eval 台（arena，WikiSkill 式门控） | 从未沉淀 closed issue 池构建 selection（held-out）+ expected 标注；候选改动（triage/quickly_check/case）经 val 命中/路由严格提升门才收，否则回滚（`scripts/eval_arena.py --gate`；golden 无回归由 `scripts/replay_golden.py` 单独跑，要模型，不在 `--gate` 内）；影响记录 append（设计 docs/mechanism/evaluation.md；工具 `scripts/eval_arena.py`；决议 EV-2026-013）。test/selection 分离按判定池（未吸收样本）条数触发 | **工具已达成，数据不可复核**：门控规则与自检（`eval_arena.py --self-test`，CI job `arena-gate-rule`）在跑，判据层已接（含"对照池复用未轮换"）。但**声明"已达成"所依据的池与记录文件（`.s2-replay/arena/pool-val.yaml`、stats、impact.yaml）都不在检出里**——它们在 `.gitignore` 的本地运行件里。因此"selection 池 16 条 / baseline 6/16 / 门控 accept"这套读数**在干净克隆上无法复核**，判据层读数因此是"数据源缺失，本期未评估"。重评方式：**池已可从已跟踪数据重建**——`python3 scripts/eval_arena.py --build-pool`（从 S2 校准集派生），实测生成判定池 9 条 + 回归池 10 条。判定池里 8 条已有 replay result、1 条为非诊断样本，`--stats` 出分 route 2/2、命中 0/8、结论一致 5/6 | 工具已完成 · 基线已出一轮 |

### 3.3 可维护性

本维度关注例行维护的成本上界，目标始终低于一人每周一小时的量级。

| ID | 事项 | 需求 / 验收标准 | 入口闸门 | 阶段 |
|---|---|---|---|---|
| M1 | CODEOWNERS 转正 + 分支保护 | `CODEOWNERS.example` 复制为 `.github/CODEOWNERS` 填真实账号；main 开分支保护 + required review；验证一次强制检查生效（越权直推被拒） | owner 人名确定 | Phase 0 |
| M2 | fixture replay 半自动化 | 脚本以 replay 模式喂 `eval/golden/*.yaml` 给 /diagnose；比对 expected（top-3 命中断言，容忍 LLM 非确定性），产出改前/改后报告；报告随变更摘要交 owner | 真实 golden fixture ≥5 条 | v1.5 |
| M3 | fixture 自动生成 | `replay_trace.py --emit-fixtures` 从 resolved+feedback 确认的 trace 派生 fixture 候选（输入=user 原文，期望=实际命中）；groom 人确认入库；覆盖报告同步更新（见 O4）。断言分层：未确认 trace 只做弱断言回归，不作正确性基准 | 首个 resolved+feedback 确认的 trace | v1.5 |
| M4 | groom 报告留档规范 | 每周 groom-report issue 固定模板：变更摘要 / 高风险项 / 容量表 / 标红项；季度回顾可直接回溯 | 首轮真实 groom 完成后固化模板 | v1.5 |
| M5 | groom token 预算（结构性减负） | 现状 groom 每次全量扫 knowledge（~47K）与 references（~82K）；随库线性涨，职责重、token 大（实测核算）。修法：①确定性环节脚本化（引用校验/值重复/算分/容量统计由脚本算完，agent 只读 diff 摘要，不读全量）；②按信号触发（R3/R8 可选建议不全量默认扫）；③references 维护按触发而非每轮全跑。验收：groom 单次 token 降至可读摘要量级（目标 <30K），且功能不缺失。**落地：groom SKILL「成本预算与脚本先行」+ 信号触发（R3/references 维护按需）；算分本身已由 `scripts/score_entries.py` 一次算完全库，决议 EV-2026-028** | 实测单次 groom >150K token，或库规模到 60 case | v1.5 |

### 3.4 可观测性

本维度关注每个机制是否可评估、每个升级决策是否有数据依据。其中多数为常态化动作，没有完成态。

| ID | 事项 | 需求 / 验收标准 | 入口闸门 | 阶段 |
|---|---|---|---|---|
| O1 | 指标常态化 | 每两周 `trace_metrics.py` 输出经人复核 append `metrics/timeline.yaml`（数据）；所有比例必须带分母；小样本（分母 <10）显式标注 | Phase 0 出口后即常态 | 常设 |
| O2 | 指标按团队分账 | state 文件记 workload（training/inference）；`trace_metrics.py` 按组输出命中率与误诊率，两组各自复盘 | 首次真实使用后的小改动 | v1.5 |
| O3 | 反馈捕获率监测 | feedback 捕获率（回报 session / 给出 fix 的 session）进 metrics；连续两期 <50% 触发流程检查（追问话术、nag 时机）。**现状（2026-09-04）**：W35-live1 与 W36-live2 捕获均 0/3（0%，全部 pending 未回报）——贴近触发线；两期同日回填，是否算「连续两期」待定口径（回填期不算则未触发）；一旦触发，流程检查须留下记录（本行无触发记录 = 按回填期口径未触发）。S1 反馈 =0 同步影响现场反馈闭环与 2026-Q4 自评「S1 反馈 >0」数据前提 | O1 常态化后 | 常设 |
| O4 | eval 覆盖报告 | groom 每轮输出覆盖矩阵：有 case 的 `(namespace × category × platform)` 格子 vs 有 fixture 的格子；缺口列表（"inference/sglang 0 条"、"precision 类偏弱"） | M2 完成后并入 groom | v1.5 |
| O5 | 容量趋势预测 | 容量表增加近 4 周增速与"预计达 80% 日期"，拆分预告由数据给出而非事后发现 | A2 首次触发前后 | v1.5 |
| O6 | 诊断报告（trace 派生视图） | diagnose 收尾渲染人读报告：症状→路由→候选→验证→根因→fix 的推理叙事；证据回溯（每判断指回 trace step）+ 强度标注（已验证/推测/未知）。trace 为唯一数据源、零数据模型改动；默认本地留档，分享前脱敏；1-2 分钟读完（证据链折叠可展开）。质量基准见历史讨论 | 首次真实诊断后 | v1.5 |
| O7 | 健康报表（groom R10 标准产出） | groom 产出自包含 HTML 数据报表（离线生成，`health_report.py` 脚本 + 必要时 agent 美化样式，数据不变）；①知识库结构视图（容量/覆盖/缺口，git 数据，本地=中心一致；知识结构图可用 archify）②系统运作视图（命中/误诊/趋势，traces 汇总，头部诚实标注〔中心全量 N sessions〕或〔本地视角 M sessions〕）。**只读聚合数据**（timeline.yaml + _index 头注 + trace_metrics/replay 脚本输出），不读 case 全文（token 预算，呼应 M5）。**职责划分**：本地 groom 也产（个人视角），中心 owner groom 产全量，同一指令、数据范围不同，如实标注。服务"改进知识库/改进系统流程"的决策（原则八决策端） | 任一 live 指标期积累后 | v1.5 |
| O8 | 交互型 replay 评测（interaction-replay） | 分期披露脚本驱动 diagnose 交互；按"追问召回 + 决定性字段在链 + 过早结论"评分（机制决议 EV-2026-012；设计 docs/mechanism/interaction-replay.md；工具 `scripts/interaction_replay.py`）。落地形态分两级：harness v1（prepare/score/aggregate + 样本库筛选制入库）→ 常态化（评分阈值固化、交互面分数进 timeline，须分母标注）。**归因型 replay（PR 引用为 gold）为兄弟维度，蓝图**。| **首级已达成（2026-09-04）**：harness v1（EV-2026-012/016/017）；首批 staged n=10（held_out 8 + self 2）；出分并经人复核进 timeline（2026-W37 行，EV-2026-018）。残余：样本集已冻结扩容，`held_out` 条数不再增长，进趋势的样本门槛不再随扩容到达（见 `docs/mechanism/interaction-replay.md` 3.6）；该 timeline 行 heldout 0.975 / self 1.0 为裸比例缺分母。held_out n=8 属小样本未标注——未满足本行「带分母」前提，按 O1 补正后视为常态化首行 | v1.5 · 首级达成 |

### 3.5 流程合理性

本维度关注人工环节的成本：每个动作应当足够轻，轻到不会被跳过。

| ID | 事项 | 需求 / 验收标准 | 入口闸门 | 阶段 |
|---|---|---|---|---|
| P2 | 双签核验自查单 | `kb/high-risk` PR 模板带核验清单（两组各至少一人批），merge 前勾选；groom-report 汇总本期高风险项及签署情况 | M1 完成后 | v1.5 |
| P3 | fork 模式同步演练 | 首个团队 fork 时 dry-run 上游同步：方法论目录 merge 无冲突、知识目录零触碰，产出简短记录 | 首个 fork 发生 | 按事件 |
| P4 | 紧急路径实测复盘 | 首个真实紧急 session 走完 stabilize 路径后，复盘 stabilize ↔ 深度排查的切换点是否清晰；必要时修订 SKILL.md 紧急节 | 首个真实紧急事件 | 按事件 |

> **P1 已移除**：原"data-loss-risk 通知链路落地"是过度设计。诊断系统只输出建议（severity 三档 + halt 语义），**不接管通知行为**（对接 on-call/IM 是把诊断工具扩张成事故响应系统）。severity 三档（benign / service-affecting / data-loss-risk）是输出策略（SKILL.md 一行），保留；"通知 owner"是给工程师的一句话建议，不是系统链路。

### 3.6 待定（理论预言、未达立项条件）

由 [设计理论](../spec/design-theory.md) §8 生成的设计标准（依设计原则修订门槛，需先有使用检验）：

- **VPI 序提问**：信息不全时按期望信息价值/成本比排序提问
- **校准度量**：现场解决计数的 reliability 式校准指标进 metrics（评的是「由记录计数算出的排序分数与实际解决率对不对得上」）
- **先验超参显式化**：investigation_quality → 初始 score 作为 Beta 超参管理
- **多样性审计**：triage/quickly_check 判别力对照症状空间的定期审计
- **零执行评估**：前置记录已落地，评估本体未落地，见 [ADR-0009](../adr/0009-counterfactual-replay-exploration-policy.md)。策略里可重算的部分（同时展开几个候选、命名空间顺序、并行分组和停止点）用历史树离线打分，不重跑执行，现任策略进候选集。**已落地**：trace 侧三项记录（顶层 `stop_reason`、事件的 `parallel_group` 与 `considered_candidates`）与它们的读数、字段违规报出（卡 EV-2026-168）。**未落地**：离线打分本体。本机 `traces/` 只有 3 条、反馈捕获为 0，历史树的规模还不足以支撑离线打分。闸门：任一部署机 `traces/` 达到 30 条且反馈捕获率大于 0（本机现状不满足，不立项；30 条是估计值，接受实测重校）
- **评估池扩容**（分流与运行期重判已落地，扩容仍未落地）：`--build-pool` 已按 case 实名把答案已进知识库的样本拆进回归池（`role: regression`），`--gate` 按 `role` 字段直接拒绝（卡 EV-2026-167）；判定池文件另记逐行吸收状态指纹 `absorption_rev`；`--stats` 每次重算并把结论写进 stats、`--gate` 在判定时刻按记下的逐行样本 id 再算一遍。对不上就拒绝出结论、退出码 3、不写记录（卡 EV-2026-169）——池已变旧却照常出结论这条路径已经关闭（`--stats` 与 `--gate` 之间的窗口也关上了：判定时刻重算，不用那份可能过期的记录）。剩下的扩容是新增样本，但顺序要先摆正：判定线（配对检验 `P(Bin(b+c, 0.5) ≥ b) ≤ α_eff`，b = candidate 独家命中、c = baseline 独家命中；命中率或路由率点估计上升、且无回归才判 `accept`；反向翻转只把 `b+c` 顶大、不自动否决；k = 0 时 c = 0 只要 b = 4 达线）对 10 条池并没有原理上的不可达，当时真正卡住的是**基线重放一次都没跑过**——池里没有逐条向量，配对检验没有输入。这一半已落地（2026-10）：判定池 9 条里 8 条已重放，逐条向量齐了（读数见 `docs/mechanism/evaluation.md` §3.7）。扩容解决的是另外两件事：可翻转样本少、点估计靠单条样本；以及同一份池每判一次门槛更严（α_eff = α/(k+1)，且翻过的题不能翻第二次）。选样那一侧也已收紧成机械判据（卡 EV-2026-173：流程/文档类前缀硬拒、弱信号默认不收但可 `--include-weak` 取）。闸门：按「这套判定要支撑几次判定」换算新增样本条数（见 `docs/mechanism/evolution-mechanism.md` §8 已知缺口第 4 条）
- **参数治理**：设计常数（串联保护 n=2、批审 30 秒上限、每 ns 30 条 cap）按理论 §7 的限定属参数估计；纳入 metrics 实测复核，数据足够时重校（n=2 可由误诊级联率复核，30 秒由批审实际耗时复核）
- **PR 描述机器层生成**（**部分落地**）：to-postmortem / groom 直接产出符合 `.github/PULL_REQUEST_TEMPLATE/` 的 PR body 草稿；预分诊、证据、CI 链接、置信变化由系统数据自动填充，人只补脱敏自查与动机）。**已落地**：5 模板加"Agent 预核意见（可选）"区块、`pr-template` CI 校验模板结构与关键区块（不拦 agent 意见缺失，内网/手动链路体验约束）。**剩余**：各 skill 产出时自动填充预分诊/证据/条目使用计数的完整 body 草稿。闸门：E1 落地后或团队 PR 量周均 ≥3

### 3.7 工程预备项

由首次真实数据评估产出的工程项，按收益排序；来源 eval-reports/0001（git 历史可查）：

- **triage 词边界匹配**：`hang`⊂`changed`、`inf`⊂`INFO` 等子串误配浪费候选预算，修复为 `\b` 词边界，低成本高收益
- **错误码型症状入库**：107030 等错误码型无分支命中，靠优雅退化兜底（**机制那一半已随"路由先分侧再分性质"就位**：性质词表训推共用，错误码型词写进对应性质一次即两侧同时生效；**这几个码本身仍未被任何分支接住**——词的缺口照旧要按证据补）
- **fallback regex 收紧**：related-issue 提及、启动命令词、通用 token 三类候选污染源
- **回放 harness 的 metric-form 分支**：performance 类 metric 断言需数值提取比对，regex 回放测不了
- **variant 签名追加进主 case fallback**：防签名微变（交叉回放改进项）

由设计理论 §10（选型与规模推演）生成的工程预备项，带触发闸门：

- **索引分片**：`_index.yaml` 拆为每命名空间一个（单文件在 ~60 个命名空间时逼近上下文预算）。闸门：活跃命名空间 ≥40，或优雅退化触发频率连续两月上升
- **分层 triage**：两级路由（category → framework），路由容量 30×30。闸门：单级分支触及 30 上限且路由准确率开始下降（配合 E2 错例数据）
- **动态闸门收紧**：成熟区域（区域命中率持续高）的软匹配收紧为区间内匹配。闸门：metrics 首次产出按区域的命中率分布（依赖 O2 分账）

## 4 顺序与理由

- 阶段名只是**分组**，不裁决——**做不做由闸门数据定**。阶段列词表 = 时机 {Phase 0, v1.5, v2, 按闸门, 按事件, 常设, 推迟}；状态（已完成 / 首级达成 / 观察窗）不进阶段列，记行内与完成记录。
- 各事项由自身闸门独立解锁，无统一开始时间。Phase 1 建议顺序：先 E1/M2（学习与安全网），后 A2（统一口径复测后再拆）。
- Phase 2 入口：trace ≥100 + Phase 1 完成 ≥3 + 两季趋势稳定。严格口径下 Phase 1 已完成项数见 [2.2 完成记录](#22-完成记录事项落地登记)。
- 推迟项（E3）的落地设计已锁在 ADR-0002，届时直接实施、不重新论证。

## 5 明确不做

向量检索 / RAG 基础设施、ANN 索引、跨组织联邦协议；论证与重评触发条件见 [ADR-0002](../adr/0002-retrieval-no-rag-lightweight-index.md)。触发条件命中前不进任何阶段池。

### 5.1 使用 / 协作 / KPI 类观测指标（不设计、不采集）

讨论结论（指标消费方三问 + 部署模式约束）：

- **部署模式多样，无统一采集面**：可能同时存在"内网私有沉淀 + GitHub 开源消费"（内网案例拿不出仓，只在内部 git 平台沉淀）、"全开源集中维护"（问题全从 issue 来）；"个人 fork 私有沉淀不协作"。跨形态的 KPI 统计无统一数据源，设计必为过度工程
- **身份维度与体系隐私约束冲突**：支撑 KPI 需工程师 ID，但知识层含客户数据、诊断 trace 本地 gitignored；引入身份采集引入灌水激励（为 KPI 沉淀低质内容），违背知识质量原则
- **沉淀环观测（产出数/采纳率，不按人）**：机制上有价值（to-postmortem/to-reference 产出无观测是当前盲区），但受部署模式影响（fork 式产出不进主仓）；若集中式部署成为主流，可复用 groom 三分类结果（new/variant/covered 分布）记入 metrics。**触发条件：首个集中式多用户部署出现**
- **协作指标（PR review 时长/驳回率/双签执行度）**：场景未发生（当前单人协作）；**触发条件：首个真实双人协作 PR 或 fork 出现时**再评估，与 rollout-assessment 重估条件对齐
- **agent 协作观测**：唯一已预留点是 triage_semantic trace（E2 数据源）；未来 agent 协作的可归因性（agent_id 维度）**在 trace schema 变更时顺带加可选字段即可，不单独设计**

### 5.2 不再做

（暂无）

## 6 风险与触发条件

### 6.1 常设检查点

| 频率 | 动作 | 载体 |
|---|---|---|
| 每周 | 容量表 + inbox 标红 + groom-report | groom 变更摘要 / issue |
| 每两周 | trace → 指标，人复核追加 | `trace_metrics.py` → `metrics/timeline.yaml` |
| 每月 | `needs-structurer-review` 超 14 天提醒；inbox >2 周催办 | groom-report |
| 第 6 个月 | 容量推演重算（A5） | ADR-0002 修订或确认 |
| 持续 | ADR-0002 三条重评触发条件监控（namespace >100 且路由劣化 / Tier 3 >5K 篇且挽救率不足 / 真联邦出现） | metrics + groom |
| 季度 | 用 metrics 校准本 roadmap 的闸门数值；回顾"三层架构是否真的在变好用" | 本文件 + `metrics/timeline.yaml` |
| 季度 | **L3 自演进季度自评**：mechanism/operations.md 3.3 的季度自评一行；（信号质量、授权、产出、腐化、参数、流程）→ 结论落参数或结构提案 | `proposals/reviews/<YYYY-Qn>.md`（首次真实自评：2026-Q4，数据前提 = ≥1 季度运行 + S1 反馈 >0；2026-Q3 已做 dry-run 预演） |

### 6.2 待定的人事决策（阻塞 Phase 0 出口）

1. 部署模式确认：集中式 or 框架式 fork（机制已兼容两者，确认后 P3 才有演练对象）
2. 领域 owner 人名（每 namespace 一人，groom 批审收件人）
3. 体系维护人（高风险变更第二签）

### 6.3 本 roadmap 自身的演化

- 新增事项必须带：所属维度、需求/验收标准、入口闸门；无闸门的事项默认进"待定"而非阶段池
- 废弃事项移入下方"不再做"并留一行理由，不删除记录
- 落地/完成事项：行不删除（完成 ≠ 废弃，决策链保留）；状态记行内 + "完成记录"，并移出阶段池
- 阶段列只放时机词表 {Phase 0, v1.5, v2, 按闸门, 按事件, 常设, 推迟}；状态（已完成 / 首级达成 / 观察窗）不进阶段列（见阶段语义速查）
- 行内状态只留最新一条 + 日期；历史序列（复测数值 / 多次触发 / 数字流水）进 EV 卡或 metrics——单格 >800 字符即触发外移（A2 教训）
- 状态源分工：维度表行 = 定义 + 最新状态（变更落地时同步）；完成记录 = 落地登记（落地时写）；阶段语义速查 = 闸门快照（季度校准刷新）；事实源 = EV 卡 / commits / metrics，行文不重复搬运
- 样式约定：事项 ID 与提案卡（EV）号用粗体，脚本与文件路径用反引号——全文统一
- 闸门数值每季度用 metrics 复核，数值是假设的量化形态，同样服从数据修正
