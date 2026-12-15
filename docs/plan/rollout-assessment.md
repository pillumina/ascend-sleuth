# 推广就绪度评估（Rollout Assessment）

本文是向团队交付前的依据文档：判断这套系统能不能交给第一个团队开始使用。

判断按"机制 / 内容 / 数据 / 运维"四层做，方法是对照 [design-principles.md](../spec/design-principles.md) 十一条原则逐条核对实现证据。范围只覆盖推广就绪度；机制细节见 [docs/mechanism/](../mechanism/)。指标口径见 [metrics.md](../guide/metrics.md) 与 [eval.md](../guide/eval.md)。读者是要推广或评估推广的人，先读十一条原则。只跑日常诊断与沉淀的人不必读。

本文不是一次性报告：每次重大演进后应重估（原则十一：数据触发演进）。

## 1 目标与完成判据

目标：回答"现在能不能把系统交给第一个团队"，判据是四层逐层核对——机制是否完备、知识是否够用、数据是否支撑判断、运维是否有人接。

### 1.1 结论（TL;DR）

机制层满足推广要求；内容层上 reference 已填充（此前最大缺口关闭）、case 层 training 仍空；数据与运维层还不满足，需要第一个团队作为种子用户跑起来。

系统可以交付给第一个团队开始使用，交付的是"机制完备 + reference 先验知识已就位 + 少量已验证 case"，不是"开箱即用的全场景知识库"。training 场景的诊断仍会触发诚实退化路径（空库提示、Tier 3 兜底），这是设计预期。

## 2 现状

评估基线：main HEAD（四章官方材料导入完成、reference 全 active、token 成本修复）。实时词条数以 `verify_references.py` 为准，不在此硬编码。

**2026-09 状态更新**：本文主体是 2026-08 基线的评估，重估条件已触发（training namespace 已填充、groom 多轮运行、metrics 至 6 期）。自基线以来：knowledge/ 38→123 条 case（含 training/mindspeed-llm 与自动化 ingest 升格 5 条）。S2 校准集建立（20 条）。self-evolve 机制工程面重构（PR #104）落地。数据层"真实 live trace 缺失"依旧（S1 反馈仍 0），是继续推广前的最大前提。完整重估留待首个真实团队使用后执行。

### 2.1 逐条对照十一条原则

| 原则 | 实现证据 | 状态 |
|---|---|---|
| 一 验证先于交付 | severity 闸门、fix 是建议不动生产、2 次失败转人工、diagnosis checks 验证后才给 fix | ✅ 完整 |
| 二 不变量写进结构 | `rebuild_generated.py` 生成后检查 + 主干 job 重建索引、`verify_references.py` 强校验（含 error-code 表形态：非空/码唯一/逐条必填）、`feedback_pending` 标记、机器路径 CI 挡、词条零注释 | ✅ 完整 |
| 三 底座保持词法 | 无向量检索（ADR-0002）。YAML/git 底座、quickly_check 双 regex、**不引入图存储（ADR-0008 §1.6 明确否决）** | ✅ 完整 |
| 四 知识库有界 | soft_cap 30 / hard_cap 60 + 容量表、`_archive/` 软退休复活、方法论/资产分目录、聚类规则（追加不新建、关联不合并） | ⚠️ case 层完整；**reference 层容量治理参数仍是开放项**（ADR-0008 Open Question） |
| 五 建议与决定分离。 | 预分诊三分类 + 人审、高风险双签 + 随机审序、to-reference grill→active 直进→**PR review 即审核闸门（合入即生效）** | ✅ 完整 |
| 六 闸门硬度匹配 | compat 软匹配（ADR-0001）、severity 硬闸、CI 强制检查、语义闸门保持约定强度 | ✅ 完整 |
| 七 变更可逆 | fix 带 rollback、`_archive/` 可复活、索引可重建 | ⚠️ case 层完整；自动变更可逆性在 roadmap v2 未实现 |
| 八 可观测先于改进。 | trace 硬要求 + 固定词表（含 reference_lookup）、`trace_metrics.py`（case + reference 指标）、`metrics/timeline.yaml` 数据 + `docs/guide/metrics.md` 机制文档。 | ⚠️ **机制完整（reference 观测管道已通）但数据只有 W35 一期** |
| 九 稀缺资源显式预算 | 三层加载 + 日志裁剪、inbox 批处理 30 秒/条、reference summary 层先于全文、词条零注释、skill 去 ADR 锚定 | ✅ 完整且精细 |
| 十 诚实退化。 | 空库提示三出路、Script 未接明说、机制强度如实标注、reference 只读 active、verification 状态、来源链诚实、无数据如实显示 | ✅ **体系最强项** |
| 十一 数据触发演进 | roadmap 闸门驱动、8 个 ADR 可追溯、索引触发检测（groom R7）、参考线留待实测 | ⚠️ 机制完整，**实测数据不足以支撑闸门** |

