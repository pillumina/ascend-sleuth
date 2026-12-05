# 提案：昇腾硬件问题域以域包形态接入

状态：提议（2026-11-25 初稿；2026-11-25 补图；2026-12-04 按评审收敛：判域签名进注册表、条目一条一文件、样本门分级、既有约定只改两处。批准后在此补决议链接）。

读者：要决定这项改动做不做的人。动手前读 [设计原则](../docs/spec/design-principles.md) 与 [case schema](../docs/spec/case-schema.md)。只跑软件域诊断的使用者与知识整理者不受影响，不必读。

本文用到的词，首次出现定义一次：

- **问题域**：按证据来源划分的诊断分区。软件域的证据是框架日志、报错栈、profiler 数据；硬件域的证据是 `npu-smi`、`ascend-dmi`、BMC/OS/device 日志、错误码。域与负载类型（训练/推理）正交：掉卡这类问题不分训练推理。
- **域包**：一个域的全部材料——知识根目录、条目 schema、录入模板、信号与规则文件——的集合，整体可插拔。
- **域注册表**：仓库根的文件 `domains.yaml`，登记每个域的声明字段，是主流程感知域存在的唯一入口。
- **签名条目**：硬件域的知识单位。一条可检索的证据签名对应一张动作表。
- **判域**：诊断第 1 步按各域声明的签名判断这段证据归哪个域。判域未命中任何域即落默认域（软件域），下文称回落。
- **层级**：硬件故障的器件位置，取值 chip、board、server、link、power、cluster。
- **域流程附录**：硬件域命中后加载的流程说明，放 `skills/diagnose/references/hardware-flow.md`。
- **索引文件**：由重建脚本从条目生成、一行一条的清单。检索时先读它，命中后再读条目本体。

## 动机

硬件问题现在没有自己的知识组织。与硬件相关的内容散在 `knowledge/common/` 的中断类 case 里，namespace 按软件视角切分，硬件专属的证据形态（错误码表、`npu-smi` 输出、BMC 日志位置）没有归属。当前代价有四项：

1. **现有字段承载不了**。软件 case 的核心字段（symptoms、quickly_check、按 workload 与 platform 分支的 diagnosis）面向假设检验；硬件知识的核心是签名到动作的查表。硬套 case 的结果是把签名塞进 quickly_check 的正则分支，把采集命令写进 diagnosis 正文。
2. **路由不认硬件维度**。`triage-tree.d/` 的三个分片按中断、精度、性能分；硬件签名（`hiccc`、`npu-smi` 错误码）混在中断的症状词里，与软件问题抢同一条分支，没有先后可言。
3. **沉淀模板错配**。to-postmortem 的模板按「现象、排查路径、根因、修复」的叙述结构写；硬件定位多数是「贴日志、命中签名、执行动作、确认恢复」，值得沉淀的是新签名行与动作是否有效。
4. **演进信号不分域**。同一签名多次命中但动作无效，是硬件表维护的核心负反馈；现有 evolve-check 的触发条件没有按域声明的位置，硬件表的退化只能靠人记。

## 目标

做完之后，下面五件事成立，每条给一条可执行的确认方式。

| 变化 | 确认方式 |
|---|---|
| 硬件证据进会话即按硬件域走 | 粘贴一段含 `EI0002` 与 `Heartbeat Lost Occurred` 的日志：agent 第一步输出「已按硬件域继续，层级判断为链路」，候选全部来自 `knowledge/hardware/`。粘贴普通框架报错则输出与现状一致 |
| 硬件知识按签名查表组织 | 条目一条一文件 `knowledge/hardware/<layer>/<id>.yaml`；索引文件 `knowledge/_index/hardware.list` 与 `hardware__<layer>.list` 由重建产出；命中后只读命中条目的本体 |
| 签名附真实样本且可回放 | `python3 scripts/check_signature_entry.py --check`：`verified: true` 的条目缺样本、或样本不被 `signature` 的正则命中时非零退出 |
| 命中与结果可结算 | 三条验收案例各产生一条 `feedback.case`（值为条目 id）；`python3 scripts/settle_trace_feedback.py` 能结算到条目，`kind: case` 的使用计数增加 |
| 软件域零感知 | 装硬件内容前后各跑 `python3 scripts/rebuild_generated.py --check`：生成物 diff 只新增 `hardware` 视图，现有视图逐字节不变；现有 `eval/golden` 全绿、命中位置不变 |

