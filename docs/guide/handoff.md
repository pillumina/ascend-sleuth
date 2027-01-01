# 跨机交接（把一单诊断交到另一台机器继续）

换一台机器继续排查时，发送方导出诊断记录和证据，接收方导入后核对缺少的材料。双方可以按下面的步骤确认哪些文件已带上、哪些仍需单独提供。

## 1 做完得到什么

发送方会在 `traces/exports/` 下得到 `handoff-<session_id>.zip` 或 `handoff-<session_id>.md`。接收方导入后，在 `traces/` 下就能找到同一次诊断的记录和已提供的证据。

## 2 前置条件

导入脚本负责把文件放到正确的目录，并列出没有随包带来的材料。再用 `/resume-diagnosis` 核对已知事实、补充缺少的证据，继续上次的排查。

- 产出侧要有一单可导出的会话（`python3 scripts/export_trace.py --list` 看哪些会话可以导出）。
- 接收侧要有 `scripts/import_trace.py`。

### 两个投影，一份内容

| 形态 | 走什么通道 | 带什么 |
|---|---|---|
| `handoff-<session_id>.zip` | 文件通道（盘中转、附件） | 证据原件全带，压缩后通常比原文小一个量级 |
| `handoff-<session_id>.md` | 只认文本的通道（邮件正文、IM、剪贴板） | 简报 + 交接单 + trace 全文 + 报告全文 + 体积允许的证据原文 |

两份都由同一份源生成，不存在「哪份是最新的」问题。md 投影里显式列出没带进来的文件（超过内联上限的、总量超限的）——不列的话接手方会把不完整的现场当成完整现场。

### 包内布局：`traces/` 的子集

```
<session_id>.yaml              本次诊断的 trace
<session_id>.report.md         人读定位报告（有则带）
evidence/<session_id>/**       证据原件
handoff/<session_id>.yaml      交接单（机器可读）
handoff/<session_id>.README.txt  给人看的一页说明（接手命令就在里面）
```

相对 `traces/` 是这个布局的全部约定，故意不发明新结构：于是导入退化成「落位」，`resume-diagnosis`、诊断面板、`trace_metrics.py` 全都零改动就能看见这一单（它们只认这个布局）。若换成 `packages/<sid>/…` 之类的新结构，就得改四处读取端才认得。

元数据放 `handoff/` 子目录也有一条具体理由：`traces/` 的会话发现是非递归的 glob `*.yaml`（面板与 `trace_metrics.py` 都是），所以 `handoff/`、`evidence/` 不会被误读成一单会话。交接单要是直接放 `traces/<sid>.handoff.yaml`，面板会把它当成一单没有轨迹的会话显示出来。

### 包里没有的本机件

记录分两处：留在产生它的那台机器上的明细，与进 git 的记录（[diagnosis-observability.md](../mechanism/diagnosis-observability.md) 第 2 节与 3.3 的表）。交接包只装 `traces/` 的子集，下面两件既不在包里、也不在 git 里。

| 本机件 | 里面有什么 | 交接时意味着什么 |
|---|---|---|
| `metrics/entry-activity.local/<session_id>.yaml` | 这一单的步骤计数、逐次工具调用与 token 账单 | 接手方看不到这一单的过程明细。它的原料（harness 会话日志）同样只在上家那台，在 `$DSH_HOME/sessions/<工作区>/<session_id>/` 下（文件名不写死：按 `session.*jsonl.zstd` 通配识别，当前实测是 `session.v4.jsonl.zstd`） |
| `.settle-state.json` | 结算与汇总的幂等状态：现场反馈与 issue 回放外部验证各结算过哪些事件、汇总时每个会话的累计计数到哪 | 接手方这台不知道上家算过哪些事件，也不继承上家的游标 |
| `.local/deployment-id` | 这台机器的部署标识，首次上报现场读数时生成 | 接手方不继承：新机器生成新标识，上家的现场读数留在上家标识下 |

