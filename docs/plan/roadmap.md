# ascend-sleuth 路线图

这份路线图只回答四个问题：仓库目前已经具备哪些能力、团队正在推进哪几条主线、哪些工作要等条件满足后再启动，以及哪些方向明确不做。所有后续工作都以实测数据和真实事件作为启动依据，不按日历硬排工期。

为了避免正文里的数字很快过期，条目数量与健康状态一律现场计算：运行 `python3 scripts/index_counts.py` 查看各命名空间的条目分布，运行 `python3 scripts/metrics_health.py --check` 检查容量与反馈是否越界。指标口径见 [metrics.md](../guide/metrics.md)；机制设计见 [docs/mechanism/](../mechanism/)；这些约束派生自 [design-principles.md](../spec/design-principles.md) 的第八条与第十一条。

早期曾维护过一份推广就绪度评估，内容停留在初期快照，现已由本路线图、[机制状态总表](../mechanism/status.md) 和体检脚本共同取代并移除。

## 1 当前已经具备的能力

下表概括主干已经落地的核心基础设施，具体条目数请按开篇命令现算。如果你想评估能否向首个业务团队交付，本节回答「机制是否齐备」，第 2 节回答「真实数据还差什么」，第 3 节回答「后续按什么条件扩展」。

| 领域 | 已落地能力与权威入口 |
|---|---|
| 知识与诊断 | 三层词法检索：由 [triage-tree.yaml](../../triage-tree.yaml) 路由命名空间；经 [knowledge/_index/](../../knowledge/_index/) 读侧视图筛选候选，未命中时由 [postmortems/](../../postmortems/) 兜底；架构取舍见 [ADR-0002](../adr/0002-retrieval-no-rag-lightweight-index.md)。配套背景知识沉淀在 [references/](../../references/)，设计见 [ADR-0008](../adr/0008-prior-knowledge-framework.md)；通过 `python3 scripts/index_read_cost.py` 现算索引读入成本（[ADR-0004](../adr/0004-capacity-governance.md)）；硬件等扩展域由 [domains.yaml](../../domains.yaml) 与 [domain-packs/](../../domain-packs/) 承载；见 [ADR-0014](../adr/0014-hardware-domain-pack.md)；跨域消费见 [ADR-0015](../adr/0015-cross-domain-consumption.md)。 |
| 评测与能力基准 | 评测按回归、自演进判定池、能力基准与误差归因四层分工，见 [eval/README.md](../../eval/README.md) 第 3.1 节；四套能力基准包存放在 [eval/bench/](../../eval/bench/)。命令行后端由隔离启动器执行断网控制并按题构造截断后的知识库沙箱；协议见 [bench/README.md](../../eval/bench/README.md) 第 2 节；剥离与抽查见 [PROTOCOL.md](../../eval/bench/PROTOCOL.md) 第 2、9 节；离线现场包契约见 [raw-case-bundle.md](../spec/raw-case-bundle.md)，防泄题依赖 `python3 scripts/sanitize_scan.py`、来源指纹剥离与题面剧透扫描。 |
| 度量与可观测 | 观测与知识库解耦，条目使用记录在知识整理时从本机全部轨迹无游标全量重算并按部署独立覆盖；见 [diagnosis-observability.md](../mechanism/diagnosis-observability.md)；修订说明见 [ADR-0013](../adr/0013-field-metrics-reporting.md) 的 2027-01 修订；分层取舍见 [ADR-0011](../adr/0011-diagnosis-observability-data-plane.md)。有效反馈不足 3 条时排序分保持冷启动先验，口径见 [metrics.md](../guide/metrics.md)；跨部署现场读数经 `metrics/field.d/` 汇总至 `metrics/field.yaml`，容量与健康检查由 `python3 scripts/metrics_health.py --check` 对照 [metrics/gates.yaml](../../metrics/gates.yaml) 执行。 |
| 协作与治理 | 贡献规范见 [CONTRIBUTING.md](../../CONTRIBUTING.md)；[.github/CODEOWNERS](../../.github/CODEOWNERS) 已生效（初期统一归属单一维护者）；分权示例保留在 [CODEOWNERS.example](../../CODEOWNERS.example)。五类精简 PR 模板位于 [.github/PULL_REQUEST_TEMPLATE/](../../.github/PULL_REQUEST_TEMPLATE/)，由 `python3 scripts/verify_pr_body.py --strict-style` 校验正文与标题风格；行文规范增量检查 `python3 scripts/check_writing_norms.py --base <ref> --strict` 已接入 [kb-checks.yml](../../.github/workflows/kb-checks.yml) 的 `code-glossary` 任务。 |

文中涉及三个检索概念，简要说明如下：