## 非目标

下面九件本来可以做，这次明确不做，各写理由。

1. **不做本机只读采集适配器**。少量场景可以直接在客户机跑 `npu-smi`，主流场景仍是工程师贴回输出与日志。扩展点在数据面预留（`evidence_commands` 的 `side_effect`），实现不在本次范围。
2. **不另起 diagnose-hardware skill**。复制诊断流程、trace 归因与 severity 闸门，必然漂移。改法是共用骨架加域流程附录。
3. **不做根因推理引擎**。推导提名只追加候选与检查项，永不确诊；形式化推理链违背知识底座保持词法的边界（[设计原则](../docs/spec/design-principles.md) 原则三）。
4. **不改 trace 必填 schema**。顶层 `domain` 是可选字段，仅判域发生时写入，缺省即软件域；面板与归因脚本对缺省值向后兼容。
5. **不动软件 case 与 references 层**。`case-schema.md` 的核心字段与 `references/` 的词条类型不因本提案修改；硬件条目的 schema 由域包声明文件给出。
6. **不为硬件域新增评审环节**。域名录进 CODEOWNERS 归属即可；P0 期间硬件目录单签，双签等有第二个懂硬件的人再定。
7. **不拆 `common/`**。迁移一条硬件 case 等于重写一条签名条目；P0 的种子条目从公网案例重写，`common/` 里偏硬件的 case 原样留着，命中时互指。
8. **不做独立的硬件 golden 与 holdout 封存**。`sample_log` 的回放已经是机械断言；端到端只做 P0 三条案例的手工核对。某层签名稳定 3 个月后再挑 3–5 条进 holdout。
9. **不让注册表校验与签名查重变成 CI 红门**。注册表检查并进唯一的域校验脚本；两条记录特征相同时只提醒。

## 方案

方案分四层写：注册表（5.1）、数据面（5.2）、检索（5.3）、流程（5.4–5.6），最后一节是改造清单与回滚（5.7–5.8）。

### 5.1 主流程与域的全部接触点

主流程对域的全部认知压缩为一句话：**读 `domains.yaml` 拿一个域的声明，在四个固定位置消费它**。四个接入点是枚举的，域不得发明新位置：

| 接入点 | 主流程问的问题 | 域声明给什么 | 本期 |
|---|---|---|---|
| 判域 | 这段证据归哪个域？ | `dispatch_signatures` | P0 |
| 索引轴 | 这个域的条目按哪一列分片？ | `knowledge_roots` + 条目 `category` 的取值集 | P0 |
| 沉淀模板 | 这个域的复盘按哪份模板写？ | 域包内的模板文件 | P1 |
| 演进信号 | 这个域的退化信号在哪声明？ | 域包内的 `signals.yaml` | P1 |

新需求放不进这四个位置时，先过 ADR 再动骨架；这是注册表不退化成插件运行时的边界。

判域签名放注册表，不放 `triage-tree.d/`。理由是两种语义不同：判域判归属，症状词判性质。混进同一个聚合产物后，改症状词的人要同时维护域识别，还会出现识别命中、性质词表却不认的中间状态。代价是开场多读一份约 20 行的文件。

### 5.2 注册表

仓库根新增 `domains.yaml`（tracked，进 PR）。只保留 P0 用得上的五个字段：

```yaml
# domains.yaml —— 域注册表；主流程感知域的唯一入口
domains:
  - name: software              # 默认域；未命中任何域时落这里
    default: true
    knowledge_roots:            # 索引契约的扫描根，互不重叠
      - knowledge/training/
      - knowledge/inference/
      - knowledge/common/
    entry_schema: docs/spec/case-schema.md
    dispatch_signatures: []     # 默认域不判域

  - name: hardware
    knowledge_roots:
      - knowledge/hardware/
    entry_schema: knowledge/hardware/_meta/entry-schema.yaml
    dispatch_signatures:        # 只放错误码、异常签名、崩溃行；命令名不进
      - '(?i)hicc\[\d+\].*FLR'
      - '(?i)EI0002.*Notify register times out'
      - '(?i)dcmi module initialize failed.*-8005'
```