进 git 的那部分接手方看得到：记录源 `metrics/entry-activity.d/<周>.yaml` 与聚合后的生成物 `metrics/entry-activity/<部署>.yaml`，只要上家那份已经合入。现场读数是另一族：上家的报告在 `metrics/field.d/<上家标识>-<时间>.yaml`，接手方新跑出来的报告带新标识。`metrics/field.yaml` 按部署分组列出两者，不合并计数。生成物按 `deployment` 分组，一个部署一份，两份不合并，所以上家那台记下的选中、加载、解决计数不会变成接手方这一份里的数；接手方在自己这台跑结算与汇总时，给接入的这一单另写一套行，落进自己部署的生成物。

要补的只有过程明细，游标不用补：

1. 要这一单的步骤、逐次工具调用与 token 账单，向产出侧要 `metrics/entry-activity.local/<session_id>.yaml`（产出侧路径：`python3 scripts/shared_dir.py entry-activity-local`）。
2. 要重算这一单的工具与成本，把 harness 会话日志一起带过来，放进本机 `$DSH_HOME/sessions/<工作区>/<session_id>/` 下（保留原文件名，形如 `session.v4.jsonl.zstd`，按 `session.*jsonl.zstd` 通配识别）；只拿 trace 跑 `python3 scripts/trace_entry_activity.py --apply`，取得到条目触达，取不到工具与 token。
3. 游标不继承是设计本身：记录按部署分组，同一单的回报在两台各记一行、分属两份生成物，不跨部署相加（[diagnosis-observability.md](../mechanism/diagnosis-observability.md) 3.5）。

### 交接单 `handoff/<session_id>.yaml`

| 字段 | 含义 |
|---|---|
| `schema` | `ascend-sleuth-handoff/1`；导入侧按前缀校验，不认就不落位 |
| `session_id` | 这一单的 id（导入侧用它判同名冲突） |
| `exported_at` | 导出时刻。与 `session_id` 一起构成「这份包」的指纹，用于识别重复落位 |
| `origin` | 来源主机名、检出路径、知识库版本 `kb_rev` 及其来源（`trace` 或 `current-checkout`） |
| `intent` / `intent_source` | 交接意图：`continue`（继续定位）/ `verify`（复核结论）/ `escalate`（转上游）；标了是人指定还是按 `status` 推导 |
| `intent_note` | 人手写的一句话（为什么带出去、接手方先看什么） |
| `session` | 上家那一单的状态快照：`status`、`current_step`、`summary`、`active_case`、`excluded_cases`、框架/平台/类别 |
| `needs` | 接手方该先问什么：未收尾单取顶层 `last_action`（当前提问），没有才退到最近一条 `evidence.missing`；已收尾单为空 |
| `contents` | 包内清单（路径/字节/类型）、总字节、未纳入清单 `omitted`（含原因）、报告文件名 |
| `src_refs` | 这次读过哪些源码（`org/repo@ref` 与引用到的文件）；源码缓存是本地件，接收侧要自己取 |
| `redaction` | `none` / `raw-evidence` / `redacted` 与说明 |
| `imported` | 导入侧落位后追加：导入时刻、落位处、是否改名、导入时的知识库版本与是否匹配、来源指纹 |

`contents.files` 里交接单自身的 `bytes` 是 `null`：写它的时候还不知道它多大，填一个数必然是错的。

## 3 步骤

导出与接收是两条路径：产出侧在有过这次诊断的那台机器上执行，接收侧在要接着定位的那台机器上执行。

### 产出侧

1. 看哪些会话可以导出，然后导出。

```
python3 scripts/export_trace.py <session_id> [--intent continue|verify|escalate] [--note "…"]
python3 scripts/export_trace.py --list          # 看哪些会话可以导出
```

