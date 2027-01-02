# 步骤 4：验证 diagnosis checks

> **何时读**：候选加载后逐条验证时。
> **完成判据**：每条候选有 pass / fail / conflict / 先验否决 结论与 `compat_state`；不匹配的进 `excluded_cases`；`match` 且检查通过进入步骤 6；`mismatch` / `unknown` 只当线索；没有命中时全路进入步骤 5 核验现场版本源码。
> **本步产出**：`run_check` / `hit` / `miss` 事件、`excluded_cases` 与顶层 `cases_used`。

顺序验证候选 case 的 `diagnosis` 检查项（**对照已提供的信息**，不跳步）。每步：
- 把 `command_template`（按 `rank_selector` 指的 rank）当作「要确认的检查」——在已提供的日志/输出里找；没有就让客户跑这条 command 并贴回输出
- 比对 `expected`
- mismatch 且有 `fix_on_mismatch` → 提示 fix（**先看 severity**）
- mismatch 且无 `fix_on_mismatch` → 该 case 不匹配，标 `excluded_cases`，试下一个

**版本门控（`compat_state`，这条 case 与现场的版本关系）**：在阶段二.5 入口先算（步骤 3），拿**现场运行版本**逐维对照候选的 `compat`。版本缺就先问一句，问不到记 `unknown`；源码检出点是读源码用的版本，不能当现场运行版本。

`compat` 里的维度是 framework / cann / hdk 等（`framework: cann` 这种写法按 CANN 维度算），同一条目可以带多个维度；同一维度的 `ranges` 列表是"或"，维度之间是"且"。三态取法：

- `match`：case 至少填了一个可比较的维度，所有已填维度都有现场值，且都落在区间内；
- `mismatch`：任一已填维度有现场值，且不在区间内；
- `unknown`：其余情况——没有可比较的维度（`compat` 缺失、`ranges: []` 或只有读不懂的文字也算）、现场没报那一维、版本串读不懂或比不了（`master` 提交、自由文本、`0.9.0.dev1+ge4e9ea0` 这类）。缺值不算匹配，空 `ranges` 不算通过；只要有一个已填维度是空 `ranges` 或读不懂，整条 case 记 `unknown`，不因别的维度不匹配改记 `mismatch`。

`match` 照原流程验证 `diagnosis` 检查项，通过即 `hit`。`mismatch` / `unknown` 的 case **不算命中、不记 `hit`**，只当定位线索：可引用 `quickly_check`、`diagnosis` 的检查命令与 `expected`（只当待核验的判据）、`source_ref`、`symptoms`、`platforms`、`category`；`root_cause` 只能作为待验证的假设引用；禁止引用 `fix`、`fix_on_mismatch`、`fix_type`、`upstream` 里的修复动作与 PR 号，以及它的 fix-methodology 依据（不读这条 case 的 `ref_knowledge`）；`related_entries` 只取定位信息，条目的动作不输出。

线索之后按路径走：

- **快路**：给定位线索与一条能执行的核验命令，说明要按现场版本源码核验才能定论、需要就转全路；快路不翻源码。
- **全路**：进入步骤 5，按线索的位置核验现场运行版本的源码（开源仓检出**现场运行版本**对应的 tag）。确认故障路径还在或修复缺失，fix 按源码证据给，理由不引这条 case 的 fix 字段；核不成立就继续验证其他候选或步骤 5 的其他分支；拿不到现场版本源码，停在定位线索与核验命令，结论标待核验。

**记 `cases_used`（本单用过哪些 case）**：本单最终用过的 case 都记进顶层 `cases_used`——`python3 scripts/trace_event.py set <sid> --cases-used '<id>:<compat_state>:<字段+字段>,…'`（如 `VLLM-ASC-12957:mismatch:symptoms+quickly_check`）；`used_fields` 写实际引用的字段名，不能为空；只被 `quickly_check` 筛掉、没采用的候选不记。`hit` 事件自动把命中的 case 并进去。只当线索的 case 不写 `active_case`，反馈按未命中填 `pending-investigation`。被排除的候选用 `set <sid> --exclude-case <id>` 记进 `excluded_cases`（只存 id，排除理由写在 `quickly_check` / `run_check` 事件的 `reason`）。在报告第 3 节（证据链）写 `case_fix_suppressed: <case-id>`（说明这条 case 的 fix 因版本门控被压住、未引用），不写进给工程师的修复正文；trace 里由 `cases_used` 条目的 `compat_state` 体现，不另设字段。

**severity 闸门**（命中后）：按 SKILL 的「severity 闸门」一节判，命中 `data-loss-risk` 不给 fix。

**串联保护**（误诊保护）：连续两个 case 都 fix 了但没解决 → 强制转人工，不试第三个。

**命中前做一次先验约束检查（有可对照事实时才做）**：拿这次诊断已查到的背景事实（步骤 2 的 `background` 命中、平台 / 软件事实、compat 矩阵里的「不兼容」信号）反证候选的修复前提：

