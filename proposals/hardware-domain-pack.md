# 提案：昇腾硬件问题域以域包形态解耦接入

状态：提议（2026-11-25 初稿；2026-11-25 按评审意见润色行文并补图；批准后在此补决议链接）

本文提出把昇腾硬件问题作为一个**问题域包（domain pack）**接入 ascend-sleuth：诊断主流程只依赖一份域注册表和四个契约，硬件域的知识组织、录入模板、CI 校验全部由域包自己声明。范围自顶向下覆盖：抽象模型（域、注册表、契约）、接口定义（`domains.yaml` 与各契约文件的字段）、数据面（签名条目 schema 与样例）、流程面（诊断路由、沉淀、推导提名、CI、生成物）、用户体验（工程师侧的对话与产出形态）、DSH 插件承载与分阶段落地。

按硬件问题域的特征立论：硬件知识以「可检索的证据签名 → 器件层级 → 动作表」为主，检索方式是查表优先（table-first），与软件域的重 case（叙述式、多步假设检验）形态不同。本提案不改诊断闭环、沉淀闭环、演进闭环三个闭环的骨架，不引入新的检索机制，不改三层知识加载的分层语义。

读者是要评审这项改动的人。动手前先读[设计原则](../docs/spec/design-principles.md)与 [case schema](../docs/spec/case-schema.md)。只跑软件域诊断的使用者与知识整理者不受本提案影响，不必读。

本文用到的术语，首次出现处定义一次，后文只用这些词：

- **问题域（domain）**：按证据来源划分的诊断分区。软件域（默认域）的证据是框架日志、报错栈、profiler 数据；硬件域的证据是 `npu-smi`、`ascend-dmi`、BMC/OS/device 日志、错误码。域与 workload_type（训练/推理）正交：掉卡这类硬件问题不分训练推理。
- **域包（domain pack）**：一个域的全部材料——知识根目录、路由分片、schema 声明、录入模板、信号与规则文件——的集合，整体可插拔。
- **域注册表（`domains.yaml`）**：仓库根的一份登记文件，登记每个域的声明字段，是主流程感知域存在的唯一入口。
- **签名条目（signature entry）**：硬件域的主知识单位，一条可检索的证据签名对应一个动作表，见 5.3。
- **域分派（dispatch）**：诊断第一步先按各域声明的证据签名判断归属；硬件域命中即整场会话按硬件域流程走，未命中则落回软件域默认流程（下文称「回落」）。
- **推导提名（derivation）**：域包声明的一小组规则（按器件层级给出伴生检查项），只在候选生成后追加候选与检查项，不产生结论。

## 动机

硬件问题现在没有自己的知识组织。与硬件相关的内容散在 `knowledge/common/` 的中断类 case 里，namespace 按软件视角（中断 / 精度 / 性能）切分，硬件专属的证据形态（错误码表、`npu-smi` 输出、BMC 日志位置）没有归属；一条「RoCE 链路误码导致集合通信超时」的知识要以中断 case 的叙述形态来写，字段装不下证据签名与采集命令清单。

当前代价有四项，每项都能在现有库里找到实例：

1. **字段装不下**。软件 case 的核心字段（symptoms / quickly_check / diagnosis 按 workload 与 platform 分支）面向假设检验；硬件知识的核心是签名到动作的查表。硬套 case 有两个坏结果：把签名塞进 quickly_check 的正则分支，失去层级语义；把采集命令写进 diagnosis 文本，失去结构。
2. **路由不认硬件维度**。`triage-tree.d/` 的三个分片按 interrupt / precision / performance 性质分，性质词表训推共用；硬件签名（`hiccc`、`npu-smi` 的 error code）混在 interrupt 的症状词表里，软件问题和硬件问题抢同一条分支，没有先后顺序可言。
3. **沉淀模板错配**。to-postmortem 的产出模板按「现象→排查路径→根因→修复」的叙述结构写；硬件定位多数是「贴日志→命中签名→执行动作→确认恢复」，复盘里真正值得沉淀的是新签名行与动作有效性，叙述结构让这部分信息丢失或埋没。
4. **演进信号不分域**。退化信号（同一签名多次命中但动作无效）是硬件表维护的核心负反馈，现有 evolve-check 的触发条件没有按域声明的机制，硬件表的退化只能靠人记。