`check_signature_entry.py` 校验这份文件：恰好一个 `default: true`；每个 `knowledge_roots` 指向存在的目录且互不重叠；`dispatch_signatures` 能编译。`dispatch_priority`、`retrieval_profile`、`signals_file`、`derivation_rules` 等字段等有第二个消费者再加——现在只有硬件一个非默认域，加了字段没有人读。

### 5.3 数据面

一条目一文件，目录层是层级，沿用 case 树的形状：

```
knowledge/hardware/
  _meta/entry-schema.yaml       # 域声明：层级取值集、必填字段、样本规则
  link/hw-roce-flr-001.yaml
  server/hw-drv-install-n8005-001.yaml
```

文件内沿用 case 文件的 `cases:` 结构，换来三处零改动：id 唯一性检查、结算查找、使用计数。这三处都按 `doc["cases"][0]` 读（`scripts/settle_trace_feedback.py:54`、`scripts/build_index.py:453`）。

```yaml
family: 链路-RoCE 异常
cases:
  - id: hw-roce-flr-001
    category: link                  # 索引轴；取值集由 entry-schema.yaml 声明
    title: RoCE 网口 FLR 复位导致集合通信超时
    verified: true                  # false 的条目不判域、不查表、不进视图
    signature:
      primary: '(?i)hicc\[\d+\].*FLR'
      fallback: '(?i)roce.*(link ?down|carrier lost)'
    symptoms:
      - hicc 日志报 FLR
      - 集合通信 AllReduce 超时
      - npu-smi 网口状态 down
    cause: RoCE 网口发生 FLR 复位，链路瞬断导致对端心跳丢失
    platforms: [A3-910C]
    sample_log:
      - |-
        [2026-11-18 03:12:44] hicc[0123] hcc interface flr start, dev 5, bdf 0000:C1:00.0
    evidence_commands:
      - cmd: 'hccn_tool -i {npu_id} -roce_signal'
        side_effect: none
      - cmd: 'dmesg -T | grep -iE "roce|flr"'
        side_effect: none
    actions:
      - do: 复位该网口；复位无效则安排整机重启
        severity: service-affecting
        fix_side_effects: 需要短暂中断训练任务
    refs: [references/error-code/roce-family.yaml]
    related: [hw-hbm-ecc-001]
    source: postmortems/inbox/2026-11-roce-flr.md
    last_verified: 2026-11-20
```

字段规则，五条决定各附理由：

1. **`verified` 分级管住样本门**。`verified: true` 要求 `sample_log` 非空，且 `primary` 与 `fallback` 各有至少一个样本能被命中；`verified: false` 允许空样本，只报 warn，但条目不出现在视图里、不参与判域与查表。理由：公网来源里有一部分只有命令没有连续日志行，一律要求样本会让它们进不了库，而库外没有复核队列。
2. **正则写法写死在域声明里**。大小写用 `(?i)` 写在正则内，匹配用整段文本的 `re.search`（`re.S`）。理由：日志大小写混写、跨行，逐行匹配会漏掉落点在第二行的签名。
3. **`signature.primary` 与 `fallback` 是两代日志格式的两个分支**。`sample_log` 按格式追加、不删除：固件换代时旧样本留着，新样本追加，两个分支各有样本可回放。理由：签名写错不会报错，只会一直不命中，也没有任何提示，那条知识等于不存在。
4. **`cause` 必填、`symptoms` 可选**。`cause` 一句话写成因机制，是同族多条目拆分与合并的主要依据；`symptoms` 承载完整症状枚举，验证阶段比对用。索引文件只取 `symptoms` 首条。
5. **`platforms` 不匹配不排除**。缺省视为跨平台；写了平台而未匹配时，动作照给，附一句「该动作仅在 X 验证过」。理由：排除等于把工程师退回零信息，与「平台差异是字段级差异、软匹配只降置信」的既定约定一致。

