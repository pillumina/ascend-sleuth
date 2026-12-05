# 硬件域流程附录

> **何时读**：步骤 2 判归属命中硬件域之后（`knowledge/_index/hardware.list` 的 `sig` 列命中）。
> **完成判据**：层级已定；签名已在硬件条目上扫过；命中条目的动作与 severity 已按闸门输出，或已明确回落软件域。
> **本步产出**：`triage` 事件（带 `domain`、`domain_source`、`layer`）；命中时在收尾写 `feedback.case`（条目 id）。
> **不出定位报告**：表查命中的「排查路径」就是命中的条目本身，报告只会复述它。收尾只写对话输出 + trace；未命中回落软件域时按软件全路走，报告照旧。

## 定层级

取值 chip、board、server、link、power、cluster（`knowledge/hardware/_meta/entry-schema.yaml` 的 `category.values`）。
从证据与工程师回答里定；证据判不出就问一句。层级只决定采集命令怎么分组，**不决定查哪张表**——
定错层级只影响附带的采集项，不会让整次匹配落空。

## 查表

判域时已经从 `knowledge/_index/hardware.list`（或已知平台时的 `hardware__<代>.list`）找到命中的行，`file` 列就是条目路径（视图缺失时直接读条目文件，见步骤 2）。读该行的条目本体，
取 `evidence_commands`、`actions`、`symptoms`、`platforms`。命中多行时按层级与症状吻合度排，
输出时说明为什么选这一条。条目的 `platforms` 不含现场平台时，输出里写明「该条目未在你的平台验证」；平台专属的动作与命令在条目的 `variants` 里，按现场平台取，取不到就用默认动作。

整读这张 ns 兜底视图是有意的：层级不参与过滤，签名要在全部条目上扫；表很小，成本用
`python3 scripts/index_read_cost.py` 现算。`verified: false` 的条目不在视图里，也不参与匹配——
它们还没被真实样本验证过。

## 输出

- 开场一句：域名 + 判定依据 + 层级，工程师一句话可以改判。例：`已按硬件域继续，层级判断为链路；判断不对请直接说`。
- 采集请求按层级分组、一次给全，可整段复制。只请工程师贴签名命中的日志段与命令输出尾部，不要整份 BMC 日志。
- 动作表带来源：条目 id、`last_verified`、severity、副作用。
- severity 取条目里最严的一条；任一条是 `data-loss-risk` 时只输出「停训练、保留现场、通知 owner」，
  同条目其它动作不输出。
- `platforms` 不匹配不排除：动作照给，附一句「该动作仅在 X 验证过，你的平台先确认命令取值」。

## 伴生检查（命中后）

按域包 `knowledge/<域>/_meta/checks.yaml` 取 `when.layer` 等于命中条目层级的检查，再加上条目 `checks` 引用的；
去重、最多 3 条。把命令按层分组、一次请工程师贴回，贴回后跑：

```
python3 scripts/check_evidence.py --run <check-id> --input <证据文件>
```

把 facts 写进 `action: check` 事件。facts 命中时按它提名别的条目（如 `sibling_double_bit` 指向 ECC 条目），
是否改判由你判断，不改 severity。检查只读，脚本不执行命令。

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

## 反馈

命中并给出动作后，按步骤 6 的规则写 `feedback: {case: <条目 id>, outcome: pending}` 与
`feedback_pending_since`。结算脚本按条目 id 在 `knowledge/hardware/` 下找条目，找不到会一直挂待结算。