## 目标

做完之后，下面五件事成立。每条给一条可执行的确认方式；对应脚本见 5.6 节。

| 变化 | 确认方式 |
|---|---|
| 硬件证据进会话即按硬件域走 | 粘贴一段含 `hicc` FLR 报错的内容开会话：agent 第一步输出「已按硬件域（层级：链路）继续」，候选全部来自 `knowledge/hardware/`；粘贴普通框架报错则输出与现在完全一致 |
| 硬件知识按签名表组织 | `knowledge/hardware/` 下每张表一个家族，条目带 `signature`/`layer`/`evidence_commands`/`actions` 字段；读侧视图 `knowledge/_index/hardware__<layer>.list` 用与软件域相同的 reader |
| 沉淀按域换模板、闸门不变 | 硬件定位收尾时 to-postmortem 换用硬件录入模板产草稿，草稿仍进 `postmortems/inbox/`、仍走人审与 PR |
| 新签名与既有表冲突被 CI 挡下 | 新增条目的签名与既有条目哈希冲突时 `python3 scripts/check_signature_dedup.py --check` 非零退出，PR 红 |
| 签名必须附真实样本且样本可命中 | 条目缺 `sample_log`，或拿 `sample_log` 跑 `signature.primary` 正则 match 不中时，`python3 scripts/check_signature_sample.py --check` 非零退出，PR 红 |
| 软件域零感知 | 不装硬件域内容、注册表只有软件域一行时，`python3 scripts/rebuild_generated.py --check` 与现有 CI 全部绿，诊断输出与现状逐字节一致 |

## 非目标

下面六件本来可以做，这次明确不做，各写理由。

1. **不做本机只读采集适配器**。少数场景可以直接在客户机上跑 `npu-smi`，但主流场景仍是工程师贴回命令输出与日志。扩展点在契约里预留（`evidence_commands` 的 `side_effect` 字段留给将来的采集工具对接），实现不在本次范围。理由：场景占比低，先让数据面把命令清单结构化，将来接工具只是换一个执行者。
2. **不另起 diagnose-hardware skill**。复制整个诊断闭环与 trace 归因逻辑，必然漂移。改法是共用骨架加域流程附录，见 5.4。
3. **不做根因推理引擎**。推导只提名候选与检查项，永不确诊。把「症状→根因」形式化为推理链违背知识底座保持词法的既定边界（[设计原则](../docs/spec/design-principles.md) 原则三），且误诊时无法区分是表错还是推理链错。
4. **不改 trace 必填 schema**。`domain` 作为**可选**字段，仅当域分派发生时写入 trace（缺省即软件域）；面板与归因脚本对缺省值向后兼容。理由：侵入最小，软件域 trace 不动。
5. **不动软件 case 与 references 层**。`case-schema.md` 的核心字段、`references/` 的词条类型与生命周期不因本提案修改；硬件域的 schema 是域包声明文件，由域校验器加载。
6. **不为硬件域新增评审环节**。域名录进 CODEOWNERS 归属即可，不加双签或额外闸门；先跑起来，看退化数据再决定要不要加。

## 方案

设计按四层展开：抽象模型（5.1）→ 接口（5.2）→ 数据面（5.3）→ 流程面（5.4–5.7）。一层只依赖上一层的概念名。

### 5.1 抽象模型：一个注册表，四个契约

主流程（diagnose / to-postmortem / evolve-check / 生成索引脚本）对域的全部认知压缩为一句话：**读 `domains.yaml`，拿一个域的声明，按四个契约消费它的材料**。

图 1 是组件关系图：左侧是四个主流程构件，右侧是一个域包（以硬件域为例）内的材料，中间的注册表是主流程找到这些材料的唯一入口。实线是数据消费关系，线上标读什么；虚线是注册表引用，所有构件都经它定位材料。