机制层的判断：原则一~十的实现基本完整，十一的机制完整。在"结构承载规则"（二）、"诚实退化"（十）、"资源预算"（九）上尤其扎实，这是区别于一般知识库的核心竞争力。

### 2.2 机制层（就绪 ✅）

| 组件 | 状态 |
|---|---|
| 三层知识加载 + 生成索引 + `--check` CI | ✅ 运行中（case 层） |
| reference 层（类型/表词条形态/状态/校验/CI） | ✅ **完整闭环**：沉淀（to-reference）→ 校验（verify）→ 审核（PR review）。审核之后进入演化规则（聚类/索引触发）→ 加载（diagnose 2.5）→ 观测（trace_metrics）→ 回写（groom R6）→ 信号（降级/索引） |
| 5 个 skill | ✅ 全部有实现，to-reference 经 dogfood 修复 + 两轮架构校准 |
| trace + 反馈闭环 + 误诊归因 + reference 观测 | ✅ 机制完整（reference_lookup 已入词表与指标） |
| git 门控（4 类 PR 模板 / kb/high-risk / 双签） | ✅ 模板齐全，双签机制待 owner 落实 |
| ADR 体系（1-8） | ✅ 决策可追溯（含 0008 修订 1/2 记录） |

### 2.3 内容层（reference 层已填充 ✅，case 层仍缺 ⚠️）

| 资产 | 现状 | 剩余缺口 |
|---|---|---|
| knowledge/ | 38 条 vllm-ascend inference；**training（mindspeed-llm/mm/verl）全空**；common/ 空 | 团队 training 诊断可能落在空 namespace |
| references/ | **93 条全 active**：错误码 17 族 306 码（#38 分族导入，验证"追加不新建"）、tool 7（asys/msaicerr/日志操作/堆栈）；fault-pattern 14 域 99 条、env-var 19 表 99 变量；方法论 6、日志收集 7、模块字典与码结构 2、950 代 platform-fact 26 | 910B / 910C platform-fact 仍缺（可后续按需补） |
| 覆盖矩阵 | (namespace × category × platform) 大面积空缺 | 覆盖报告（roadmap O4）尚未产出 |

### 2.4 数据层（未就绪 ⚠️，管道已通）

| 项 | 现状 |
|---|---|
| metrics 数据 | `metrics/timeline.yaml` 有 2 期 replay 快照（迁移自原 metrics.md）；**真实 live trace 数据仍缺**（38 条 case 仅 12723 有 hits=1，其余初始值）；机制文档见 docs/guide/metrics.md |
| golden 套件 | 23 条 fixture，**无自动 replay**（docs/guide/eval.md 自承依赖人手动） |
| 闸门数值 | 路由准确率/命中率/过滤率仍是假设值（诚实标注"待 metrics 复核"） |
| reference 命中统计 | 观测管道已通（trace_metrics 支持 reference_lookup，groom R6 回写），数据待 trace 积累（当前如实接近 0） |

