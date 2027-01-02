# 跨机交接：把一单诊断移交到另一台机器继续

需要换机器继续排查时，发送方将诊断轨迹与证据打包，接收方导入后核对缺失材料，再用 `/resume-diagnosis` 接续分析。

## 1 做完得到什么

发送方在 `traces/exports/` 下得到展开目录与两种封装：`handoff-<session_id>.zip` 和 `handoff-<session_id>.md`。接收方导入后，在本地 `traces/` 下就能看到同一单记录、已带入的证据以及一份接手简报。

## 2 前置条件与包结构

- 产出侧存在可导出的诊断会话（用 `python3 scripts/export_trace.py --list` 查看）。
- 接收侧具备 `scripts/import_trace.py`。

### 两种传输形态

| 形态 | 适用通道 | 包含内容 |
|---|---|---|
| `handoff-<session_id>.zip` | 文件传输、附件、网盘 | 证据原件齐全，压缩后通常比原文小一个量级 |
| `handoff-<session_id>.md` | 纯文本通道（邮件正文、IM、剪贴板） | 简报、交接单、trace 全文、报告全文及体积允许的证据原文 |

两种形态由同一次导出同步生成，不存在版本分歧。单文件 `.md` 会显式列出因超限未内联的文件，避免接收方误以为现场完整。

### 包内布局

包内路径直接采用 `traces/` 的子集结构，导入后即可被 `resume-diagnosis`、诊断面板和 `trace_metrics.py` 零改动识别：

```text
<session_id>.yaml                本次诊断的 trace
<session_id>.report.md           定位报告（存在时带入）
evidence/<session_id>/**         证据原件
handoff/<session_id>.yaml        机器可读交接单
handoff/<session_id>.README.txt  人读一页说明（含接手命令）
```

元数据放在 `handoff/` 子目录而非根目录，是因为面板与统计脚本都用非递归 `*.yaml` 发现会话；放入子目录可防止交接单被误读成一条空诊断会话。`traces/exports/` 同理不会污染会话列表。

### 包外数据与跨机器边界

交接包只装 `traces/` 子集，下面两类本机文件既不进包也不进 git（四层数据与文件分工见 [diagnosis-observability.md](../mechanism/diagnosis-observability.md) §2、§3.2、§3.3）：

| 未入包内容 | 用途与位置 | 交接后的影响与补法 |
|---|---|---|
| 单次过程明细 | `metrics/entry-activity.local/<session_id>.yaml`（产出侧用 `python3 scripts/shared_dir.py entry-activity-local` 查路径）及 harness 原始日志（`$DSH_HOME/sessions/<工作区>/<session_id>/`，按 `session*.jsonl.zstd` 与 `session.jsonl` 匹配，如 `session.v4.jsonl.zstd`） | 接收方看不到原机器的逐步工具调用与 token 消耗；需明细时向产出侧单独索取文件，需重算成本时一并复制原始会话日志；仅有 trace 跑 `trace_entry_activity.py --apply` 只能算出条目触达，不含工具与 token |
| 部署标识 | 用户配置 `~/.config/ascend-sleuth/deployment-id`（Windows 在 `%APPDATA%` 下） | 接收机使用自己的部署标识，不继承发送方身份 |

已合入 git 的跨部署数据双方都可见：各部署的覆盖式活动快照 `metrics/entry-activity.d/deploy-<部署>.yaml`（历史周文件 `2026-W42.yaml` 为只读存档）、聚合结果 `metrics/entry-activity/<部署>.yaml` 以及现场报告 `metrics/field.d/` 与 `metrics/field.yaml`。条目统计已采用无游标全量重算且按部署分账，不需要传递任何结算游标，接收方在本机重算时结果自然归入本机部署。

### 交接单字段（`handoff/<session_id>.yaml`）

| 字段 | 含义 |
|---|---|
| `schema` | `ascend-sleuth-handoff/1`，导入侧校验前缀，不识别即拒收 |
| `session_id` / `exported_at` | 会话编号与导出时间，二者共同作为包指纹用于去重 |
| `origin` | 来源主机名、检出路径、知识库版本 `kb_rev` 及其来源（`trace` 或 `current-checkout`） |
| `intent` / `intent_source` | 交接意图（`continue` 继续定位、`verify` 复核结论、`escalate` 转上游）及来源 |
| `intent_note` | 人工附言，说明外带原因与优先关注点 |
| `session` | 状态快照：`status`、`current_step`、`summary`、`active_case`、`excluded_cases` 与环境标签 |
| `needs` | 待补信息：未收尾单取 `last_action`，否则退到最近一条 `evidence.missing`；已收尾单为空 |
| `contents` | 包内文件清单、总字节、未纳入列表 `omitted` 及报告文件名；交接单自身 `bytes` 为 `null` |
| `src_refs` | 读过的源码仓库与提交（`org/repo@ref`）；源码缓存不入包，接收侧按需用 `src_fetch.py` 拉取 |
| `redaction` | 脱敏声明（`none`、`raw-evidence` 或 `redacted`）及说明 |
| `imported` | 导入后由接收侧追加：导入时间、目录、是否改名、知识库版本比对结果与来源指纹 |