```mermaid
flowchart LR
    subgraph MF["主流程（不改骨架）"]
        D["diagnose<br/>诊断闭环"]
        P["to-postmortem<br/>沉淀闭环"]
        E["evolve-check<br/>演进闭环"]
        R["rebuild_generated.py<br/>索引与聚合重建"]
    end
    REG[("domains.yaml<br/>域注册表")]
    subgraph PACK["域包（以硬件域为例）"]
        T["路由分片<br/>triage-tree.d/40-hardware.yaml"]
        K["家族表与签名条目<br/>knowledge/hardware/"]
        S["条目 schema 声明<br/>_meta/entry-schema.yaml"]
        A["模板 / 信号 / 规则<br/>_meta/ 下三份声明"]
    end
    D -- "路由契约：读域识别签名" --> T
    D -- "索引契约：按层级取候选" --> K
    P -- "接入契约：判域、换录入模板" --> A
    E -- "接入契约：读退化信号" --> A
    R -- "按 knowledge_roots 扫描" --> K
    R -- "schema 契约：加载校验" --> S
    D -.->|"定位材料"| REG
    P -.->|"定位材料"| REG
    E -.->|"定位材料"| REG
    R -.->|"定位材料"| REG
```

四个契约各回答主流程的一个问题：

| 契约 | 主流程问的问题 | 域包提供的材料 |
|---|---|---|
| 路由契约 | 这段证据该归哪个域？ | `triage-tree.d/<域>.yaml` 分片：域识别签名（优先于性质词表）+ 域内的检索路径 |
| 索引契约 | 这个域有哪些候选？ | `knowledge/_index/<域>__<category>.list` 读侧视图，格式与软件域相同；条目本体 schema 域自定 |
| schema 契约 | 这些条目合不合规？ | `knowledge/<域>/_meta/entry-schema.yaml`：域本地字段声明；核心字段（id/title/symptoms 首条/severity）沿用，不许覆盖 |
| 接入契约 | 域要在骨架的哪些固定位置换行为？ | 录入模板、退化信号、推导规则、可选校验器，各指向域包内的声明文件（见 5.5） |

骨架的固定接入点是枚举的，域不得发明新位置：诊断侧两个（判域、候选提名）、沉淀侧两个（判域、换模板）、演进侧一个（信号声明）、CI 侧一个（域校验器）。新需求若放不进现有位置，先过 ADR 再动骨架——这是注册表不退化成插件运行时的边界。

### 5.2 接口：`domains.yaml` 字段定义

仓库根新增 `domains.yaml`（tracked，进 PR）。字段按「必填在前、可选在后」排：

```yaml
# domains.yaml —— 域注册表；主流程感知域的唯一入口
domains:
  - name: software            # 必填，域名即 trace 里 domain 字段的取值
    default: true             # 必填，恰好一个域为 true；未分派中的会话落默认域
    knowledge_roots:          # 必填，索引契约的扫描根（列表）
      - knowledge/
    entry_schemas:            # 必填，schema 契约（列表，可指向规范文档或机器可读文件）
      - docs/spec/case-schema.md
    postmortem_template: skills/to-postmortem/references/template.md   # 必填
    triage_fragment: null     # 可选；默认域无独立分片，用现有三片
    signals_file: null        # 可选；演进侧信号声明，默认域用现有触发条件
    derivation_rules: null    # 可选；推导提名规则文件，默认域为空
    retrieval_profile: case-first     # 可选，case-first | table-first，默认 case-first
    dispatch_priority: 0      # 可选，数字越大越先判；默认域恒为 0

  - name: hardware
    dispatch_priority: 10
    knowledge_roots:
      - knowledge/hardware/
    entry_schemas:
      - knowledge/hardware/_meta/entry-schema.yaml
    triage_fragment: triage-tree.d/40-hardware.yaml
    postmortem_template: knowledge/hardware/_meta/postmortem-template.md
    signals_file: knowledge/hardware/_meta/signals.yaml
    derivation_rules: knowledge/hardware/_meta/derivation-rules.yaml
    retrieval_profile: table-first
```