条目的身份与 `references/` 的分工：`references/error-code/` 是错误码的事实（含义、平台、可能原因），签名条目是动作。条目 `refs` 单向指过去，错误码表里不加正则；同一个码出现两处时先判是否该合成一条。

### 5.4 检索

签名条目按层级分片，但层级是展示轴，不是过滤轴。检索分两段：

1. 读索引文件 `knowledge/_index/hardware.list`（每层一份 `hardware__<layer>.list` 同源），一行一条：id、层级、title、`signature` 的正则、tags（家族）。对粘贴内容逐条 `re.search`，得到命中集合。
2. 只读命中条目的本体，取 `evidence_commands`、`actions`、`symptoms` 与 `platforms`。

为什么不让层级做过滤：层级判错时过滤的失败方向是必然未命中，然后退回软件流程，且不给提示。用户看到的是「硬件已排除」，实际只是表选错了。层级保留两个用途——采集命令按层分组、推导提名按层追加伴生检查项（P2）。

视图的列沿用软件域索引文件的列（`id/category/title/symptoms/sig/tok/compat/tags/score`），`category` 装层级，`sig` 装正则原文。视图格式不变，改的是生成端：`collect()` 按域分支出硬件行。

容量统计放 P1：P0 先量三条真实案例一次诊断实际读进来多少 token，有数再按 `metrics/gates.yaml` 的机制接线。内容上限先按每层 30 条作为约定，超线再定拆分方式。

### 5.5 诊断侧：判域、层级、回落

diagnose 第 1 步从「定负载类型与性质」改为三步：

1. **判域**。读 `domains.yaml`，对粘贴内容逐域跑 `dispatch_signatures`。命中硬件域 → 输出一句「已按硬件域继续，层级判断为链路；判断不对请直接说」，加载域流程附录；未命中 → 落默认域，行为与现状一致。
2. **定层级**。从证据与工程师回答里定层级，写进 trace。层级不参与过滤，定错只影响命令分组与推导项。
3. **查表**。两段式命中即取动作；全未命中则回落软件域流程并记 trace，明确说「硬件表未命中，已回落软件域排查」，不假装硬件已排除。

判域是声明，不是锁定：证据与判域冲突时以证据为准并改判；每次判域与改判各记一条 trace（`action: triage`，字段 `domain` 与 `domain_source`，取值 `signature`、`user`、`corrected`、`fallback`）。顶层 `domain` 记会话最终归属，缺省不写。

severity 闸门原样沿用，并补一条：条目有多个动作时取最严一条；任一条是 `data-loss-risk` 就只输出「停训练、保留现场、通知 owner」，同条目其它动作不输出。

### 5.6 沉淀与演进

- **to-postmortem**：判域优先级为 trace 里已有的 `domain`、问一句、签名自动判只作提示。命中硬件域换用硬件录入模板（现象签名、层级、日志摘录、命中条目或新签名、动作与结果、是否复发），草稿仍进 `postmortems/inbox/`，人审、PR、升格一行不动。
- **to-reference**：不改。硬件先验用现有 platform-fact、tool、error-code 词条类型，域标签进 `tags`。
- **反馈写入（P0）**：查表命中后写 `feedback.case`（条目 id）与 outcome，使用记录复用 `kind: case`。这是退化信号的数据源，不写入则「同一签名命中 ≥3 次且动作无效」永远为 0。
- **信号（P1）**：主干扫各域的 `signals_file`。硬件域的初始三条：同一 id 命中 ≥3 次且确认动作无效、`last_verified` 超过 3 个月、该层近期有工单但条目无命中记录。前两条机械可判，第三条是语义判断，强度为约定，靠 groom 周期执行。

复核周期：`last_verified` 3 个月或以固件、驱动版本变更为触发；负责人具名，否则信号没人处置。

### 5.7 改造清单

评审面是这张表。每一行写清改哪个位置、行为怎么变、用什么命令验。

