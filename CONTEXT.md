# Ascend Sleuth 术语表

本文件是项目的领域术语表（ubiquitous language）：仓库文档与 skill 里讲这些对象时用词以此为准，避免同义漂移。定位报告、issue、PR 的正文第一次提到某个对象时，先用一句读者能懂的话说明它是什么，再沿用这里的名字。本表只回答"这个词是什么意思"。机制怎么运作、由谁裁决，按"你要做什么"查[权威归属表](docs/mechanism/evolution-mechanism.md)。

## Language

**Case（案例）**:
存储在 `knowledge/<namespace>/`（Tier 2）的结构化诊断规则，可被机器执行：症状、quickly_check 匹配模式、diagnosis 验证步骤、root cause、fix。由 groom 从一条或多条 postmortem 提炼而来。
_避免_：Rule、entry、record、规则、条目

**Postmortem（复盘记录）**:
存储在 `postmortems/`（Tier 3）的原始（或轻结构化）调查记录。是 case 的提取来源，可以完整成文，也可以是指向外部调查文档的指针。
_避免_：事故报告、RCA 文档、case

**Case ID（案例标识）**:
case 与其来源 postmortem 共用的稳定标识（如 `SGL-PD-HEAP-001`）。在 postmortem 生成时分配，升格进 Tier 2 后保持不变。
_避免_：工单号、issue 编号

**Groom（例行维护）**:
维护流程（`/knowledge-groom`）：把 postmortem 升格为 case、校验引用、去重、重算置信度、软退休过期 case。人工草稿按周批处理；自动化源的草稿 verification 链完整可直接升格。
_避免_：整理、策展、curate

**Triage Tree（分诊树）**:
Tier 1 路由表（`triage-tree.yaml`）。把症状模式映射到搜索命名空间与问题类别。始终加载，不超过 30 个分支。
_避免_：决策树、路由表

**Namespace（命名空间）**:
`knowledge/` 下按 训练/推理 × 框架 划分的目录（如 `training/mindspeed-llm/`），诊断时的主检索维度。
_避免_：category、文件夹、模块

**Category（问题类别）**:
与 namespace 正交的问题性质维度：`interrupt` / `precision` / `performance`。决定 quickly_check 的形态与深度排查的默认工具。
_避免_：type、severity、类型

**Dispatch Axes（分发维度）**:
三个正交维度合称：Platform、Workload、Category，共同决定加载哪些 case。
_避免_：路由维度

**Confidence Score（置信度）**:
由 groom 维护、按时间衰减的指标（hits / (hits + misdiagnoses)）。>0.8 高可信、0.5-0.8 中、<0.5 低。
_避免_：priority、weight、优先级

**Trace（诊断轨迹）**:
诊断 session 期间写入 `traces/<session_id>.yaml` 的分步审计记录；误诊归因的依据（机制语义见 CLAUDE.md）。
_避免_：log、transcript、历史

**Skill（技能）**:
由 `SKILL.md` 定义的 agent 可调用工作流。名单由 `docs/_manifest.yaml` 生成，本表只定义术语本身。
_避免_：command、plugin、tool

**Severity（严重度闸门）**:
决定修复建议交付方式的三档闸门；各档行为见 CLAUDE.md「Severity gate」。
_避免_：priority、urgency、影响

**Soft Match（软匹配）**:
case 的 `compat` 区间与客户环境的匹配方式；不匹配或无法比较只降为线索、不排除候选（机制语义见 CLAUDE.md「Soft match」）。
_避免_：strict match、精确匹配

**Reference（先验知识词条）**:
存储在 `references/` 的独立事实或通用方法论，独立于任何具体事故。组织形态与状态见 `references/_types.yaml`。
_避免_：entry、wiki 段落、先验条目

**ref_knowledge（case 侧知识引用）**:
case YAML 的可选字段，结构化引用 reference 词条（`ref: <reference-id>` + `role`）。反向视图是派生的、不存储——一条关系只存一处。
_避免_：references（那是 case 的事故溯源 URL 列表，两回事）

**consumed（评测样本已消耗）**:
评测样本被沉淀为 case 后的标记：此后它命中的 case 就是它自己产出的，**自证命中不计入外部验证**。
_避免_：已用、已归档（都丢失"自证不虚增"这层语义）

## 理论术语（design-theory.md 用词标准）

理论文档的中文学术用词以此为准：正文用中文标准译名，首次出现括注英文。

**信念（belief）**:
对假设持有的概率分布 $P(h)$。区别于置信度——置信度是 case 属性的点估计，信念是推断过程的分布态。
_避免_：相信程度、可信度

**证据（evidence）**:
用于更新信念的观测——症状、日志片段、版本组合、验证输出。
_避免_：资料、素材

**先验（prior）/ 后验（posterior）/ 似然（likelihood）**:
Bayes 推断三件套的标准译名。
_避免_：验前/验后、可能性（指 likelihood 时）

**期望损失（expected loss）**:
行动的损失按信念加权的平均，决策准则的最小化目标。
_避免_：期望代价、平均损失

**止损（halt）**:
发现无界损失风险时的行动：停止自主决策，保全现场，交还人。
_避免_：停机（单独使用）、熔断

**升级（escalation）**:
低层组件能力不足以覆盖当前扰动时，控制权移交更高多样性层级——最终是移交给人。
_避免_：上报（不含移交控制权语义）

**泛化（generalization）**:
理论对同类系统（四公理成立者）的适用性。
_避免_：外推（数值数学术语，语义不符）

**影子价格（shadow price）**:
约束优化中资源的边际价值：一单位预算折合多少期望损失。
_避免_：隐含价格、机会成本（语义近但不等）

## 内代号

内部代号（`A2-910B`、`S1/S2`、EV 卡、格子、类视图……）的登记与生存范围在 `docs/glossary.yaml`，含义与权威处也在那里查。
> 记账号（roadmap 事项、治理缺口、触发信号、落地阶段）只在各自的计划文档里裸用，机制文档与 PR 里要写中文含义。