约束（进域注册表的 CI 校验）：

- `default: true` 恰好一个；`dispatch_priority` 默认域恒为 0，其余 > 0。
- 每个 `knowledge_roots` 不与其它域的根重叠（目录互斥是索引互斥的前提）。
- 声明的每个路径必须存在；`triage_fragment` 指向的文件符合 `triage-tree.d/00-protocol.md` 的分片格式。
- `retrieval_profile: table-first` 时，该域的读侧视图整表加载、不走候选排序（容量线按表的实读 token 另计，见 5.7）。

### 5.3 数据面：签名条目与家族表

硬件域的 `knowledge/hardware/` 按家族表组织：一个故障家族一张表文件，条目是签名条目。样例：

```yaml
# knowledge/hardware/link-roce.yaml —— 一个家族一张表
family: 链路-RoCE 异常
domain: hardware
layer: link                # 层级枚举：chip | board | server | link | power | cluster
entries:
  - id: hw-roce-flr-001
    title: RoCE 网口 FLR 复位导致集合通信超时
    signature:
      primary: 'hicc\[\d+\].*FLR'            # 主正则，按当前已知日志格式
      fallback: 'roce.*(link ?down|carrier lost)'   # 日志格式变化时的第二组正则
    symptoms_first: hicc 报 FLR，随后集合通信超时   # 读侧视图的 symptoms 首条来源
    symptoms:                                # 完整症状枚举（可选），验证阶段对症状广度用
      - hicc 日志报 FLR
      - 集合通信 AllReduce 超时
      - npu-smi 网口状态 down
    cause: RoCE 网口发生 FLR 复位，链路瞬断导致对端心跳丢失   # 成因机制，一句话，家族合并判定的主要依据
    platforms: [A3-910C]                     # 适用平台；缺省视为跨平台（沿用平台字段级差异的既定约定）
    sample_log:                              # 必填，列表：一格式一样本，追加不删除（脱敏原值）
      - |-                                   # CI 用每个样本回放：至少被 primary 或 fallback 之一命中
        [2026-11-18 03:12:44] hicc[0123] hcc interface flr start, dev 5, bdf 0000:C1:00.0
    evidence_commands:                       # 请工程师贴回的命令，按层级聚合展示
      - cmd: 'hccn_tool -i {npu_id} -roce_signal'
        side_effect: none
      - cmd: 'dmesg -T | grep -iE "roce|flr"'
        side_effect: none
    actions:
      - do: 复位该网口；复位无效则安排整机重启
        severity: service-affecting          # 沿用现有严重度枚举与闸门语义
        fix_side_effects: 需要短暂中断训练任务
    refs:                                    # 先验层指针，不复制内容
      - references/error-code/roce-family.yaml
    related: [hw-hbm-ecc-001]
    source: postmortems/inbox/2026-11-roce-flr.md
    last_verified: 2026-11-20
```

五条设计决定，各附理由：

