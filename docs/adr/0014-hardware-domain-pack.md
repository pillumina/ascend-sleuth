# 硬件问题域：注册表加签名条目，检索按表优先

## 状态

已采纳（随本 PR 合入生效）。提案与评审在 issue #643。本记录不改变软件域 case 的 schema 与检索路径。

## 背景

硬件问题的证据是 `npu-smi`、`ascend-dmi`、BMC/OS/device 日志与错误码，定位方式以「证据签名、器件层级、动作表」为主。软件 case 的字段面向假设检验（症状、快速自检、按负载与平台分支的诊断），承载不了签名与采集命令清单；路由层按中断、精度、性能三种性质分片，硬件签名混在中断词表里与软件问题共用同一条分支；to-postmortem 的叙述模板会让「新签名行与动作有效性」这类信息埋没；evolve-check 的触发条件没有按域声明的位置，硬件表的退化只能靠人记。

提案与原评审在 issue #643 上，讨论过程不在本记录重复。这里记决定、被否决的路，以及它对现有约定提出的改动。

## 决定

**一、域注册表放仓库根，只登记五个字段**

`domains.yaml` 登记 `name`、`default`、`knowledge_roots`、`pack`（非默认域）。主流程只在这份文件里感知域的存在。`pack` 是判域命中后要加载的域包目录，内含流程、沉淀规则与条目 schema；现在就有消费者，所以不再推迟。

**判域不另立签名清单。** 每个非默认域的判域依据是它自己的条目签名，经生成的索引视图读取：读 `knowledge/_index/<域名>.list` 的 `sig` 列，对输入跑正则。不做成注册表字段的理由：两张手写清单会漂移——实现时链路的 fallback 签名就漏在旧清单外，只贴心跳丢失行时该域不会被判到；而且新增一条知识要改两个文件。视图是条目的生成物，签名只有条目这一个写点。视图缺失或过期时，诊断直接读条目文件匹配，不跑重建：重建会改工作区的生成物，而生成物归主干重建 job 管。

判域不命中就落默认域（软件域），它没有独立签名清单。

`dispatch_priority`、`retrieval_profile`、`signals_file`、`derivation_rules` 等字段等有第二个消费者再加；现在只有一个非默认域。

**二、数据面一条目一文件，沿用 `cases:` 结构**

目录 `knowledge/hardware/<layer>/<id>.yaml`，条目 id 等于文件名，`category` 装层级，`family` 是字段。生成视图里的「家族表」不是手改的文件。索引行取哪些字段由域声明的 `index_projection` 决定（如 `signature.primary` → `sig`、`family` → `tags`），生成端不写死字段名。

沿用 `cases:` 结构的直接收益是三处按 `doc["cases"][0]` 读的代码零改动：id 唯一性检查、结算查找、使用计数。代价是 `verify_case_draft.py` 要跳过域根（它按软件 schema 的必填字段校验），硬件条目由域校验脚本负责。

**三、检索两段式，层级是展示轴不是过滤轴**

先读索引文件里每一行的签名正则，对粘贴内容跑 `re.search`，命中后只读条目本体取命令与动作。层级不参与过滤：定错层级时过滤的失败方向是必然未命中、然后退回软件流程且不给提示，用户读到的是「硬件已排除」，实际只是表选错了。层级保留采集命令分组与推导提名两个用途。

**四、观测落在现有两套机制上**

trace 顶层加可选 `domain`（会话最终归属，缺省不写），`action: triage` 事件带 `domain` 与 `domain_source`（`signature`、`user`、`corrected`、`fallback`），每次判域与改判各一条。查表命中后写 `feedback.case` 为条目 id，使用记录复用 `kind: case`。退化信号（同一 id 命中多次且动作无效）由此有数据源。

**五、既有约定只动两处共享脚本**

- `scripts/_entry.py` 的命名空间折叠：域根下第一层是索引轴，`hardware/link/x.yaml` 折成 ns `hardware`、层级 `link`。
- `scripts/build_index.py`：`collect()` 按域分支出硬件行（`sig` 取正则原文、`category` 取层级、`tags` 取家族、未 verified 不入视图），`dir_category_problems()` 按域声明的层级集校验目录与字段对齐。
- `scripts/verify_case_draft.py`：`--all` 跳过非默认域的根。
- `scripts/settle_trace_feedback.py` 不动：沿用 `cases:` 结构后已能扫到硬件条目。

路由聚合（`triage-tree.d/`、`scripts/build_triage_tree.py`）不动。

**六、校验一个脚本，门分级**

