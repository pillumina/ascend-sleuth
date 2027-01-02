# ascend-sleuth 路线图

本文件只记录四类事情：仓库当前已经具备的能力、正在推进的主线、按条件解锁的后续事项，以及明确不做的事。一项工作是否启动由数据与事件决定，日期只供安排工作时参考。

条目数量与健康状态一律现算，正文不写容易过期的数字：`python3 scripts/index_counts.py` 查各命名空间的条目数，`python3 scripts/metrics_health.py --check` 查容量与反馈是否越界。统计方法见 [metrics.md](../guide/metrics.md)，机制设计见 [docs/mechanism/](../mechanism/)。判断依据出自 [design-principles.md](../spec/design-principles.md) 第八条（可观测先于改进）与第十一条（演进由数据触发）。

此前另有一份推广就绪度评估，主体停在早期快照，已由本文件、[机制状态总表](../mechanism/status.md) 与体检脚本取代，不再维护。

## 1 当前已经具备的能力

下表每一行都对照仓库现状核过，链接指向权威文件。表里不写条目数量，按开篇的两条命令现算。要判断能不能交付给第一个团队，这张表回答「机制有没有」；「数据够不够」看第 2 节，「下一步做什么」看第 2、3 节。

| 领域 | 已具备 |
|---|---|
| 知识与诊断 | 三层词法检索（按关键词与正则匹配，不取向量）。[triage-tree.yaml](../../triage-tree.yaml) 按关键词路由到命名空间；[knowledge/_index/](../../knowledge/_index/) 的读侧视图给候选；[postmortems/](../../postmortems/) 关键词兜底。不用向量的理由见 [ADR-0002](../adr/0002-retrieval-no-rag-lightweight-index.md)。先验知识层（诊断前备好的错误码、工具、故障模式等背景知识）在 [references/](../../references/)。框架见 [ADR-0008](../adr/0008-prior-knowledge-framework.md)。读入成本检查 `python3 scripts/index_read_cost.py` 现算每个索引格子的实读 token，见 [ADR-0004](../adr/0004-capacity-governance.md)。多域注册表 [domains.yaml](../../domains.yaml) 与可拆装的 [domain-packs/](../../domain-packs/) 承载硬件域。硬件域注册见 [ADR-0014](../adr/0014-hardware-domain-pack.md)。跨域消费见 [ADR-0015](../adr/0015-cross-domain-consumption.md) |
| 评测与能力基准 | 四层分工（回归、自演进判定池、能力基准、误差归因）见 [eval/README.md](../../eval/README.md) 3.1。四套能力基准包（考察完整系统比纯模型强多少的固定题集）在 [eval/bench/](../../eval/bench/)。命令行后端由隔离启动器强制断网与按题截断的知识库沙箱。运行协议见 [bench/README.md](../../eval/bench/README.md) 第 2 节。剥离与抽查规则见 [PROTOCOL.md](../../eval/bench/PROTOCOL.md) 第 2、9 节。离线现场包契约（真实故障材料脱敏后入包的五个部分与硬要求）见 [raw-case-bundle.md](../spec/raw-case-bundle.md)。防泄题靠脱敏扫描 `python3 scripts/sanitize_scan.py`、来源指纹（给每道题一个稳定编号，用来从被测知识库剥离本题）与题面剧透扫描 |
| 度量与可观测 | 条目使用按事件一行一条记录，知识整理时从本地全部诊断轨迹重算快照。见 [diagnosis-observability.md](../mechanism/diagnosis-observability.md) 3.3。快照不用游标，按部署一文件、整体覆盖。见 [ADR-0013](../adr/0013-field-metrics-reporting.md) 的 2027-01 修订。事件与周期两条通道的取舍见 [ADR-0011](../adr/0011-diagnosis-observability-data-plane.md)。一条案例的有效反馈不足 3 条时排序分停在冷启动先验（没有反馈时的默认分），见 [metrics.md](../guide/metrics.md)。现场读数（各部署上报的命中率、误诊率等聚合数字）经 `metrics/field.d/` 聚合进 `metrics/field.yaml`。容量与反馈体检 `python3 scripts/metrics_health.py --check`，越界判定用的数值在 [metrics/gates.yaml](../../metrics/gates.yaml) |
| 协作与治理 | 贡献指南见 [CONTRIBUTING.md](../../CONTRIBUTING.md)。已生效的 [.github/CODEOWNERS](../../.github/CODEOWNERS)（首批规则落到单一维护者）。分权写法见 [CODEOWNERS.example](../../CODEOWNERS.example)。五类精简 PR 模板在 [.github/PULL_REQUEST_TEMPLATE/](../../.github/PULL_REQUEST_TEMPLATE/)，正文风格由 `python3 scripts/verify_pr_body.py --strict-style` 检查。行文规范增量检查 `python3 scripts/check_writing_norms.py --base <ref> --strict` 接在 CI 的 `code-glossary` job，见 [kb-checks.yml](../../.github/workflows/kb-checks.yml) |