1. **签名条目放 `knowledge/` 不放 `references/`**。签名到动作是检索目标本体（要进候选、进使用记录、进评测）；`references/` 是与命中无关的先验层。器件事实、工具页面、各层日志位置这类背景仍走 to-reference 沉淀到 `references/`，词条类型不新增。
2. **读侧视图归一到公共最小字段**。`_index/hardware__link.list` 的行仍是 `id/category/title/symptoms 首条/sig/tok/compat/tags/score`，其中 `symptoms 首条` 取条目的 `symptoms_first`、`sig` 取 `signature.primary` 的字面分支——reader 一行不改，语义迁就发生在域包的写作约定里。
3. **重场景仍走 case**。多步时序排障（如渐进劣化后掉卡）允许域包内放叙述式 case，本体用软件 schema、放同一 `knowledge_roots`；索引视图同列共存，groom 时再甄别。
4. **微架构（A2/A3/A5）放条目字段，不拆目录**。多数硬件故障家族跨代存在（RoCE 链路误码三代都有），差异在寄存器名、命令参数、动作细节，用条目级 `platforms` 字段键控动作分支即可；按代拆 namespace 会把同一家族撕成多份，签名查重与家族聚合都变难。只有某代专属器件才值得单开家族表。这与仓里既定的「平台差异是字段级差异」决定同构。
5. **`sample_log` 必填且为列表：每条签名附真实命中的日志原文，一格式一样本、追加不删除**。签名正则错了不会报错，只会永远静默不命中——那条知识等于不存在，且无任何反馈。样本回放让 CI 在写入时做机械验证（每个样本至少被 primary 或 fallback 之一命中，不中即红），把「这条签名将来真的能命中」从写的人有信心变成机器验证过。列表化是为了跟随固件换代：格式漂移时不覆盖旧样本，追加新格式样本并让正则增加分支，新旧分支各有样本可回放，老固件客户的旧格式日志仍可命中。样本同时是评测（eval）的最小夹具。样本来源是定位现场贴回日志里剪的一段（脱敏后），写入者手里本来就有，成本几乎为零；列表不进读侧视图、不占检索 token 账。注意它防的是「写入即死」；固件换代后的失配发现靠 5.5 的复核信号，刷新靠沉淀管线（新案例来时追加样本、改正则、更新 `last_verified`），三者各管一段。
6. **`cause` 必填、`symptoms` 可选：真实数据的症状与根因都有落点**。真实硬件案例的症状面很宽（`npu-smi` 状态、`dmesg`、应用层报错各不相同），`symptoms` 列表承载完整症状枚举供验证阶段比对，读侧视图仍只取首条；`cause` 用一句话写该故障模式的成因机制，它是同族多条目的分界线（EI0002 的四种可能成因就是四条目的拆分依据），也是 groom 判定「两条是否同一故障模式、能否合并」的主要输入。根因不进检索键、不进读侧视图；但丢了它，沉淀闭环里复盘得出的结论就无处落，样例表评审中发现的正是这个缺口，由此补入。

### 5.4 流程面（诊断侧）：域分派与回落

diagnose 的第一步从「定 workload_type 与性质」改为三步，改动集中在 skill 正文与路由聚合产物。图 2 是诊断侧的分派流程图：两个菱形是判断点（证据归哪个域、签名是否命中）；实线是主路径，硬件表未命中时走「回落」边回到软件域流程继续排查，而不是当作硬件已排除。

```mermaid
flowchart TD
    A["工程师粘贴现场证据"] --> B["判域<br/>按 dispatch_priority 逐域比识别签名"]
    B -->|"命中硬件域"| C["定层级<br/>chip / board / server / link / power / cluster"]
    B -->|"未命中任何域"| F["软件域默认流程<br/>行为与现状一致"]
    C --> D["按层级整表加载家族表"]
    H["推导提名<br/>按层级追加伴生检查项"] -.->|"只增加要验证的东西"| D
    D --> E{"签名命中？"}
    E -->|"命中"| G["取动作<br/>过 severity 闸门"]
    E -->|"未命中（回落）"| F
    G --> Z["候选 → 验证 → 建议<br/>验证先于交付"]
    F --> Z
```

三步各做什么：

1. **判域**：按 `dispatch_priority` 从高到低，读各域 `triage_fragment` 的域识别签名（正则 match 粘贴内容的工具输出、错误码、日志行）。命中硬件域 → 输出一句「已按硬件域（层级：<layer>）继续」并加载该域的流程附录；未命中 → 落默认域，行为与现状一致。
2. **硬件域内流程**：先定层级（芯片/板/整机/链路/供电，从证据与工程师问答定），再按层级整表加载对应家族表查签名，命中即取动作；**候选全未命中 → 回落软件域默认流程**并记 trace。回落是硬行为，写进流程附录，防止过宽的签名把软件问题吸进硬件域。
3. **推导提名**：候选生成后、验证前，若域声明了 `derivation_rules`，按 `layer` 追加伴生检查项与候选（如「层级=链路 → 伴生查对端 RoCE 计数器」）；提名只增加要验证的东西，不改变「验证先于交付」的闸门。