## 3 操作步骤

### 产出侧导出

```bash
python3 scripts/export_trace.py --list
python3 scripts/export_trace.py <session_id> [--intent continue|verify|escalate] [--note "…"]
```

- **体积上限**：默认单证据文件 20 MB、证据总量 200 MB（`--max-file-mb`、`--max-total-mb` 调整，`--include-all` 取消上限）；单文件 `.md` 内联默认单文件 256 KB、总量 8 MB（`--md-inline-kb`、`--md-total-mb`）；超限文件记入 `omitted` 并在终端列出。
- **权限受限自动改道**：当 `<traces>/exports/` 不可写（例如面板子进程沙箱报 `[WinError 5]`）且未指定 `--out` 时，脚本按「主检出 `.handoff/` → 当前工作目录 `.handoff/`」顺序寻找可写目录，在终端提示改道路径并在 `--json` 的 `fallback` 字段给出 `requested`、`dir`、`reason`。显式传入 `--out` 时绝不改道，不可写则直接失败。改道不影响包内容与接收校验。
- **重复导出**：导出路径固定，重复导出会先校验旧目录确实含 `<session_id>.yaml` 或 `handoff/<session_id>.yaml`，再清空重建（防止 `--out` 误删无关目录），写出后校验「交接单清单与目录树一致」。因 `exported_at` 与 zip 时间戳会变化，两次导出不会逐字节相同。
- **退出码**：`0` 成功（含改道）；`2` 找不到会话或参数非法；`3` 写入失败。

在诊断面板中展开会话卡片可直接点「导出交接包」并三选交接意图（默认「继续定位」）。该按钮直接执行导出并回报路径，只读 trace 与证据，不修改知识库或原记录。

### 接收侧导入与续接

```bash
python3 scripts/import_trace.py <包.zip | 包.md | 包目录>
python3 scripts/import_trace.py <包> --dry-run
```

脚本按四步执行并打印接手简报：

1. **合法性校验**：检查 `schema` 前缀、trace YAML 可解析且与交接单 `session_id` 一致，任一不符直接拒收。
2. **缺失材料分类**：明确区分三类：trace 引用但清单没有（发送方未打包）、清单有但包里没有（传输丢失）、`.md` 因体积限制未内联（需改传 `.zip`）。
3. **写入 `traces/` 与去重改名**：若 `exported_at` 与源 `session_id` 均与本机已有交接单一致，视为重复导入，不重复写入；若仅 `session_id` 冲突（例如发送方补充证据后重新导出），自动改名为 `<session_id>-imported-<n>` 并同步改写 trace 内的 `session_id`、`evidence.files` 与 `report_file`（传 `--no-rename` 则直接报错）。
4. **知识库版本比对**：先尝试 fetch，再将 `origin.kb_rev` 与远端跟踪分支短 sha 比对（无远端时退回本机 `HEAD` 并提示可能落后）。比对结果分为一致、不一致、无法比对（上家未记录版本、同步关闭或离线、fetch 失败）三态；版本不一致或 fetch 失败只给风险提示，不阻塞导入。

- **退出码**：`0` 已写入（含重复导入跳过）；`2` 包非法；`3` 写盘失败；`4` 同名冲突且指定了 `--no-rename`。

导入完成后运行 `/resume-diagnosis` 即可常规续接，技能会自动读取 `traces/handoff/<session_id>.yaml` 中的交接意图、待补项与缺失清单（口径见 `skills/resume-diagnosis/SKILL.md`）。

## 4 怎么确认做对了

- 产出侧同时生成展开树、`.zip`、`.md`，且通过内部清单一致性校验。
- 接收侧输出完整接手简报，缺失材料按三类列清，版本比对给出明确三态。
- 可运行 `python3 scripts/check_handoff.py`（加 `--fixtures-only` 跳过本机真实 trace 段）执行全流程往返自检，覆盖 zip 与 md 通道、改名、去重、`--no-rename`、非法包、版本比对与全新机器场景，以末行「全部通过」为判据。该脚本按 `CLAUDE.md` 的准入标准暂不进 CI。

## 5 边界与出错处理

- **截断检测**：`.md` 通道会比对声明字节与实到字节，偏差明显时直接点名告警，防止残缺日志冒充完整现场。
- **脱敏责任在传输通道**：`--redacted` 与 `redaction` 字段仅为声明，脚本不会替你脱敏，也不会拦截原始客户日志外发。外转内一般可控，内转外需由人按数据安全规范先行脱敏。
- **明确不做的事**：本机制仅用于单向摆渡，不做跨机双向同步（同网共享目录或 git 仓库应直接共享 `traces/`）、不做交接包集中归档，也不自动合并两边分别开展的同题会话。

## 6 怎么退回去

- **撤销导出**：直接删除 `traces/exports/<session_id>/` 及对应的 `.zip`、`.md` 文件（或改道目录 `.handoff/` 下的同名产物）即可；导出不改动源 trace 与知识库。
- **清理导入**：导入脚本不提供反向卸载命令，按 `traces/` 目录常规清理对应 `<session_id>` 的轨迹、报告、`evidence/<session_id>/` 与 `handoff/<session_id>.*` 即可。
