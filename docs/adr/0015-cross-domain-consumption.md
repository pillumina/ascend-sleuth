# 跨面诊断：软件域命中后按链接读设备面条目

## 状态

提议（待评审）。本记录不改变判域规则：域仍按观测面分，主证据在设备面才进硬件流程。它补的是软件面观测、设备面根因时的读取、记账与归因。

## 背景

硬件域包落地后，域按观测面分。主证据落在设备面（`npu-smi` 健康、ECC、板卡、BMC 或 OS 设备日志、链路与供电计数器）才进硬件流程（`skills/diagnose/references/steps/2-route.md:20`）。软件面观测、根因在设备面的一单走软件流程，从判域到 Tier 3 都不读 `knowledge/hardware/` 的条目。

设计时留了一个单向链接：软件 case 的 `related_entries` 指向设备面条目（`docs/spec/case-schema.md:102`），含义是「根因在这一层，动作看这条目」。它没有消费者。

步骤 3 阶段二.5 读的是 `ref_knowledge` 指出的先验词条（`skills/diagnose/references/steps/3-cases.md:31`），Tier 3 只 grep `postmortems/`（`skills/diagnose/references/steps/5-deep-dive.md:89`）。

写侧同样为空：`knowledge/` 下没有任何 case 写过这个字段（`grep -rl related_entries knowledge/` 无命中）。trace 里的 `root_cause_domain` 注明「只用于统计与面板，不参与路由」（`skills/diagnose/references/diagnosis-trace.md:30`），而它在 `scripts/` 与 `site/` 里没有读端。

跨面单（软件面观测、根因在设备面的单）因此断了三处：知识读不到、失败归不了因、数量看不见。

## 决定

**一、命中后读链接，不扫硬件表。**

软件候选在步骤 4 确认命中后，按该 case 的 `related_entries` 读条目本体，取 `actions`、`evidence_commands`、`severity`、`platforms`、`variants`、`confirm_with`、`differential` 与 `evidence_level`。

读一次记一条 `reference_lookup`，`purpose: cross_domain`。判域阶段不顺带扫硬件表，候选全未命中时也不整表扫描。

**二、输出语义沿用硬件流程，severity 取最严。**

条目是 `data-loss-risk` 时整单只输出停训练、保留现场、通知 owner，软件 case 的 fix 不输出。

其余情况软件 fix 在前（已验证、可逆），条目动作在后；条目缺 `confirm_with` 的决定性证据时结论状态写 `provisional`，只给一条确认命令。`verified: false` 的条目与平台不匹配的读法沿用 `domain-packs/hardware/flow.md`，不另立规则。

**三、条目使用记录与结论状态都写。**

`feedback` 加 `entries` 字段，形态是 `{id, outcome}` 列表；`case` 保持字符串，面板 `active_case` 与升格闸门仍按单 case 读。

`outcome` 扩第五个取值 `not_applied`：读了条目、动作没执行时记它。它和 `pending` 不是一回事——`pending` 是还没回报，`not_applied` 是回报到位、动作没执行；两者计数都记 `counts_as: none`，但不能合并。

取值与 `counts_as` 要同时写进 `trace-status.yaml` 的 `outcome:` 段、诊断 trace 的词表与结算脚本的计数分支，三处同步的纪律见 `skills/diagnose/references/diagnosis-trace.md:543`。

结算脚本把 `case` 与 `entries` 都写进 `metrics/entry-activity`，硬件条目因此进 `hardware_health.py` 的退化统计。

跨面单的 trace 顶层 `domain` 仍是 `software`（观测面），`root_cause_domain: hardware` 在链接被读到、证据支持时写。收尾按硬件域那套填 `conclusion`、`basis`、`missing`。改判后 `category` 保留，它是步骤 2 观测面的事实；硬件域独有的 `layer` 另写。

**四、设备面证据到位就改判。**

步骤 3、4、5 拿到设备面决定性证据时改判为硬件域，`domain_source: corrected`，读硬件流程按命中条目给动作，并补写 `triage` 事件。被设备面证据否决的软件候选记 `run_check`，`check: prior_constraint`、`verdict: contradicted`，不写进 `excluded_cases`，那个字段只装 case id。