### 2.5 运维层（未就绪 ⚠️）

| 项 | 现状 |
|---|---|
| groom 周批 | 机制完整（R1-R7），跑过首轮（draft 转正 3 条），无持续周批记录 |
| 双签 owner | CODEOWNERS.example 占位，领域 owner / 体系维护人角色未落实 |
| 反馈闭环 | 机制在，但 case confidence 几乎全是初始值，**没人回报过 fix 结果** |
| to-reference 使用 | 已实际执行 4 批导入（日志/故障处理/错误码/envvar，PR #35-#40），经真实导入验证 |

## 3 工作项

### 3.1 推广最小动作清单（按依赖排序）

| 优先级 | 动作 | 补的差距 |
|---|---|---|
| P0 | 定 owner + 启用 CODEOWNERS | 运维（决策权落实） |
| P0 | groom 实际跑 2-3 轮（含 reference draft 审核 R1 + 指标回写 R6），产出 metrics 二期 | 数据 + 运维（机制首次通电） |
| P1 | 补一个 training namespace 种子（mindspeed-llm 或 verl，10-20 条） | 内容（否则 training 团队无法使用） |
| P1 | **错误码表按官方分族补齐 + tool 类填充**（已完成，#38/#36）| ✅ 已闭环（验证聚类"追加不新建"真实成立）|
| P1 | golden replay 半自动化（roadmap M2） | 数据（回归防护缺实证） |
| P2 | 覆盖矩阵报告（groom 输出 O4） | 内容可观测性 |
| P2 | 3 阶段推广路径（种子库 → 小队试运行 → 全面推广） | 组织路径 |

## 4 顺序与理由

顺序按依赖排：P0 先落实决策权与机制首次通电（定 owner、跑通 groom），否则后面的数据与运维问题无从判断；P1 补内容与回归防护（training 种子、golden replay 半自动化）；P2 是随推广自然出现的可观测性与组织动作（覆盖矩阵、阶段路径）。

### 4.1 交付姿态（诚实退化）

向团队交付时表述建议：

> 机制已就绪：这套系统把"理论（四公理）→ 原则（十一）→ 实现（skill + CI + 校验）"的链走通了。先验知识（错误码/故障模式/工具/方法论/环境变量）支撑诊断的"日志在哪、码什么意思、故障怎么定位"前置层。case 层待积累（实时条数现算：`python3 scripts/index_counts.py`）。当前以 inference 场景为主，training 场景尚未完全覆盖，第一个团队的 training 诊断会触发"空库提示 / Tier 3 兜底"。这是设计预期，每次兜底后沉淀（`/to-postmortem`、`/to-reference`），知识库随使用变厚。

## 5 明确不做

- **使用 / 协作 / KPI 类观测指标**：当前结论是不设计、不采集。理由是部署模式多样（无统一采集面）且身份维度与知识层隐私约束冲突，引入即过度工程，见 [roadmap.md](roadmap.md) 的「使用 / 协作 / KPI 类观测指标」一节。触发条件：首个集中式多用户部署出现，或首个真实双人协作 PR。

## 6 风险与触发条件

以下任一发生时重新执行本评估（2026-08-29 已因"tool 类型首次填充 + 错误码按官方分族扩展"触发重估一次）：

- groom 连续运行 ≥4 周且 metrics 积累 ≥3 期；
- 任一 training namespace 首次填充；
- reference 观测数据积累 ≥2-3 期（可按实测设 hits/resolve 率参考线）；
- CODEOWNERS 实际启用且双签机制生效；
- 覆盖矩阵报告（O4）首次产出；
- **首个真实多用户协作出现**（双人协作 PR 或 fork），触发"使用/协作/KPI 观测是否引入"的再评估（当前结论：明确不做，见 roadmap 待定池"明确不做"节；部署模式多样 + 身份维度与隐私约束冲突，引入即过度工程）。
