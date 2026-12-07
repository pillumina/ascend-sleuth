# 硬件域流程附录

> **何时读**：步骤 2 判归属命中硬件域之后（`knowledge/_index/hardware.list` 的 `sig` 列命中）；步骤 3、4、5 拿到设备面决定性证据改判进来的单同样读本流程。
> **完成判据**：层级已定；签名已在硬件条目上扫过；命中条目的动作与 severity 已按闸门输出，或已明确回落软件域。
> **本步产出**：`triage` 事件（带 `domain`、`domain_source`、`layer`）；命中时在收尾写 `feedback.case`（条目 id）。
> **不出定位报告**：表查命中的「排查路径」就是命中的条目本身，报告只会复述它。收尾只写对话输出 + trace；未命中回落软件域时按软件全路走，报告照旧。

## 定层级

取值 chip、board、server、link、power、cluster（`domain-packs/hardware/entry-schema.yaml` 的 `category.values`）。
从证据与工程师回答里定；证据判不出就问一句。层级只决定采集命令怎么分组，**不决定查哪张表**——
定错层级只影响附带的采集项，不会让整次匹配落空。

## 查表

判域时已经从 `knowledge/_index/hardware.list`（或已知平台时的 `hardware__<代>.list`）找到命中的行，`file` 列就是条目路径（视图缺失时直接读条目文件，见步骤 2）。读该行的条目本体，
取 `evidence_commands`、`actions`、`symptoms`、`platforms`。命中多行时按层级与症状吻合度排，
输出时说明为什么选这一条。条目的 `platforms` 不含现场平台时，输出里写明「该条目未在你的平台验证」；平台专属的动作与命令在条目的 `variants` 里，按现场平台取，取不到就用默认动作。

整读这张 ns 兜底视图是有意的：层级不参与过滤，签名要在全部条目上扫；表很小，成本用
`python3 scripts/index_read_cost.py` 现算。`verified: false` 的条目不在视图里，也不参与匹配——
它们还没被真实样本验证过。

## 准入分层（只列诊断侧后果）

硬件表只应命中动作落在设备面的条目（隔离、更换、重插、停机、保留现场）。若命中条目的动作是环境变量、配置、版本或参数修改，它不是设备故障知识：按软件面继续，不要把它当硬件结论。写条目时的三层准入规则见 `domain-packs/hardware/sedimentation.md` 与 ADR 0014 决定十；准入分层不在诊断流程里复述。

## 结论强度

设备面的动作可能是换卡、换板、重装驱动，结论要跟证据强度走，不能跟「像不像」走：

- `data-loss-risk`：立即停、保留现场、通知 owner。结论状态是 `stop-only`，写「高度疑似」，不给修复动作；确认证据到位也只改结论，不追加修复动作。
- `service-affecting`：必须有决定性证据（`confirm_with` 的输出满足），且对最大替代原因有说法（条目 `differential` 或现场事实）。缺任何一项写「待确认」，只给一条确认命令，不把动作说成结论。
- `benign`：签名命中即可确认。
- 证据等级（`evidence_level`）定上限：`device-observed` 且决定性证据到位可确认；`official-doc` 最多待确认，除非决定性证据来自设备；`community-case` 永远待确认，并建议官方/设备复核；缺省 `inferred` 同社区案例。

结论状态三个词：`confirmed` / `provisional` / `stop-only`。对话里固定一行：`结论状态：已确认（依据：<条目 id> + <关键证据>）` 或 `结论状态：待确认（依据：签名命中；还缺：<一条确认命令的输出>）`。

## 输出

- 开场一句：域名 + 判定依据 + 层级，工程师一句话可以改判。例：`已按硬件域继续，层级判断为链路；判断不对请直接说`。
- 采集请求按层级分组、一次给全，可整段复制。只请工程师贴签名命中的日志段与命令输出尾部，不要整份 BMC 日志。
- 动作表带来源：条目 id、`last_verified`、severity、副作用。
- 固定一行结论状态（见上节）：`confirmed` / `provisional` / `stop-only`，附依据与还缺什么。
- severity 取条目里最严的一条；任一条是 `data-loss-risk` 时只输出「停训练、保留现场、通知 owner」，
  同条目其它动作不输出。
- `platforms` 不匹配不排除：动作照给，附一句「该动作仅在 X 验证过，你的平台先确认命令取值」。

## 未命中与回落

判域已命中条目，正常情况下不会走到这里。若条目本体读不到、或视图与条目不一致（索引过期，以条目为准再判一次），
退回步骤 2 的负载类型与性质判断，明说「硬件表未命中，已回落软件域排查」。
不要把回落说成「硬件已排除」：那是查表没命中，不是排除结论。

trace 记一条 `triage`：`domain: software`、`domain_source: fallback`。

## trace 写法

顶层 `domain: hardware`、`layer: <层级>`（`trace_begin.py --domain hardware --layer link` 可一次写入）；
`triage` 事件写 `domain`、`domain_source`、`layer`；`category` 留空。

## 新签名与动作无效

库里没有的新签名、或命中后发现动作无效：走 `to-postmortem` 的硬件条目草案
（`postmortems/inbox/<id>.entry.yaml`），不当场改条目；条目改动走 PR。

动作无效还要回落软件流程：换件或条目动作执行后问题仍在，按软件流程重走步骤 2 之后的路径，
判域不追溯改写；trace 记 `attribution`，那条条目进退化信号。

## 反馈

命中并给出动作后，按步骤 6 的规则写 `feedback: {case: <条目 id>, outcome: pending}` 与
`feedback_pending_since`。结算脚本按条目 id 在 `knowledge/hardware/` 下找条目，找不到会一直挂待结算。