表里三个词的含义：

- 「索引格子」：命名空间与问题性质交叉切出的一份索引，是容量判定的单位。
- 「兜底视图」：问题性质没判出时要整读的那份索引，比单个格子大得多。
- 「读侧视图」：索引的一行一条形态，只放检索要用的字段，由 `python3 scripts/build_index.py` 生成。

容量越界的判定与治理顺序见 [ADR-0004](../adr/0004-capacity-governance.md)。

## 2 当前正在推进的主线

每条主线直连对应的 GitHub RFC 议题。议题里是设计论证，本节只写已经有什么、正在做什么、下一步做什么。四条主线按依赖并行，没有统一开始日期。

### 2.1 能力基准实测与可用性

四套能力基准包的分工与架构由三份议题定下：

- 总体设计（能力分层、三组对照、评测维度）：[#890](https://github.com/pillumina/ascend-sleuth/issues/890)
- 目标态架构（统一评分、对照校验、接入方式）：[#894](https://github.com/pillumina/ascend-sleuth/issues/894)
- 维护者体验、场景切片与分层自动化：[#922](https://github.com/pillumina/ascend-sleuth/issues/922)

- 已有：统一入口、评分器注册表与对照校验已合入主干。
- 在做：补齐三件基础设施。
  - 场景切片契约：把多包里的题按领域、组件栈、规模编成专项试卷，不改封存题包。
  - 确定性离线重评：评分器升级后读历史答卷重新计分，不重新调被测模型。
  - 最小套件运行器：让一次对照不必手敲多条长命令。
- 下一步：用更稳定的模型或更大题量跑出有区分度的对照基线。对照是纯模型、仅知识库、完整诊断三组同题，先用已知很弱的基线确认题目能被区分开，再读三组之间的差值。
- 下一步：补跑仅知识库对照组与鲁棒性评分器。剩下的实测都要付费调模型。

### 2.2 真实诊断样本回流与多轮现场基准

样本怎么从真实诊断回流进评测集，由议题 [#915](https://github.com/pillumina/ascend-sleuth/issues/915) 定。多轮受限现场的测试方法见 [#885](https://github.com/pillumina/ascend-sleuth/issues/885)。现有样本没有一条来自真实诊断轨迹，这是评测可信度的最大缺口。

- 已有：离线现场包规范与校验器入库。硬件域与训练域样板暂留空。
- 在做：按规范人工提炼首批推理域真实脱敏样板，攒够 10–30 条人工确认生效的样本。
- 攒够后启动三件事：
  - 多轮无截断抽取：样本抽取不再只读首轮、不再截断在 2400 字。
  - 翻案自动暂停：已结单的诊断被重开并推翻原结论时，由它派生的样本自动停用，待人工复核。
  - 多轮种子题基线：用真实样板给多轮现场基准起第一批题。

### 2.3 度量真实流量激活与容量治理

机制已备好，真实数据还没流进来。现场读数通道与容量体检都在跑，缺的是让真实诊断与用户回报流进 `metrics/field.yaml`。

- 已有：现场读数通道与容量体检都在跑。
- 在做：打通低摩擦的诊断打包与沉淀采集，让工程师不必在面板上多点一步就能把已结单的诊断送进采集通道。在途改动见 PR [#883](https://github.com/pillumina/ascend-sleuth/pull/883)。
- 下一步：治理 `python3 scripts/metrics_health.py --check` 当前报红的容量越界，重点是 `inference/vllm-ascend` 的兜底视图。
  动作顺序按 [ADR-0004](../adr/0004-capacity-governance.md)：先看行宽与字段，再看窄列视图两步法，最后才评估按硬件平台切分。

### 2.4 仓库治理与文档可读性

议题 [#929](https://github.com/pillumina/ascend-sleuth/issues/929) 定了贡献规范、去黑话治理与低注意力消耗的 PR 审阅方案。

- 已有：贡献指南、CODEOWNERS、精简 PR 模板与风格检查已合入主干。
- 在做：在 GitHub 后台开启 `main` 分支保护（强制评审与检查通过才能合入的规则）。前提是把自动重建生成物的 deploy key 加进绕过列表，让它继续直接回写主干，再用一个小 PR 实测。
- 下一步：按本文件把关后的文风标准，分批重构核心设计、指南与机制文档。

## 3 按条件解锁的后续事项

下列事项的设计已经想清，现在不做，触发条件到了才启动。条件从各事项的原始论证提炼成一句话，数值是假设的量化形态，每季度用实测复核。前五条看数据量是否到了，后两条看某个事件是否第一次发生。

- **硬件平台第二拆分轴**：现在的索引格子按框架与问题性质切分，届时再论证是否按硬件平台（如 910B、910C）切。
  - 触发条件：某个格子超过 100 条，按 [ADR-0004](../adr/0004-capacity-governance.md) 的格子计法，不按整个命名空间计。
  - 届时：写一份新 ADR，论证硬件平台轴与索引分片的取舍。
- **从轨迹错例自动演进路由规则**
  - 触发条件：可归因的真实诊断轨迹累计到 20 个，每个都同时记有命中的案例与路由到的分支；回放结果不计入。
  - 届时：从错例提炼 [triage-tree.yaml](../../triage-tree.yaml) 的修订建议，走 `kb/high-risk` 双签合入，修订后复测路由准确率并记进指标。
- **向量入库查重预分诊**
  - 触发条件：待审队列连续 4 周平均每周 ≥4 条，或被判为重复或变体的条目占比可观测地超过 50%。
  - 届时：按 [ADR-0002](../adr/0002-retrieval-no-rag-lightweight-index.md) 已锁定的设计直接实施，不重新论证。向量存 sidecar、本地余弦，不引入向量库。
- **远端团队授权采集与翻案同步**
  - 触发条件：首个多工程师团队要在内网集中采集诊断材料，先选 5–10 名志愿者试用。
  - 届时：按议题 [#871](https://github.com/pillumina/ascend-sleuth/issues/871) 实施工作机采集程序、内网接收服务与评测端接口。
- **可信自动升格与轨迹结构挖掘**
  - 触发条件：真实诊断轨迹累计到 100 个，第 2 节的主线完成 3 项以上，且指标趋势连续两个季度可解读。
  - 届时其一，自动升格：连续多次兄弟命中未误诊的新案例自动转正，进月度抽审。
  - 届时其二，轨迹结构挖掘：从轨迹里报告低判别力的快速检查、噪声路由分支与高耗时案例。
- **非单调版本兼容实测**
  - 触发条件：首个真实的非单调案例（某版本失效、下一版恢复）被知识整理处理。
  - 届时：跑通归档案例的复活检查全流程，结论记进 ADR。
- **定期容量重算**
  - 触发条件：仓库运行满 6 个月，或体检首次给出完整的过滤率与退休率数据。
  - 届时：用实测值重算 ADR-0002 的稳态规模，确认或修订不上向量检索的决策。

触发条件已到但没人接手的事项，留在本节并在季度校准时记一句原因，不悄悄改成进行中。

## 4 明确不做与维护约定

### 4.1 明确不做

三条不做各有核心理由与重评条件。重评条件命中前不进任何工作池，命中后重开对应 ADR，不绕开它。

- **不用向量库或 RAG 替代词法检索，不做跨组织联邦**。诊断的检索信号是错误签名与错误码，精确匹配已够用；仓库即数据库，知识变更可 diff 可回滚；零服务零依赖。重评条件是四条之一命中：单命名空间拆分后仍超 100 条且路由准确率持续下降、活跃命名空间逼近上下文预算、第三层语料超 5000 篇且兜底挽救率不足、出现真实的多组织联邦需求。论证见 [ADR-0002](../adr/0002-retrieval-no-rag-lightweight-index.md)。
- **不设计不采集面向个人的使用率或绩效 KPI**。理由两条：部署模式多样，内网私有沉淀、开源集中维护、个人 fork 并存，没有统一采集面；KPI 需要工程师身份，而知识层含客户数据、诊断轨迹只留本机，引入身份采集还会带来为 KPI 灌水的激励。重评条件：首个集中式多用户部署出现，或首个真实双人协作 PR 出现。
- **不合成评测单一总分，不引入重型第三方评测框架**。合成总分会让「根因对但引文编造」消失在平均里；第三方框架带来依赖与容器体系，本仓只用标准库加 PyYAML。论证见 [ADR-0016](../adr/0016-eval-dimensions-and-arms.md)。

### 4.2 维护约定

- **完成即移入或清理**。完成的事项移入第 1 节或直接清理，不再往行内叠补丁日记。
  一行只留最新一条状态；复测数值、多次触发一类的序列进 ADR 或指标文件。
- **新事项必须写清触发条件**。没有触发条件的事项不进第 3 节，先回议题把条件想清。
  理由是本文件只记现在有效的事，条件不清的事项到季度校准时会变成悬空项。
- **历史留给 ADR 与 RFC**。历史演变与被否决的论证留在 [docs/adr/](../adr/) 与对应 RFC 议题，本文件不搬运。
  读者要查「当初为什么这样选」时去那两处，不在这里翻行内补丁。
