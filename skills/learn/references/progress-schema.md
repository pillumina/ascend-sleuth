# 学习进度文件（learn-progress）schema

`learn` skill 在本地 `learn-progress/` 目录里为每个主题存一份 YAML 进度。
本文件定义文件名、字段与续接时的检查方式；skill 正文只引用这里的字段含义。

## 位置与命名

- 目录：`python3 scripts/shared_dir.py learn-progress` 打印的绝对路径，位于主工作目录下，
  已被 `.gitignore` 忽略，不进 git。
- 文件名：`<slug>.yaml`。slug 用小写 ASCII 字母、数字与连字符，取能概括主题的英文词；
  同一主题复用同一份文件，`topic` 字段保存用户原始说法。slug 已存在但已有文件的 `topic` 不同
  时属于撞名，换更具体的 slug 或问用户，不覆盖原文件。

## 字段

| 字段 | 类型 | 含义 |
|---|---|---|
| `schema` | string | 固定写 `ascend-sleuth-learn/1`，便于以后兼容旧文件。 |
| `topic` | string | 用户说的主题原文。 |
| `target_level` | int | 目标等级，默认 `4`；用户要求完全掌握时写 `5`。 |
| `current_focus` | string | 当前聚焦的子技能 `id`；暂停或完成后保留最后一个。 |
| `status` | string | `in_progress` 或 `completed`。 |
| `subskills` | list | 子技能列表，见下。 |
| `misconceptions` | list of string | 用户表现出的典型误解，供后续复测；每条一句话。 |
| `notes` | string | 已覆盖内容与教学备注的简短摘要，不写逐轮对话。 |
| `history` | list | 只追加的学习路径事件，见下；旧进度文件没有该字段时按空列表处理。 |
| `external_refs` | list | 实际查过的外部资料链接，见下；未用过外部资料时可省略。 |
| `kb_rev` | string | 最近一次写入时的 `git rev-parse HEAD`；取不到时写 `unknown`。 |
| `created_at` / `updated_at` | string | ISO 8601 时间，带时区。 |

`subskills[]` 每项字段：

| 字段 | 类型 | 含义 |
|---|---|---|
| `id` | string | 子技能短标识，小写 ASCII 与连字符，同一文件内唯一。 |
| `name` | string | 给用户看的子技能名称。 |
| `level` | int | 0–5，当前已获得的等级；待复测时可保留旧值并把 `needs_retest` 置为 `true`。 |
| `needs_retest` | bool | `true` 表示依赖的词条变了或没了，下一次要重新验证；技能地图里标 `! 待复测`。 |
| `source_refs` | list | 支撑该子技能的库内词条或 case，见下。 |
| `evidence` | string | 定级依据摘要：哪些题目答对了、哪一次是独立回忆或应用。 |

`source_refs[]` 每项字段：

| 字段 | 类型 | 含义 |
|---|---|---|
| `path` | string | 相对仓库根的文件路径，例如 `references/tools/ascend-msaicerr.yaml` 或 `knowledge/.../xxx.yaml`。 |
| `sha256_12` | string | 写入时文件内容的 sha256 前 12 位十六进制，用来在续接时判断内容是否变过。 |

`history[]` 每项字段：

| 字段 | 类型 | 含义 |
|---|---|---|
| `at` | string | ISO 8601 时间，带时区。 |
| `event` | string | 事件类型：`init`（摸底结束建图）、`level_up`、`level_down`、`focus_switch`、`review_fail`（间隔复习未过）、`assessment`（综合测试结果）、`completed`。 |
| `subskill` | string | 子技能 `id`；全局事件可省略。 |
| `level` | int | 等级变化或复测后的新等级，可选。 |
| `note` | string | 一句话原因或表现，可选；不写题目与回答原文。 |

`external_refs[]` 每项字段：

| 字段 | 类型 | 含义 |
|---|---|---|
| `url` | string | 实际查过的外部资料链接，不记录未打开或未使用的链接。 |
| `title` | string | 页面或文档标题。 |
| `note` | string | 一句话说明它补充了什么；未核实的要写明。 |

## 示例