severity 闸门原样沿用：硬件动作同样分 `benign` / `service-affecting` / `data-loss-risk`，`data-loss-risk` 只给停机保现场指令。trace 增加可选字段 `domain`，仅域分派发生时写入。

### 5.5 流程面（沉淀与演进侧）：模板接入与信号声明

- **to-postmortem**：intake 时先判域（问一句，或复用路由契约的签名从内容自动判——同一张签名表两处消费，这是注册表最省的一处复用）；命中硬件域则换用域包的录入模板，字段为：现象签名 / 器件层级 / 贴回的日志摘录 / 命中的条目 id 或新签名 / 动作与结果 / 是否复发。草稿仍进 `postmortems/inbox/`，人审、PR、升格流程一行不动；升格目标由内容决定（签名条目或 references 词条）。图 3 是沉淀侧的数据流图：判域只影响用哪份模板，模板之后的闸门完全共用。
- **to-reference**：不改动。硬件先验用现有 platform-fact / tool / error-code 词条类型，加域标签进 `tags`。
- **evolve-check / self-evolve**：主干扫注册表各域的 `signals_file`。硬件域的信号声明样例：同一 `id` 命中 ≥3 次且事后确认动作无效 → 该条目标记退化；`last_verified` 超过阈值 → 提请复核；家族近期有同类工单但该条目无命中记录 → 提请复核（这条要 agent 把工单主题与条目关联，是语义判断，**强度为约定**，靠 groom 周期执行，不写成硬门——「该命中时没命中」无法被自动准确发现，是本方案的已知边界）。信号格式沿用 `proposals/signals/` 的记录格式，只增声明文件不增消费逻辑。

```mermaid
flowchart LR
    A["定位收尾"] --> B["判域<br/>问一句，或按识别签名自动判"]
    B -->|"硬件域"| C["硬件录入模板<br/>签名 / 层级 / 日志摘录 /<br/>命中条目或新签名 / 动作与结果 / 是否复发"]
    B -->|"软件域"| D["现有叙述模板<br/>不改"]
    C --> E[("postmortems/inbox/<br/>草稿")]
    D --> E
    E --> F["人审 + PR<br/>闸门与软件域相同"]
    F --> G{"升格目标"}
    G -->|"签名或新家族"| H["并入硬件家族表"]
    G -->|"先验事实"| I["references 词条"]
    H --> J["主干重建索引与读侧视图"]
    I --> J
```

### 5.6 CI、生成物与校验

| 项 | 产物/脚本 | 状态 |
|---|---|---|
| 域注册表校验 | `scripts/check_domains.py --check`（新）：default 唯一、路径存在、根目录互斥、分片格式合法 | 新增，进 kb-checks |
| 签名查重 | `scripts/check_signature_dedup.py --check`（新）：新条目签名的规范化哈希与全库冲突即非零退出 | 新增，进 kb-checks |
| 签名样本回放 | `scripts/check_signature_sample.py --check`（新）：每条签名的 `sample_log` 列表非空，且每个样本能被 `primary` 或 `fallback` 至少之一命中，否则非零退出 | 新增，进 kb-checks |
| 域 schema 校验 | `rebuild_generated.py` 扩展：按注册表逐域加载 `entry_schemas` 校验本体字段 | 改造现有脚本 |
| 读侧视图 | 重建 job 按注册表的 `knowledge_roots` 扫描，产物落 `knowledge/_index/hardware__<layer>.list` | 改造现有聚合，策略不变（生成物归主干） |
| 路由聚合 | `triage-tree.d/40-hardware.yaml` 进现有 merge=union 聚合，产物重建方式不变 | 只加一个源文件 |
| 容量线 | `index_read_cost.py` 增加表型视图一条账（table-first 整表加载的实读 token），软/硬线沿用 `metrics/gates.yaml` 机制 | 改造现有脚本 |