| 文件 | 位置 | 行为变化 | 验收命令 |
|---|---|---|---|
| `domains.yaml`（新） | — | 注册 software 与 hardware 两域，五个字段 | `python3 scripts/check_signature_entry.py --check` |
| `knowledge/hardware/`（新） | — | `_meta/entry-schema.yaml` 加 P0 种子条目 | 同上 |
| `scripts/check_signature_entry.py`（新） | — | 校验注册表、条目 schema、`verified` 分级与样本回放；同形签名报 warn | 同上 |
| `scripts/_entry.py` | `namespace_of`、`category_dir_of` | 域根下第一层是索引轴：`hardware/link/x.yaml` 折成 ns `hardware` | `python3 scripts/rebuild_generated.py --check` |
| `scripts/build_index.py` | `collect()`（:142） | 按注册表分域；硬件行取 `signature` 正则、`category` 取层级、`tags` 取家族；未 verified 不入视图 | 同上 |
| `scripts/build_index.py` | `dir_category_problems()`（:544） | 硬件目录与 `category` 对齐校验按域声明 | 同上 |
| `scripts/verify_case_draft.py` | `--all` 的扫描（:337） | 跳过非默认域的根，硬件条目由域校验脚本负责 | `python3 scripts/verify_case_draft.py --all` |
| `scripts/settle_trace_feedback.py` | `_find_case`（:169） | 零改动：沿用 `cases:` 结构后已能扫到硬件条目 | 造一条带 `feedback.case` 的 trace，跑结算 |
| `skills/diagnose/SKILL.md` | 第 1 步 | 加判域、定层级、回落与 trace 写法 | 三条验收案例手工核对 |
| `skills/diagnose/references/hardware-flow.md`（新） | — | 域流程附录：层级判断、采集清单、动作输出格式 | 同上 |
| `diagnosis_state.yaml.example` | 顶层字段 | 加 `domain` 的说明；`verify_trace_status.py` 自动认 | `python3 scripts/verify_trace_status.py --all` |

改造清单里没有 `triage-tree.d/` 与 `build_triage_tree.py`：判域签名在注册表，路由聚合不动。

### 5.8 三条验收案例与分阶段

P0 的验收跑三条真实案例，各覆盖一个层级，来源都是官方文档或官方仓库里的真实工单。