2. 产出落在 `<traces>/exports/`：`<session_id>/`（包内树）、`handoff-<session_id>.zip`、`handoff-<session_id>.md`。`traces/exports/` 也是非递归 glob 看不见的目录，不污染会话列表。

   **写不进去时改道**。`<traces>/exports/` 不可写时，脚本按「主检出的 `.handoff/` → 会话工作区的 `.handoff/`」顺序找第一个能写的位置，并在人读输出里给一行「导出目录改道：<本想去哪> 写不进去（<错误码与系统文案>），本次落在 <实际目录>」；`--json` 的 `fallback` 字段给同一事实（`requested` / `dir` / `reason`）。主检出排在前，是因为 `traces/` 这类运行时件锚在主检出：worktree 被清理时它下面的 gitignore 件会一起消失。

   最常见的触发条件是面板。面板让子进程可写的范围与会话工作区同源，不覆盖主检出下的 `traces/`，报 `[WinError 5] 拒绝访问`，而同一条命令在终端里能成功——差别在谁给的写权限。

   改道不改变包内容：接收侧读的是包与交接单，目录名不参与校验。指定 `--out` 时不改道——那是显式选择，写不进去就失败，失败文案里写明去掉 `--out` 会改道。

3. 体积策略默认单文件 20 MB、证据总量 200 MB，超限的文件进 `omitted` 并在屏幕上列出来（`--include-all` 关掉上限）。默认值不是判据，是防呆——真要在通道里传大包，按你们的通道容量调参数，或者接受「这些文件另行索取」。

退出码：`0` 产出成功（含改道）；`2` 找不到会话或参数不合法；`3` 写盘失败（含候选目录都写不进去）。

### 接收侧

1. 落位。

```
python3 scripts/import_trace.py <包.zip | 包.md | 包目录>
python3 scripts/import_trace.py <包> --dry-run     # 只校验，不落位
```

2. 脚本按顺序做四件事，然后打印一屏接手简报：

   1. 校验：交接单 `schema` 认得、trace 能解析、交接单与 trace 的 `session_id` 一致。不一致就拒收——包坏了比包不完整更危险，落位一份自相矛盾的 trace 会污染后续所有归因。
   2. 点出缺件：分三类说清，不合并成一句「缺文件」——trace 引用了但包内清单里也没有（上家就没打进包）、清单里有但包里没有（传输丢件）、单文件 md 投影未内联（体积上限，需要 zip）。
   3. 落位：按包内布局写进 `traces/`。同名冲突时不覆盖、也不自动合并，落成 `<session_id>-imported-<n>`，并把 trace 内部的 `session_id`、`evidence.files` 路径、`report_file` 一起改写（不改写就会指向不存在的文件）。同一份包重复接手（`exported_at` 与源 `session_id` 都对上）不重复落位——重复落位会在 `traces/` 里留下两单一模一样的记录，给误诊归因和指标添噪声。
   4. 比对知识库版本：先 fetch，再拿交接单的 `origin.kb_rev` 与本机远端跟踪引用 `<remote>/<branch>` 的短 sha 比，结果分三态：

      - 一致：两边是同一版。
      - 不一致：简报里把后果讲出来——`excluded_cases` 里的 id 可能不存在、候选排序可能不同、甚至那条 case 当时还没沉淀。拦下来只会让人绕过它。
      - 无法比对：分四种情况说明，简报里都以本机知识库为准。
        - 上家未记录版本：不联网，直接说无法比对。
        - 同步关闭（`disabled`）或部署声明离线：不联网，说未比对。
        - fetch 失败：联过网但没拿到可比值，点出失败原因。

      没有远端时退回本机检出：拿它和本机 HEAD 比，并说明可能落后。

      fetch 失败不阻塞落位，简报里点出失败原因——版本比对是提示，不是准入条件。

退出码：`0` 已落位（含「重复导入，未重复落位」）；`2` 包不合法；`3` 落位写盘失败；`4` 同名冲突且指定了 `--no-rename`。

### 重复导出与重复接手

产出侧：路径是确定的（`<traces>/exports/<session_id>/` 与 `handoff-<session_id>.{zip,md}`），再导一次覆盖同一个位置，不会堆出 `-1`、`-2` 副本。导出前会先清掉上一次的产出树，所以从源里撤掉的证据文件不会残留在包里；落盘后还会校验「交接单清单 == 树」，不一致就直接失败（不自相矛盾的包发出去）。清旧树只对认得出来的上一次产出做（含 `<session_id>.yaml` 或 `handoff/<session_id>.yaml`）；认出不来就拒收且不动那个目录——`--out` 可以指到任何地方，不能对它删目录。