```yaml
schema: ascend-sleuth-learn/1
topic: Hang 问题怎么定位
target_level: 4
current_focus: log-evidence
status: in_progress
subskills:
  - id: hang-vs-slow
    name: 区分卡死与变慢
    level: 4
    needs_retest: false
    source_refs:
      - path: references/fault-patterns/process-hang.yaml
        sha256_12: 0123456789ab
    evidence: 能说出看哪类日志与超时信号，2 次独立回答正确。
  - id: log-evidence
    name: 从日志取第一手证据
    level: 2
    needs_retest: false
    source_refs:
      - path: references/tools/host-kernel-log-collection.yaml
        sha256_12: 89abcdef0123
    evidence: 能跟着步骤找到日志位置，尚不能独立选对日志文件。
misconceptions:
  - 认为所有 hang 都应该先看框架日志，不管是否卡在硬件通信上。
notes: 已完成 2 个子技能；下一题从日志时间线入手。
history:
  - at: "YYYY-MM-DDTHH:MM:SS+08:00"
    event: init
    note: 摸底完成，初始地图 2 个子技能。
  - at: "YYYY-MM-DDTHH:MM:SS+08:00"
    event: level_up
    subskill: hang-vs-slow
    level: 4
    note: 2 次独立回答正确。
  - at: "YYYY-MM-DDTHH:MM:SS+08:00"
    event: focus_switch
    subskill: log-evidence
external_refs:
  - url: "https://<官方文档域名>/<路径>"
    title: "<文档标题>"
    note: 补充了 <概念> 的官方说明，已核对与库内词条一致。
kb_rev: 4c5582a3
created_at: "YYYY-MM-DDTHH:MM:SS+08:00"
updated_at: "YYYY-MM-DDTHH:MM:SS+08:00"
```

`source_refs` 只记录库内文件，不记录外部网页链接；外部链接写到 `external_refs`，只用于补充说明。
示例里的文件路径与哈希只是格式演示，实际写入进度时用本次检索到的真实路径与哈希。
`history` 是后加的可选字段，`schema` 仍写 `ascend-sleuth-learn/1`；旧文件没有它时按空列表处理。

## 速查摘要

- 文件：与进度文件同目录的 `<slug>.summary.md`，位于被忽略的 `learn-progress/` 下，不进 git。
- 生成时机：课程完成时自动生成；用户说「生成速查」时也可生成。文件已存在时先问用户是否覆盖，
  用户明确要求重做时直接覆盖。
- 内容：主题与目标等级；核心事实、阈值与命令（每条带库内词条路径或 case id 出处）；
  误区与薄弱项；取自 `external_refs` 的实际外部资料链接；待复测的子技能。
- 摘要面向用户随时翻阅，可手工修改；不存逐轮问答原文，外部链接也不写进 `source_refs`。

## 写入与续接规则

1. 新课程摸底结束：按上面字段新建文件，`status: in_progress`，`history` 先记一条 `init`。
2. 等级变化、`current_focus` 切换、复习未过、综合测试、收尾、用户喊停：整份覆盖写，并更新
   `updated_at`；`history` 只追加新事件，不改写旧事件。综合测试通过后把 `status` 改为 `completed`，
   并追加 `assessment` 与 `completed` 事件。
3. `history` 只记事件摘要，不存逐轮问答原文；`evidence`、`misconceptions`、`notes` 各控在一两句话内。
4. 查到并实际用到的外部资料写进 `external_refs`；它不参与漂移检查，也不写进 `source_refs`。
5. 进度文件损坏或字段不符合本 schema：告诉用户路径与问题，不猜内容；用户要重建时先把旧文件
   改名为 `<slug>.yaml.bak` 留底。
6. 续接时若 `kb_rev` 与当前 `git rev-parse HEAD` 不同、任一方为 `unknown` 或 git 不可用，
   逐个检查 `source_refs`：文件不存在或 sha256 前 12 位不一致，就把对应
   `subskills[].needs_retest` 置为 `true`，在对话里告诉用户哪项要重测；复测通过后更新等级、
   哈希并把标记改回 `false`。
7. 第一版不锁文件；同一主题同时只开一场学习。