`scripts/check_signature_entry.py` 校验注册表形状（恰好一个默认域、根目录存在且互不重叠、非默认域的根与域名一致）、条目 schema（含签名可编译）、`verified` 与样本回放。`verified: true` 要求 `sample_log` 非空且 `primary`、`fallback` 各有命中样本；`verified: false` 允许空样本，只提醒，但条目不出现在索引里。两条记录特征相同时只提醒，不让 CI 变红。

**七、域按观测面分，根因是字段，跨面用链接**

一个问题可以同时在两个面留证据。存储按**观测面**定：工程师被卡住、拿主证据的那一面。框架栈里出现设备错误码不换域；`npu-smi` 健康/ECC/板卡、BMC/OS 设备日志、链路/供电计数器主导时才是设备面。根因跨面时用 `related_entries` 单向指向设备条目，跨面不复制知识。

按这条，原先的链路条目（EI0002 心跳丢失）已从硬件域删除：同一签名在软件 case 里已有三种根因（profiling 干扰、懒初始化、链路断链），签名不能唯一决定动作；链路动作本来就在先验层 `references/fault-patterns/hccl-op-exec-and-cluster-event-faults.yaml`。`common/` 只表示框架无关，不表示根因不在框架。

**九、结论强度：证据等级与 severity 分级，不按「像不像」**

硬件结论可能导向换件，结论分 `confirmed` / `provisional` / `stop-only`。流程按 severity 定门槛：`data-loss-risk` 立即停、结论只能是 `stop-only`；`service-affecting` 需决定性证据（条目 `confirm_with`）与对最大替代原因有说法，缺任何一项则 `provisional` 并只给一条确认命令；`benign` 可凭签名确认。条目 `evidence_level`（device-observed / official-doc / community-case / inferred）定上限。结论状态、依据与缺项写进 trace 的 `conclusion` / `basis` / `missing`。

**十、硬件域准入按动作面分层**

判域看主证据面（设备日志先进硬件表），准入看动作面：只收动作落在设备面的条目（隔离、更换、重插、停机、保留现场）。按证据与动作分三层：物理层保留；传输层需链路计数器/光模块/对端日志等物理证据；会话/算法层（socket/notify 超时、ranktable、算法选择、AIV、端口绑定等）归软件 case 或先验层 known-issue，需要指回硬件时用 `related_entries`。这样硬件表保持「设备故障 → 设备处置」的语义，不被软件 workaround 稀释。

**十一、沉淀规则由域包声明，通用流程只按域读取**

非默认域用 `domains.yaml` 的 `pack` 指向一个域包目录，硬件域的流程、沉淀规则与条目 schema 分别放在 `domain-packs/hardware/` 的 `flow.md`、`sedimentation.md`、`entry-schema.yaml`。`to-postmortem` 不再内置硬件细则，只按域读取；`knowledge-groom` 复核时按同一份规则判断，不在正文复述。新增域只需加一个域包目录与注册表项，通用流程不动。

## 被否决的替代方案

- **另起 diagnose-hardware skill**：流程可以完全按硬件形态写，但诊断、trace 归因、severity 闸门、沉淀与演进要复制一份；两侧漂移后误诊归因（case 错还是执行错）失去共同参照。
- **签名表放 `references/`**：不动索引与候选机制，error-code 表类型现成；但先验层不参与路由，签名表失去候选地位、使用记录与评测入口，表退化无人观测。
- **扩展软件 case schema**：只有一个 schema；但核心 schema 被单个域的语义撑大，`evidence_commands` 与层级字段对软件域是永久噪声。
- **把硬件做成第四个性质**：零新文件、复用现有聚合；但性质层不知道自己在哪种负载类型下，硬件表会被训练与推理各扫一遍，判域没有声明处，第二个域出现时还要再拆一次。
- **硬件走不进路由、不进索引、不进结算的独立通道**：改动最小；但硬件条目永远不进使用记录与退化信号，动机第 4 条（表的退化有负反馈）随之作废。

## 影响

- 新增两个文件约定：仓库根的 `domains.yaml`、`knowledge/hardware/<layer>/<id>.yaml`。后者沿用 `cases:` 结构，但字段按域声明校验。
- 判域是每次诊断多出的一步：读注册表、跑一组正则、可能改判。软件域不命中时行为与现状一致。
- 「软件域零感知」只能验到生成物与 top-3 命中位置：生成物 diff 只新增 hardware 视图，现有视图逐字节不变；诊断输出是 LLM 生成的，replay 不保证逐字节一致。
- 容量统计（全量扫描的 token 线）放 P1；P0 先量三条真实案例的读入量。
- 回滚：删 `domains.yaml` 的 hardware 一项与 skill 的判域段，软件域回到现状；`knowledge/hardware/` 成为无人读的目录，需人工删或留。
- 硬件目录的审阅强度沿用现有规则，不新增档位；双签等有第二个硬件评审人再启用。