两次导出不是逐字节相同：交接单的 `exported_at` 会变，zip 里也带文件时间。要「同一份包」就以手上那份文件为准，别指望重导一次得到同样的字节。

接收侧按「这份包」认重，不按会话认：`exported_at` 与源 `session_id` 都对上才判为同一份，不重复落位；两份不同的导出各算一单，第二份落成 `<session_id>-imported-<n>`——它们可能内容一致，也可能不同（上家在两轮之间补过证据），要不要合并是判断，脚本不替人决定。

「已经导出过了」不阻断再导一次：导出只读源、只写 `traces/exports/`，重导就是刷新那个位置的内容。

### 接手方怎么用

落位之后是 `/resume-diagnosis` 的常规续接，唯一多出来的一步是读 `traces/handoff/<session_id>.yaml`（外来单才有）：交接意图、上家的待补材料、缺件清单。它的取值口径写在 `skills/resume-diagnosis/SKILL.md`。

面板上，问题卡片展开后有「导出交接包」——它是直接动作（面板调脚本、就地回报路径与清单），与卡片上其余按钮「生成一条复制到对话的指令」不同：导出只读 trace 与证据，落一个 `traces/exports/` 下的运行时件，不动知识库、不改 trace 内容，删掉目录即撤销。同一行还有交接意图的三选一（默认「继续定位」）。

## 4 怎么确认做对了

- 产出侧：产出树、zip、md 都出现；落盘后校验「交接单清单 == 树」，不一致就直接失败。
- 接收侧：打印一屏接手简报；缺件分三类点出；版本比对先 fetch 再比本机远端分支，得到一致 / 不一致 / 无法比对三态。
- `python3 scripts/check_handoff.py` 用合成测试样例把 zip 通道、md 通道、改名、重复、`--no-rename`、非法包、版本一致/不一致、全新机器（`traces/` 还不存在）、文件名与 `session_id` 不同的历史单逐条真跑，并另跑一段本机真 trace 的端到端（CI 检出里没有 `traces/`，那一段会如实跳过）。判据是末行「全部通过」，不是断言条数。
- `check_handoff.py` 目前不进 CI：它是一次性写就的往返自检，还没有两次以上真实复发的记录；进 CI 的判据见 `CLAUDE.md` 的「Check-admission criterion」。

## 5 出错了怎么办

- 校验失败（退出码 `2`）：交接单 `schema` 不认得、trace 解析不了、交接单与 trace 的 `session_id` 不一致。拒收，不落位。
- 同名冲突且指定了 `--no-rename`（退出码 `4`）：不覆盖，报错；不加该参数时落成 `<session_id>-imported-<n>`。
- 落位写盘失败（退出码 `3`）：写盘错误。
- 缺件三类：trace 引用但包内没有、清单有但包里没有、md 投影未内联。md 通道有截断检测，声明字节与实到字节差得多时点名——截断的证据比没有证据更危险，它看起来是齐的。
- 版本不一致：`excluded_cases` 里的 id 可能不存在、候选排序可能不同、甚至那条 case 当时还没沉淀。这是提示不是阻塞。
- `redaction` 只是声明。导出不会替你做脱敏，也不会阻止你把含原始客户日志的包发出去——真正的闸门在你们的数据通道上，不是面板或脚本。外→内一般无碍；内→外是把客户现场日志与源码摘录带出去，按你们的规则处理。方向由人判断，交接单只记录当时的状态。
- 未做的：跨机双向同步（这套是单向摆渡用的；两台机器在同一张网里能共享同一个 git 或目录时，正确做法是共享 `traces/`，不是打包）；交接包历史的集中归档（`traces/exports/` 是本地运行时件，按需清理）；自动合并两边各开一单的同一问题（那是判断，交人）。

## 6 怎么退回去

- 删掉 `traces/exports/` 下对应的产出目录即撤销导出：导出只读 trace 与证据、只写 `traces/exports/` 下的运行时件，不动知识库、不改 trace 内容。
- 重复导出会覆盖同一个位置的内容，不会堆出 `-1`、`-2` 副本。
- `traces/exports/` 是本地运行时件，按需清理。
- 落位后的单如需撤销，原文没有给出删除命令；按 `traces/` 的常规管理处理。