| 案例 | 层级 | 来源 | 要验的日志特征 | 命中后给的动作 |
|---|---|---|---|---|
| EI0002 通知等待超时、对端心跳丢失 | link | [ascend/pytorch 官方排障文档](https://github.com/ascend/pytorch/blob/master/docs/zh/user_guide/troubleshooting/troubleshooting_cases/HCCL_timeout.md) | `EI0002 ... Notify register times out`、`Heartbeat Lost Occurred` | 先判对端进程退出还是链路断链，再复位网口 |
| 驱动与固件版本不配套，`npu-smi` 取不到设备 | server | [昇腾官方故障案例库](https://www.hiascend.com/document/caselibrary/detail/topic_0000002234570040)、[ModelArts 事件处理建议](https://support.huaweicloud.com/trouble-modelarts/modelarts_13_0325.html)、[CCE NPU 故障处理](https://support.huaweicloud.com/usermanual-cce/cce_10_10181.html) | `init devmanager failed`、`DCMI API failed`、`NpuDriverFirmwareMismatch` | 查 `npu-smi info -t board -i 0` 的 Compatibility，按配套关系重装 |
| 芯片持续 Critical（80F38003、8F19800C） | chip | [CANN 仓库 issue #473](https://gitcode.com/cann/infrastructure/issues/473) | `80F38003`、`TaiShan Core Hang Critical Alarm` | 隔离该卡、保留现场、申请检修 |

三条都满足「日志原文可剪录、来源可核对、覆盖不同层级」。第二条把三份官方文档合成一条：案例库给现象与命令，ModelArts 文档给告警名与处理步骤，CCE 文档给驱动异常的具体日志关键字。


| 阶段 | 内容 | 完成判据 |
|---|---|---|
| P0 | 注册表、域校验脚本、种子条目与 `_meta`、索引与草稿校验两处例外、判域与域流程附录、`feedback.case` 写入、三条验收案例 | 目标表五行全部通过（第五行是 P0 的门） |
| P1 | 沉淀模板、信号声明、容量统计、使用记录与面板域标签、golden 骨架 | 复盘用硬件模板产出草稿；退化信号能报出条目；容量统计接进 `metrics/gates.yaml` |
| P2 | 推导提名、DSH 插件承载（附录 skill 分发、采集工具） | 提名位置在声明的域生效，缺省域零变化 |

回滚：删 `domains.yaml` 里的 hardware 一项，删 `skills/diagnose` 的判域段，软件域回到现状。两个共享脚本的例外在没有硬件条目时不产生行为，保留即可。

## 替代方案

1. **另起 diagnose-hardware skill，硬件域自成一套流程**。好在流程完全按硬件形态写。代价是诊断、trace 归因、severity 闸门、沉淀与演进全部复制一份，两侧漂移后误诊归因（case 错还是执行错）失去共同参照。
2. **签名表放 `references/`**。好在不动索引与候选机制，error-code 表类型现成。代价是先验层不参与路由，签名表失去候选地位、使用记录与评测入口，表退化无人观测。
3. **扩展软件 case schema，加硬件可选字段**。好在只有一个 schema。代价是核心 schema 被单个域的语义撑大，`evidence_commands` 与 `layer` 对软件域是永久噪声，症状词与签名语义继续混装。
4. **把硬件做成第四个性质，不建注册表**。好在零新文件、复用现有聚合。代价是性质层不知道自己在哪种负载类型下，硬件表会被训练与推理各扫一遍；判域没有声明处，只能写进 skill 正文，第二个域出现时再拆一次。注册表用一个写点换掉这三件事，成本是开场多读 20 行。

## 代价与缺点

- **判域多一次读取**：软件域每次诊断多读约 20 行的 `domains.yaml`，并用一组正则跑一遍粘贴内容。
- **视图归一的语义迁就**：索引文件的 `category` 列装的是层级、`sig` 列装的是正则原文，与软件域的同名列语义不同；读的人要知道自己在读哪个域的视图。
- **一条目一文件失去家族全貌**：要看一个家族的所有条目，得靠生成视图或 `grep family:`；换来的是新条目不进合并冲突、id 等于文件名。
- **签名正则会漂移**：同一错误码在不同固件版本下格式可能不同，`sample_log` 回放只防写入即死，防不了写入之后的漂移。缺维护的后果是漏匹配、落回软件域，表现为诊断变慢。
- **容量统计没有实测数**：全量扫描的 token 消耗要在种子条目落地后实测，P0 不预设线。
- **「软件域零感知」只能验到生成物与 top-3**：诊断是 LLM 跑的，replay 不保证逐字节一致。目标表写的是两条机械可验的确认方式，不是输出逐字节相同。
- **回滚依赖一个文件里的一行**：硬件的全部接入点由 `domains.yaml` 的那一项触发；但注册表本身新增了根目录约定，回滚后 `knowledge/hardware/` 仍是无人读的目录，需要人工删或留。

## 未决问题

本节不构成实现依据。

1. **推导规则的预算线**（P2）：规则数上限放 `metrics/gates.yaml` 还是域包文档作约定。等有第一批规则再定。
2. **指标与趋势型硬件场景的数据面形态**：训练渐进变慢、降频、温度爬升没有日志签名，签名条目对它们无对象。预计需要第二种条目类型（指标断言加阈值判据），本次不预先设计；等回落样本里趋势类成簇再立型。
3. **硬件 golden 进 holdout 的时机**：某层签名稳定 3 个月后挑 3–5 条，触发条件与数量届时候选。
4. **角色归属**：P0 的验收人与维护负责人由提案作者担任（当前唯一维护者），不另设人名；硬件目录 P1 前单签，第二个硬件评审等有第二个人再定。

## 先例

只作参考，不作动机。

- Linux 内核的 `hwmon`、`netdev` 驱动按器件层级组织 sysfs 接口：结构化证据路径按层级归属，与本提案的层级轴同构。
- 数据库领域的故障排查文档普遍采用「错误标识、采集命令、动作」的表式结构，叙述式 case 只用于多步时序问题——与本提案的查表优先、case 优先分档同型。