- 事实明确排除修复的前提（该平台不支持这个开关、该组件在这个版本不存在、compat 写着不兼容），且事实的适用面与现场一致 → `verdict: contradicted`：这个候选不记 `hit`，把候选 id 写在 `run_check` 的 `candidate` 字段（**不写进 `excluded_cases`**，它是 case id 列表，混进说明会被当 case 记账），然后继续验证下一个候选；全部候选都被先验否决 → 进入步骤 5。之后若证据推翻该事实，重跑一次检查、`consistent` 即可 hit；
- 事实相关但适用面对不上（平台不同、版本没记录、事实没写适用面）→ `verdict: unknown`：可以 hit，但把这条事实写成修复的第 0 步核验（候选自身的 `compat_state` 不是 `match` 时仍按上面的版本门控，不因这句放行）；
- 不矛盾 → `verdict: consistent`。

**版本不同不算矛盾**：`compat` 判 `mismatch` / `unknown` 时只把 case 降为线索（见上面的版本门控），候选照常保留、不排除；只有矩阵明确写「不兼容」才进上面第一条。

trace 记一条 `run_check`：`python3 scripts/trace_event.py append <sid> --action run_check --output '<结论>' --fields-json '{"check": "prior_constraint", "verdict": "consistent|contradicted|unknown", "ref_id": "<事实词条 id>", "candidate": "<被否决的候选 id>"}'`。这次诊断没有可对照的事实就不做这一步，也不记空的 `unknown`。快路同样做：有可对照事实施行，没有就跳过。

**`hit` 事件记 `ref_ids`**：`python3 scripts/trace_event.py append <sid> --action hit --output '<结论>' --fields-json '{"case": "<CASE-ID>", "ref_ids": ["<支撑 fix 的 fix / background 词条 id>"], "used_fields": ["diagnosis", "root_cause", "fix"]}'`（`ref_ids` 没有就写空列表）。误诊归因按它落到具体词条；不写，这条 fix 的依据就断了线，先验层的问题也记不成 `fix_basis`。

**命中后读跨面条目（`related_entries`）**：确认命中后，若该 case 带 `related_entries`，按列表读 `knowledge/hardware/` 的条目本体。

取 `actions`、`evidence_commands`、`severity`、`platforms`、`variants`、`confirm_with`、`differential` 与 `evidence_level`。这是一条沉淀时写下的链接，**不要求本次材料命中条目的签名**——条目签名多是设备日志的字面量，软件面观测单本来就没有。

条目的动作落在软件面（环境变量、配置、版本、参数）时，它不是设备故障知识：按软件 case 的 fix 继续，不把条目动作当硬件结论。

输出语义沿用硬件域流程：

- `severity` 取软件 case 与条目的最严一条。
- 条目是 `data-loss-risk` 时整单只输出停训练、保留现场、通知 owner，软件 case 的 fix 不输出。
- 其余情况软件 fix 在前（已验证、可逆），条目动作在后；条目缺 `confirm_with` 的决定性证据时结论状态写 `provisional`，只给一条确认命令。
- 条目 `verified: false` 时只当线索：结论写 `provisional`、先给 `confirm_with` 的确认命令，确认后再谈动作。
- 条目 `platforms` 与现场不匹配时动作照给，标注「该条目未在你的平台验证」，不排除。

记一条 `reference_lookup`：`--fields-json '{"purpose": "cross_domain", "ref_id": "<条目 id>", "outcome": "hit"}'`（读到并用了；条目读不到记 `miss` 并写 `reason`）。

收尾时把 `conclusion`（`confirmed` / `provisional` / `stop-only`）/ `basis` / `missing` 写在 `hit` 事件的 `--fields-json` 里；证据支持根因在设备面时另跑 `trace_event.py set <sid> --set-json '{"root_cause_domain": "hardware", "root_cause_layer": "board"}'`。

验证中拿到设备面决定性证据（`npu-smi` 健康 / ECC / 板卡、BMC 或 OS 设备日志、链路与供电计数器）时，按 `2-route.md` 的改判规则转硬件域。

**出现新检索键时补查一次背景**：验证中看到步骤 2 时还不存在的检索键（新组件名 / 新版本 / 新平台词），且这个词在这一次诊断此前的查询里没用过 → 补查一次背景层，`append --action reference_lookup --fields-json '{"purpose": "background", …, "reason": "new-evidence: <新词>"}'`。这一次诊断最多补查一次；同一个词不重复查。

**命中时的输出**：按 `6-deliver.md` 的「命中时的输出格式」给结果，别只甩 fix。

命中 → 步骤 6（产出）。没有命中时：全路进入步骤 5（有 `mismatch` / `unknown` 线索就按线索核验现场版本源码）；快路按上面的线索规则收尾。

**读日志验证时顺手写故障过程**：材料里有日志、且能读出状态转折（从什么状态转到什么、哪一行开始、重复多久）→ 把 `failure_process`（`axis` / `window` / `clock_note` / `nodes`，`nodes` 最多 8 条，字段表见 `diagnosis_state.yaml.example`）经 `python3 scripts/trace_transition.py <sid> --field content --content-file <json>` 写进 trace；只贴一行原文不够。没有日志材料就不写。