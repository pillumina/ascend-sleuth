# references/ — 先验知识层（ADR-0008）

查错误码、命令副作用、平台限制或通用排查方法时，从这里找词条（reference）。诊断时，agent 按需要查阅这些资料。要看一次具体故障的现象、证据和处理过程，查 `knowledge/` 下的案例（case）。

设计决策、schema 定义、状态机与审核机制见 [ADR-0008](../docs/adr/0008-prior-knowledge-framework.md)。本 README 只做快速导航。

## 目录结构

```
references/
├── _types.yaml               # type 注册表（渐进登记；CI 强校验的 schema 依据）
├── _summary-index.yaml       # 生成物：背景类（platform-fact/software-fact/tool）行化索引（diagnose 步骤 2 收尾，先于候选加载）
├── _procedure-index.yaml     # 生成物：流程选择器（methodology；diagnose 步骤 5）——只有 category→分片一行
├── _procedure-index/         # 生成物：^^ 的分片（按 category 一片，本轮只读自己那片）

├── errors/                   # type: error-code（表形态，按组件分族：cann-runtime/hccl/aicpu/driver）
│   └── _code-gaps.yaml       # 生成物：错误表**缺行**但库里有事实的码（键触发未命中时的跳板）
├── fault-patterns/           # type: fault-pattern（表形态，按主题域成表：现象→根因→处理）
├── tools/                    # type: tool
├── platform-facts/           # type: platform-fact（硬件平台/芯片规格）
├── software-facts/           # type: software-fact（软件栈/运行时系统事实，不绑定硬件平台）
├── command-side-effects/     # type: command-side-effect
├── methodologies/            # type: methodology（深审）
└── _archive/                 # deprecated 保留（版本 obsolete 不删除）
```

## 词条最小形态（所有 type 必填）

```yaml
id: <unique-id>
type: <registered-type>        # 见 _types.yaml
title: <short>
summary: <one-liner>
sources:                       # 至少 1 条，带来源类型
  - type: official-doc | engineer-input | case-derived
    # ... 按来源类型的必填子字段
last_verified: <YYYY-MM-DD>    # 人审日期
status: active | pending-review | deprecated | draft   # 新产出即 active（PR review 即审核闸门，合入即生效）；draft 仅遗留旧态（修订 3 前产出），由 groom R1 清理
```

## 生命周期（修订 3：产出即 active，PR 合入即生效）

- to-reference 产出 `status: active` 词条 → 随 PR 提交 → **PR review 即审核闸门，合入即生效**（进入诊断上下文）；
- 未合入的 PR 分支不 main，天然不进诊断上下文——安全性由"合入动作"承担，无 draft 中间态；
- **深审门槛在产出时满足**：case-derived + methodology 需 ≥3 条 case 引用（`verify_references.py` 强制，CI 把关，产出时不达标 PR 直接红）；
- 遗留 draft（修订 3 前产出）：`/knowledge-groom` R1 按需清理（accept 改 active / adjust / reject）；
- 修订 active 词条 = 修改已生效知识 → **kb/high-risk 双签**。

## 来源类型（trust ladder）

| source type | 初始 confidence | 审核 |
|---|---|---|
| `official-doc` | 0.6 | 标准双签 |
| `engineer-input` | 0.3 | 标准双签 |
| `case-derived` | 0.3–0.6 | 深审（+ methodology 需 ≥3 条 case 引用才可 active，产出时 CI 把关） |

`engineer-input` 的 `engineer` 字段承载**来源描述**（真实姓名与部门不入库；匿名化材料写角色化描述，如「……经验分享（提供者匿名）」），来源文档的标题与形态写 `sources[].document`（无公开 URL 时由它承载出处）。非公开链接不进词条。

## 核验约定

词条 `verification` 的两种声明（ADR-0008 §4.2）：
- `cross-checked-source`：agent 已对源逐字核验——白皮书批次用 pymupdf 提取 PDF 原文逐字核验；官方文档批次对官方 markdown 转录逐字核验、未逐字核对原始 HTML 页面，reviewer 可抽查；
- `auto-extracted`：模型从源材料抽取、未对源逐字核验，reviewer 必须 spot-check 语义是否被扭曲。