**五、未命中单给一条设备面采集出口。**

软件候选全未命中、证据里有设备面线索（掉卡、降频、重启、ECC、链路、供电）时，步骤 5 收尾给一句采集建议，走 `interrupt-deep-debug-gap` 闸门（`skills/diagnose/references/collect-gates.yaml:258` 已绑 `npu-smi` 工具词条），不读硬件表。采回的证据命中条目签名，才按上一条改判。

**六、归因落到条目。**

attribution 加 `component: entry:<id>` 与 `attribution_scope: entry_action`，`component_tally.py` 认这个值。跨面 fix 失败时，失败落到具体来源（软件 case 的 fix 或条目动作），不混算。

**七、周报与面板都看得到。**

`reference_lookup` 的 `purpose` 词表加 `cross_domain`（`scripts/trace_metrics.py:74` 现在固定五个值，词表外会被报出；诊断 trace 的 `reference_lookup` 表在 `skills/diagnose/references/diagnosis-trace.md:59`，按 `:543` 的三处同步纪律一起改）。

`trace_metrics.py` 出两列：跨面单数、根因跨面但无链接可循的单数，经 `metrics_snapshot.py` 进周报。面板展示同一份数据。

**八、链接是沉淀时的产出。**

`to-postmortem` 判断根因在设备面、且库里有可指条目时，写 `related_entries`；根因跨面但库里没有条目的，按现有规则产出条目草案。`knowledge-groom` 复核查「`root_cause` 提到设备面但 `related_entries` 为空」。只改读侧不改写侧，消费点没有输入。

**九、机械可判的进检查，判断性的留人审。**

进 CI 的四样：`related_entries` 的 id 校验沿用已有检查（`scripts/verify_case_draft.py:159`），`feedback.entries` 的 id 校验照它补，另加 `purpose` 词表与一条跨面构造示例。留 `knowledge-groom` 与独立预核的两样：根因跨设备面但没写链接、链接指得对不对。

## 被否决的替代方案

- **软件全路都扫硬件表。** 好在不需要任何人写链接，未命中单也能命中设备面条目。代价是每次软件诊断多读整张硬件表（写这份记录时 `python3 scripts/index_read_cost.py` 的硬件域兜底视图实测 8,592 token），而硬件签名多是设备日志的字面量，软件面材料多半不命中。判域已按观测面分，再扫一遍等于把判域的结论推翻一次，不选。
- **反向也通：硬件命中后回看软件 case。** 好在两个方向对称。代价是硬件命中时动作已经在设备面，回看软件 case 不改变动作。不选，方向保持单向。
- **把 `feedback.case` 改成列表。** 好在记账只有一处。代价是面板 `active_case` 与升格闸门按「一单一 case」读，改成列表要同时改两处语义；设备面条目不是主 case，是动作来源。改用 `feedback.entries`。
- **不做，接受这条断点。** 好在零改动。代价是软件观测单的设备面根因走不到条目动作，只能靠工程师自己想到去查硬件表；条目也拿不到使用记录与退化信号。不选。

## 后果

- 好，因为软件命中单能拿到设备面动作与确认命令，跨面根因不必靠人记。
- 好，因为硬件条目拿到使用记录与失败率，退化有信号。
- 好，因为跨面单在周报与面板可见，「根因跨面但无链接」会暴露写侧缺口。
- 坏，因为机制依赖人工写链接，写侧补上之前读侧不会命中任何现有 case。
- 坏，因为链接指向的条目签名不保证与本次证据一致，结论上限压在 `provisional`，要一条确认命令才能收尾。
- 坏，因为链接命中要多读一条条目正文，成本在单条百级 token；链接写错时多花一次读。

## 关联

依赖 `0014-hardware-domain-pack.md`：域按观测面分、`related_entries` 单向链接、`root_cause_domain` 字段都由它定义。不取代任何既有记录。

回滚：删掉步骤 4 的读链接与 `feedback.entries` 的结算即回到现状；`related_entries` 字段与历史 trace 不受影响。