测试按[测试跨平台](../docs/spec/test-portability.md)判定；评测（eval）侧补一小批 golden 样本：签名 → 期望命中的条目 id，断言确定性强，走现有 top-3 命中断言。

### 5.7 用户体验

工程师侧的体验按两次接触写：诊断中与沉淀时。

**诊断中（硬件域命中后）**：

- 会话开场多一句域声明：「已按硬件域继续，层级判断为链路；如果判断不对请直接说」。层级错了工程师一句话就能纠正，纠正结果写进 trace。
- 采集请求按层级分组、整段可复制：一次给出该层的 `evidence_commands` 清单与对应日志位置（如整机层 → BMC SEL 导出命令），不逐轮追加索要。
- 输出的动作表带来源：动作来自哪个条目 id、`last_verified` 是什么时候、severity 与副作用。未命中时明确说「硬件表未命中，已回落软件域排查」，不假装硬件已排除。
- 日志裁剪纪律沿用：只请工程师贴签名命中的日志段与命令输出尾部，不请整份 BMC 日志。

**沉淀时**：

- 硬件定位收尾，agent 按录入模板问六个字段（见 5.5），工程师多数情况只需确认命中的条目 id 或口述新签名；草稿产出后给一句「已进 inbox，人审通过后新签名行并入家族表」。
- 查表优先意味着多数沉淀是「往表里加一行」，to-postmortem 的叙述负担在硬件域明显低于软件域——这是数据面选择带来的结果，不是流程简化。

**面板**：trace 列表在 `domain` 字段存在时显示域名标签（如 `hardware`），缺省不显示；诊断详情页的动作表按条目 id 链接到家族表文件。不做按域着色等视觉工程，留待插件包一并考虑。

### 5.8 DSH 插件承载

插件承载**能力，不承载知识**。硬件域知识 YAML 全部留在仓里走 PR 与演进闭环；插件包提供三样东西：

1. **域流程附录 skill**：硬件域的流程附录（层级判断指导、采集请求话术、回落规则）以插件 skill 分发，路由命中硬件域时按需加载。
2. **采集适配工具（后续）**：只读封装 `npu-smi` / `ascend-dmi` / 日志裁剪的主机工具，输出对齐 `evidence_commands` 的结构；对应非目标 1，契约已预留，实现不在本次。
3. **面板域标签**：`domain` 字段的展示与过滤。

这样分的好处：无仓部署可装插件获得公开方法论的硬件附录与（将来的）采集能力；有仓部署插件只是挂载点。私有数据永不进插件，插件可独立发版。

## 替代方案

每个方案写清好在哪、代价是什么、为什么不选。

1. **另起 diagnose-hardware skill，硬件域自成一套闭环**。好在硬件流程可完全按自己的形态写，不受软件骨架约束。代价：诊断闭环、trace 归因、severity 闸门、沉淀与演进全部复制一份，两侧漂移后误诊归因（case 错还是执行错）失去共同参照。不选；骨架共用 + 域附录已覆盖形态差异。
2. **硬件签名表放 `references/`**。好在不用动索引与候选机制，error-code family 表类型现成。代价：先验层不参与路由，签名表失去候选地位、使用记录与评测入口，表退化无人观测。不选。
3. **扩展软件 case schema，加硬件可选字段**。好在只有一个 schema，校验器不用改。代价：核心 schema 被单个域的语义撑大，`evidence_commands`/`layer` 对软件域是永久噪声；症状词表与签名语义在 quickly_check 里继续混装。不选；域包声明文件解开了这个耦合。
4. **根因推理引擎（形式化推导确诊）**。好在硬件域层级结构确实适合形式化。代价：违背知识底座词法可 diff 的边界；推导链不可审，误诊无法归因；规则库膨胀后等价于把语义层搬进底座。不选；推导提名（5.4 第 3 步）保留了形式化的收益部分。

## 代价与缺点

分条写，含承认的部分。