平台背景知识文档（`knowledge/platforms/*.md`）已按 ADR-0008 废弃且**未转化**入库（内容为 agent 生成、零外部源）——reference 词条从第一天带权威来源。

**词条数量是运行时状态**，不写进本 README（会随导入/转正过期）——用 `python3 scripts/verify_references.py` 实时查。

## 产出处

词条不记录「产出处」字段：PR 号在产出时还不知道，手写一份只会长期为空或写错。要查一条词条是哪次提交、哪次合并（PR）带进来的：

`python3 scripts/ref_origin.py <ref-id>`

它只读 git 历史，换台机器也能查；表内条目（错误码等）传条目自己的 code / pattern，不要传文件名。词条没有提交历史（未提交、浅克隆截断、文件被复制进来）时脚本报「查不到」，不拿修改时间或作者猜。

## 校验

`python3 scripts/verify_references.py --check`（CI 中随 kb-checks 运行）：
- 基础元信息强校验（id/type/title/summary/sources/last_verified/status）；
- type 必须已登记（`_types.yaml`）；
- 按 type 强校验 `schema_required` 字段；
- 按来源类型强校验子字段；`sources[].verification`（可选）填了必须合法（`auto-extracted` / `cross-checked-source`，ADR-0008 §4.2）；
- **case 来源必须已升格**：`sources[].cases` 与 `content.*.source_cases` 里的 id 必须存在于 `knowledge/`（含 `_archive/`）；引用 `postmortems/inbox/` 草稿 id 一律红（草稿可能被 groom 拒掉，发布出去的 reference 会指空）。`knowledge/` 不存在（只装 skill、无知识仓的部署）时跳过这一条；
- 深审：case-derived + methodology 的提炼来源 case 数（`sources[].cases` 长度）<3 不允许 `status: active`；
- **skill 侧绑定**：skill 支撑文件里引用的 ref-id（`skills/diagnose/references/collect-gates.yaml` 的采集闸门表）必须存在且 `status: active`——散文里硬编码 ref-id 会静默腐化（曾把不存在的 `profiling-performance-fault-patterns` 当已有位置写进 SKILL），绑定落成数据后由 CI 兜住。
- **工具词条的覆盖环**（反方向的那一半）：每条声明了 category 的 active `tool` 词条**必须被某个闸门绑定**——tool 不进候选路由、背景层也不按工具名收窄到具体命令，**闸门是它进诊断上下文的唯一入口**，未绑定等于永不加载且无任何信号。实测 38 条 tool 里 24 条未绑定（含取调用栈、看日志配置、多机网络诊断）。
- **互链不悬挂**：`related_references` 必须指向存在的词条 id（实测 6 处悬挂 + 5 处指向已归档的 deprecated 词条——链接不报错，只是点不动）。
- **错误码缺口的两个视图一致**：族文件里的 `content.code_gaps`（节选）必须都在 `_code-gaps.yaml`（生成的记录文件）里。
- **外部能力枚举与工具词条一一对应**：`_types.yaml` 的 `external_capabilities` 是 trace `external_lookup.capability` 的唯一枚举；工具词条的 `content.capability` 必须已登记，每个登记值至少有一个 active 或 deprecated 词条声明（工具退役时保留枚举，否则历史 trace 变违规），且不能有两个词条声明同一能力；枚举取值不得重复。`trace_metrics.py` 从这份数据读能力表，不在代码里维护第二份。

**超长 `summary` 的处理动作（本仓约定）**：把原摘要正文整体迁进 `content.details`（块标量，逐字保留），
`summary` 换成一句 ≤160 字符的路由句——**迁移不是删除**，读全文时看到的内容与迁移前逐字相同。
`details` 是 `content` 下的可选键（不在 `_types.yaml` 的 `schema_required` 里，生成器与校验器都不读它），
用途只有一个：承接从 `summary` 挪出来的正文。已有 104 条走这条路（2026-09-29 批）。