- **索引格子**：按「命名空间 × 问题类别」切分出的独立索引文件，也是容量治理的基本判定单位。
- **兜底视图**：当路由未能判定具体问题类别时必须整体读取的命名空间级索引，体积通常远大于单个格子。
- **读侧视图**：由 `python3 scripts/build_index.py` 生成的紧凑单行索引，只保留检索所需字段，用于控制上下文开销。

容量越界的判定顺序与治理手段见 [ADR-0004](../adr/0004-capacity-governance.md)。

## 2 当前正在推进的主线

四条主线按各自依赖并行推进，没有统一的起止日期。完整的设计论证留在对应的 GitHub RFC 议题中，本节只记录当前进度与下一步动作。

### 2.1 能力基准实测与可用性

能力基准的分层设计、统一评分架构与维护者体验分别由 [#890](https://github.com/pillumina/ascend-sleuth/issues/890)、[#894](https://github.com/pillumina/ascend-sleuth/issues/894) 与 [#922](https://github.com/pillumina/ascend-sleuth/issues/922) 定义。

- **已完成**：统一运行入口、评分器注册表与对照校验已合入主干；场景切片契约见 [#953](https://github.com/pillumina/ascend-sleuth/pull/953)；确定性离线重评见 [#955](https://github.com/pillumina/ascend-sleuth/pull/955)；评分器升级后已可直接重评历史答卷，无需重复调用被测模型。
- **正在进行**：补齐最小套件运行器，让维护者用一条命令就能编排跨题包的专项对照，不必手工拼接多条长命令。
- **下一步**：选用输出更稳定的模型或扩大样本量，跑出具备统计区分度的三组对照基线（纯模型、仅知识库、完整诊断）；先用已知偏弱的基线验证题目能拉开差距，再补跑仅知识库对照组与鲁棒性评分器。

### 2.2 真实诊断样本回流与多轮现场基准

真实诊断材料如何脱敏回流进评测集见 [#915](https://github.com/pillumina/ascend-sleuth/issues/915)；多轮受限现场的评测方法见 [#885](https://github.com/pillumina/ascend-sleuth/issues/885)。目前评测集中尚无一条来自真实生产诊断轨迹的样本，这是整个评测体系可信度最大的缺口。

- **已完成**：离线现场包规范与校验器已合入主干；硬件域与训练域的样板槽位暂保持留空，先集中跑通推理域全流程。
- **正在进行**：按规范手工提炼首批推理域真实脱敏样板，目标是积累 10 到 30 条经过人工复核确认生效的样本。
- **达标后启动**：攒够首批样板后依次落地三件事：支持多轮且不截断在 2400 字的样本抽取、当已结单诊断重开并推翻原结论时自动暂停衍生样本待人工复核，以及基于真实样板建立多轮现场基准的首批种子题。

### 2.3 度量真实流量激活与容量治理

观测与体检基础设施已经就位，但仓库里的真实诊断样本和现场反馈流量尚未跑起来，首要任务是让真实数据顺畅流入 `metrics/field.yaml`。

- **已完成**：跨部署现场读数通道、无游标条目快照、小样本算分保护与容量体检门禁均已在主干运行。
- **正在进行**：打通低摩擦的诊断打包与沉淀采集流程，减少工程师手动操作成本；相关改动正在 PR [#883](https://github.com/pillumina/ascend-sleuth/pull/883) 推进。
- **下一步**：治理 `python3 scripts/metrics_health.py --check` 当前报红的容量越界，重点处理 `inference/vllm-ascend` 的兜底视图。具体按 [ADR-0004](../adr/0004-capacity-governance.md) 的顺序推进：先压缩行宽与冗余字段，再评估窄列视图两步检索，最后才论证按硬件平台切分。

### 2.4 仓库治理与文档可读性

贡献规范、去黑话治理与低注意力消耗的 PR 审阅方案汇总在 [#929](https://github.com/pillumina/ascend-sleuth/issues/929)。

- **已完成**：贡献指南、已生效的 `.github/CODEOWNERS`、精简 PR 模板以及标题和正文风格机检均已合入主干。
- **正在进行**：在 GitHub 后台正式开启 `main` 分支保护，前提是将自动重建生成物的 deploy key 加入规则绕过名单，并用一个小 PR 实测确认回写链路不受阻。
- **下一步**：按确立的直白工程文风标准，分批重写剩余的核心设计文档、操作指南与机制说明，消除陈旧数字和堆砌表述。

## 3 按条件解锁的后续事项

下面七项工作都已经完成初步设计，现阶段主动搁置，只在对应的数据阈值或真实事件发生后启动。各项数值属于可随实测校准的经验门槛，每季度复核一次；若条件已经满足但暂时无人承接，应在季度复核时注明原因，不得静默改标为进行中。

- **硬件平台第二拆分轴**
  - **触发条件**：任意单个索引格子超过 100 条（按 [ADR-0004](../adr/0004-capacity-governance.md) 的格子口径计算，不按整个命名空间计算）。
  - **届时动作**：撰写新 ADR，系统论证引入硬件平台轴（如 910B、910C）与索引分片的利弊。
- **从轨迹错例自动演进路由规则**
  - **触发条件**：累计达到 20 条可归因的真实诊断轨迹，每条均同时记录了命中案例与路由分支（离线回放结果不计入）。
  - **届时动作**：从错例提炼 [triage-tree.yaml](../../triage-tree.yaml) 修订建议，按高风险双签流程合入，并在修订后复测路由准确率记入指标。
- **向量入库查重预分诊**
  - **触发条件**：待审队列连续 4 周周均不少于 4 条，或被判定为重复与变体的条目占比可观测地超过 50%。
  - **届时动作**：直接按 [ADR-0002](../adr/0002-retrieval-no-rag-lightweight-index.md) 已锁定的轻量设计落地；向量存于 sidecar 文件、本地余弦计算，不引入向量数据库，不再重新论证。
- **远端团队授权采集与翻案同步**
  - **触发条件**：首个多工程师团队准备在内网集中采集诊断材料，并选定 5 到 10 名志愿者开展试用。
  - **届时动作**：按 [#871](https://github.com/pillumina/ascend-sleuth/issues/871) 实施工作机采集程序、内网接收服务与评测端接口。
- **可信自动转正与轨迹结构挖掘**
  - **触发条件**：真实诊断轨迹满 100 条、第 2 节主线至少完成 3 项，且核心指标趋势连续两个季度可稳定解读。
  - **届时动作**：一方面对与已有条目高度相近、通过快速核验且同类案例连续多次命中无误诊的新增案例启用自动转正并纳入月度抽审；另一方面从轨迹语料中挖掘低判别力检查项、噪声路由分支与高耗时案例。
- **非单调版本兼容实测**
  - **触发条件**：知识整理首次遇到真实的非单调版本案例（某版本失效、后续版本又恢复适用）。
  - **届时动作**：完整跑通归档案例的复活检查流程，并将实测结论写入 ADR。
- **定期容量重算**
  - **触发条件**：仓库稳定运行满 6 个月，或体检首次产出完整的过滤率与退休率实测数据。
  - **届时动作**：用实测增长与淘汰参数重算稳态规模（见 [ADR-0002](../adr/0002-retrieval-no-rag-lightweight-index.md)）；确认或修订不上向量检索的判断。

## 4 明确不做与维护约定

### 4.1 明确不做

以下三个方向已作明确取舍。在对应的重评条件触发之前，相关提议不进入任何工作池；一旦触发，必须通过重开对应 ADR 正式复审，不得私下绕过。

- **不用向量库或 RAG 替代词法检索，也不做跨组织联邦**。故障诊断的核心信号是精确的错误签名与错误码，词法检索已足够有效，同时保留了「仓库即数据库、变更可 diff 可回滚、零外部服务依赖」的优势。当以下四条之一出现时启动重评：单命名空间拆分后仍超 100 条且路由准确率持续下滑、活跃命名空间逼近上下文预算、第三层语料超 5000 篇且兜底挽救率不足，或出现真实的多组织联邦需求。详见 [ADR-0002](../adr/0002-retrieval-no-rag-lightweight-index.md)。
- **不设计也不采集面向个人的使用率或绩效 KPI**。原因有二：一方面内网私有沉淀、开源集中维护与个人 fork 并存，不存在统一的统计采集面；另一方面计算个人 KPI 需要采集工程师身份，而诊断轨迹与知识材料涉及客户现场信息，引入身份考核还会催生为凑指标而灌水的逆向激励。重评条件为首个集中式多用户部署落地，或首个真实双人协作 PR 出现。
- **不把多维评测压缩成单一总分，也不引入重型第三方评测框架**。单一总分会把「根因猜对但引文编造」这类严重问题掩盖在均值之下；第三方评测框架则会引入额外的运行时与容器依赖，违背项目只依赖标准库与 PyYAML 的轻量原则。论证见 [ADR-0016](../adr/0016-eval-dimensions-and-arms.md)。

### 4.2 维护约定

- **完成即归位，不堆补丁日记**：事项落地后直接移入第 1 节或清理，每项只保留当前最新状态；阶段性复测数字和过程流水记录在指标文件或 ADR 中。
- **新增事项须先写清触发条件**：条件尚未想清楚的想法先留在议题里讨论，不写入第 3 节，避免路线图积压长期悬空的条目。
- **把历史论证还给 ADR 与 RFC**：关于「当初为什么选 A 不选 B」的完整背景统一保留在 [docs/adr/](../adr/) 与对应 RFC 议题，路线图本身只服务当下的方向判断。