- **间接层成本**：注册表加一跳，主流程多一次文件读取与判域分支；软件域单次诊断多读一份 `domains.yaml`（约 30 行）。换来的是后续每个新域零骨架改动。
- **视图归一的语义迁就**：读侧视图的 `symptoms 首条`/`sig` 来自硬件条目的近似字段，筛选语义比软件 case 略弱；由域包写作约定约束，且 table-first 档位下筛选本来就退居其次。
- **签名 regex 会漂移**：同一错误码在不同固件版本的日志格式可能不同，因此主正则之外必须保留第二组正则，并按 `last_verified` 定期复核；`sample_log` 回放只防「写入即死」，防不了写入之后的格式漂移。缺维护的后果是漏匹配（落回软件域），表现为诊断变慢而非误诊——失败方向安全，但不易察觉，依赖 5.5 的复核信号来发现。
- **`common/` 拆分是人工甄别**：现有中断类 case 里偏硬件的内容要逐条判归属，规则写不出，只能作为接入的第一个真实任务执行，本文不预设条数。
- **表型容量账没有实测数**：整表加载的 token 消耗需在首批家族表落地后实测，软/硬线数值届时按 `metrics/gates.yaml` 机制补，现在不定数。

## 依赖与新增的运维工作

依赖：无前置提案；`rebuild_generated.py` 的改造与主干重建 job 现有机制兼容。DSH 插件部分（5.8）依赖插件化方向的包分发形态落地，但其缺位不阻塞 P0/P1（见下表）。

上线后新增的人盯事项：家族表的 `last_verified` 复核（信号已自动报，人只需处置）；推导规则的规则数预算（初始约定 ≤30 条，超线先合并规则；预算线放 `metrics/gates.yaml` 还是包内约定，见未决问题）。

## 分阶段落地

| 阶段 | 内容 | 完成判据 |
|---|---|---|
| P0 | `domains.yaml` + 路由契约 + 签名条目 schema + 首批家族表（含 `common/` 拆分） + 域校验与签名查重进 CI | 目标表前两行的确认方式通过 |
| P1 | 沉淀模板接入 + 信号声明 + 重建与容量账改造 + golden 样本 | 目标表第三、四、五行通过 |
| P2 | 推导提名 + DSH 插件（附录 skill / 面板标签） | 提名位置在声明的域生效、缺省域零变化 |

P0 与 P1 可并行开发，P2 依赖 P0 的 schema 定稿。

## 未决问题

本节不构成实现依据。

1. 推导规则预算线（规则数上限怎么定、超了怎么办）的落点：`metrics/gates.yaml` 按域配，还是先写进域包文档作约定。倾向后者，跑出数据再升格。
2. `common/` 拆分的归属判定由谁复核：本提案只要求拆分留痕（每条迁出内容在 PR 里写判断依据），不设新评审角色。
3. 硬件域 golden 样本规模：`sample_log` 字段使每个签名条目自带一条最小夹具，首批样本量问题部分消解；是否仍需独立的端到端 golden 样本（完整会话输入 → 期望命中），待 P0 首批家族表落地后按家族数定。
4. `dispatch_priority` 出现并列时的裁决顺序：当前约定不允许并列（CI 拒绝），若将来需要有序多域再引入 tie-break 字段。
5. 指标/趋势型硬件场景的数据面形态：训练渐进变慢、降频、温度爬升、带宽衰减这类问题没有可检索的日志签名，证据是数值快照或趋势对比，签名条目对它们无对象。预计硬件域数据面最终需要第二种条目类型（指标断言 + 阈值/对比判据 + 动作），形态上接近软件域 performance 性质；但**本次不预先设计**——待回落样本聚类中趋势类聚成一簇再立型，避免在没数据时臆测 schema。

## 先例

只作参考，不作动机。

- Linux 内核的 `hwmon`/`netdev` 驱动按器件层级组织 sysfs 接口：结构化证据路径按层级归属，与本提案的 `layer` 维度同构。
- 数据库领域的故障管理文档（如 PostgreSQL 的 WAL 与存储故障排查章节）普遍采用「错误标识 → 采集命令 → 动作」表式结构，叙述式 case 仅用于多步时序问题——与本提案的 case-first / table-first 分档同型。
