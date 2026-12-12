# 硬件域沉淀规则（域包）

> 由 `domains.yaml` 的 `pack` 目录承载。`to-postmortem` 与 `knowledge-groom` 只按域读取，不在通用 skill 里复述本文件。

命中硬件域的沉淀**不产 case 草稿**，产条目草案——硬件知识是一条签名对应一张动作表。

**先问三件事**：这个问题的观测面在哪（判域看主证据面）？动作落在哪一面（准入看动作面：隔离/更换/重插/停机/保留现场是设备面动作，版本、配置、环境变量修改是软件面动作；两者不一致时按动作面归档）？根因跨面了吗（跨了就查库里有没有能命中的条目）？

| 沉淀时的现场 | 产 case | 产条目 | 链接 |
|---|---|---|---|
| 观测面软件，根因也在软件 | 是 | 否 | 否 |
| 观测面软件，根因设备面，库里已有条目 | 是 | 否 | `related_entries` 指过去 |
| 观测面软件，根因设备面，没有条目但有设备面签名与真实样本 | 是 | 是（条目草案） | 是 |
| 观测面软件，根因设备面，只有「升级/换件后好了」 | 是 | 否（根因写进 case） | 否 |
| 观测面设备面，动作也在设备面 | 否 | 是 | 否 |
| 观测面设备面，动作在软件侧（升级/回退驱动等版本变更） | 是 | 否 | 库里有能命中的条目时 `related_entries` 指过去 |

判据是条目的契约：**签名唯一决定动作 + 有可回放的样本**。凑不齐就不写条目——「升级后好了」是根因结论，
不是可检索的签名，硬写成条目会造出一条永远不命中或乱命中的规则。观测面设备面而签名凑不齐的现场，
根因结论暂无库内承载：记一条「缺条目」信号（evolve-check），信号须带当时可解析的工单或复盘 URL
与签名关键词（正则片段即可），链接腐化是已知取舍；结论原文留在工单或复盘里，等凑齐签名的现场出现再升格条目。

**准入分层：动作必须落在设备面。** 判域看主证据面，准入看动作面；两者不一致时按动作面归档。

- **物理层（保留）**：光模块在位/温度/访问、端口 link down、线缆/PCIe AER、交换板/Fabric/retimer、UB 平面、供电与芯片 RAS。动作是隔离、更换、重插、停机、保留现场。
- **传输层（需物理证据）**：RoCE/UB 的 CQE、闪断、重传。必须同时有链路计数器、光模块或对端日志指向物理层，才作为硬件条目；否则按软件排查。
- **会话/算法层（不进硬件域）**：socket/notify 超时、ranktable、rank 参数、算法选择（SoleMeshConcur）、AIV 展开、端口绑定、Mooncake、ReduceScatter 等。动作是环境变量、配置、版本或参数修改——归软件 case 或先验层 known-issue；需要指回硬件时用 `related_entries`。

动作写不成「隔离/更换/重插/停机/保留现场」时，先按软件 case 或 known-issue 沉淀，不要为了凑设备面条目硬放进来。

case 与条目同一次沉淀产出时放**同一个 PR**；只有 case 时，`root_cause` 里写清跨面结论。

**采集命令以 `references/tools/` 为权威**：平台语法差异（如 950 的 `hccn_tool` 三段式）写进工具词条；条目只在要跑的命令清单本身不同时用 `variants`，同一命令的不同写法不要每个条目抄一份。
没有条目又该有的，记一条「缺条目」信号（evolve-check）。

产出两份，落共享 inbox：

- `postmortems/inbox/<id>.entry.yaml`：条目本体（`family` + `cases:`，字段见
  `domain-packs/hardware/entry-schema.yaml`），可带一个 `draft:` 块记出处；升格时剥掉。
- `postmortems/inbox/<id>-postmortem.md`：现象、日志摘录、动作与结果；只作证据，不进库。

条目要现填的六项：现象签名（正则可回放）、层级、日志摘录、命中条目或在库里的新签名、动作与结果、是否复发。
`verified: true` 要求 `sample_log` 至少一个真实日志片段能命中签名；拿不到日志就标 `verified: false`，
它进复核队列而不是被拒。

校验与升格是确定性脚本，不走 groom 的 case 评估：

```
python3 scripts/promote_entry_draft.py postmortems/inbox/<id>.entry.yaml --check
python3 scripts/promote_entry_draft.py postmortems/inbox/<id>.entry.yaml
```

`--check` 只校验；去掉后写入 `knowledge/hardware/<层级>/<id>.yaml`。与既有条目同签名会被拒绝，先合并；
目标已存在时加 `--update` 修订。写完按知识修改流程开 PR，索引由主干重建 job 生成。