**`summary` 是"选择用的路由行"，不是内容**（本条为表述纪律，不进 CI——判"哪句算判据"要人读）：
背景层每轮只取 **≤5 行**（索引**一行一条**：`id/type/title/summary/applies_to` 都在同一行，一次 grep 命中即整条，不必按字段多趟扫）、
且生成器对 `summary` **截断到 160 字符**（`build_ref_summary_index.py` 的 `SUMMARY_CAP`）。
所以 `summary` 的职责只有一个：**让读的人决定"这条要不要点开"**——写清"这条讲什么工具/事实 + 什么时候看"就够。
判据（阈值、口径、命令、约束、陷阱）**一律写在 `content`**：写在 `summary` 里的部分，超出 160 字符的部分
读侧根本看不到（被 `…` 截掉），等于白写；而进得去的那部分又要与 `content` 维护两遍，必然漂移。
**实测基线**（2026-09-29 现算）：141 条背景类词条里 63 条 `summary` 超过 300 字符，最长 2656 字符——
这些条目的判据大半落在截断线之外。写新词条时的自检：`summary` 超过 200 字符就问一句"这里有没有判据该挪到 `content`"。

**流程类的消费方式与事实类不同**（三轮盲测结论）：`methodology` 不进背景 summary 层，
走独立的流程选择器——**只用来挑"本轮读哪条流程"，选定后必须读 `content.flow[]` 全文**。
实测：只读摘要行与不读等效（决定性判据会被截断），给全文才改变结论；只给 id/title/summary 索引让 agent
自己挑则 7/7 选对。**选择器按 category 分片**：`_procedure-index.yaml` 只有一张
`category → 分片 + 条数 + 成本` 表（每次整读，故须小），本轮按 category 打开自己那一片；
分片是完整的选择器行（title/summary 不截断），多 category 的流程有意出现在多片。
生成：`python3 scripts/build_procedure_index.py`（`--check` 校验新鲜度、可解析、**分片与词条集合一一对应**
——"某条流程既不在这片也不在那片"是分片最危险的失败模式：索引全绿而流程静默消失）。

**三个缺口、五个触发点**：reference 不参与候选路由/排序（不是第四检索层），但按流程里的**缺口**在五个确定的时点被消费——**数据缺口**（缺测量数据 → tool 的采集面，`skills/diagnose/references/collect-gates.yaml` 绑定，诊断步骤 1）、**判断缺口的理解侧**（证据里有错误码 / 故障签名 / 环境变量名 / 版本组合 → 查表族，诊断步骤 2 收尾，**先于候选加载**）、**判断缺口的背景侧**（证据里有平台 / 组件 / 版本词 → 背景层 ≤5 行，**步骤 2 收尾，与候选是否命中无关**）、**修复依据**（候选命中 → 带 `ref_knowledge` 的候选按 role 必读，诊断步骤 3 阶段 2.5）、**方法缺口**（候选全未命中 → 流程选择器，诊断步骤 5）。四处都只读 `active`，且每次触发都留 `hit|miss|skipped` 三态（`skipped` 写理由）——不查不记录时，消费率无法归因。

生成物校验（CI）：`build_ref_summary_index.py --check`（背景索引新鲜度）+
`build_procedure_index.py --check`（流程索引新鲜度 **且可解析**——只比文本的自证式校验发现不了结构损坏，已踩过）+
`build_error_gap_index.py --check`（错误码缺口索引新鲜度）。

**修订走 PR**（ADR-0008 §1.7）：内容修订 active 词条 = 修改已生效知识 → **methodology 模板 + `kb/high-risk` 双签**（小修直接改 YAML + PR；大修用 `/to-reference --update <ref-id>`）。

**维护约定——词条零注释**：词条 YAML 是给 agent 消费的数据，**不得含任何 `#` 注释行**（语义解释只在本 README / ADR-0008 / SKILL.md 文档层）。新增词条后 `grep -c "#" <file>` 应为 0。
