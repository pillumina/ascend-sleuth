# Diagnosis Trace（trace 写账速查卡）

诊断每一步都往 `traces/<session_id>.yaml` 追加记录，用于误诊归因：区分 **case 错**（改知识 YAML）与**执行错**（改 skill 正文）。本机装了 `trace_note` 插件（Trace 外置模式开启）就用插件写；没有插件就用 `python3 scripts/trace_event.py`。本文只放运行期最小契约；每个动作的必填、选填与合法枚举跑 `trace_event.py schema` 看，不在这里背。

## 三个入口分工

| 入口 | 管什么 |
|---|---|
| `python3 scripts/trace_begin.py --slug <日期>-<issue 号>-<短名> --framework … --platform … --category …` | 建单。`session_id` / `harness_session` / `created_at` / `kb_rev` 由脚本填；`$DSH_SESSION_ID` 取不到就留空，不猜。同时建 `traces/evidence/<slug>/` |
| `python3 scripts/trace_event.py append / set / schema` | 诊断进行中。`append` 往 `trace[]` 追加 agent 事件，`set` 更新运行期顶层字段（`cases_used` / `active_case` / `excluded_cases` / `workload_type` / `external_evidence` / `report_file` / `last_action` / `sediment_candidates` 等）；枚举与必填当场校验，写错报合法取值且不落盘 |
| `python3 scripts/trace_transition.py <sid>` | 状态轴与内容轴：`--to` 收尾、`--field report` 现场回报、`--field content` 写 `summary` 与三段时间线、`--field candidate` 回写沉淀候选。`trace_event.py` 碰这些字段会拒绝并指到这里 |

traces 目录开工先解析一次：`python3 scripts/shared_dir.py traces`，打印的绝对路径全程用（它锚在主检出，从 worktree 干活也落在同一处）。

## 最常用五条

```bash
# 开屏：外部查证工具在不在（on | off），并定当前步（事件默认取顶层 current_step）
python3 scripts/trace_event.py set <sid> --external-evidence on --set-json '{"current_step": 2}'

# 路由决策：routed 必写，没命中写 []
python3 scripts/trace_event.py append <sid> --action triage --output '<给用户的结论>' --reason '<依据>' \
  --fields-json '{"routed":["inference/vllm-ascend/","common/"],"workload_type":"inference",
                 "workload_type_source":"evidence","category":"interrupt","branch":"interrupt"}'

# 先验查询：每个触发点都留一条，skipped 必写 reason
python3 scripts/trace_event.py append <sid> --action reference_lookup --output '<用了哪个事实>' \
  --fields-json '{"purpose":"signature","outcome":"hit","ref_id":"<词条 id>","platform":"A3-910C"}'

# 命中与线索：hit 联动写 active_case 与 cases_used；只当线索的 case 另记一条
python3 scripts/trace_event.py append <sid> --action hit --output '<结论>' --fields-json '{"case":"<CASE-ID>","ref_ids":[]}'
python3 scripts/trace_event.py set <sid> --cases-used '<CASE-ID>:mismatch:symptoms+quickly_check' --last-action '等 <哪份材料>'

# 收尾：状态、收尾方式、stop_reason、summary 都走它；时间线内容另给 --content-file
python3 scripts/trace_transition.py <sid> --to resolved --stop-reason resolved_confirmed --severity benign \
  --fix-emitted true --summary '<摘要>'
```

`ts`（epoch 毫秒）与顶层 `updated_at` 由 `trace_event.py` 自动填；事件属于第几步取 `--step`，不给时取 `current_step`。`report` 事件同步顶层 `report_file`（只写文件名，不带 `traces/` 前缀）。

## 事件按步怎么记

| 步 | 必留事件 |
|---|---|
| 1 | `user` 事件（手写，含 `evidence`）；现场事实与时间线走 `trace_transition.py --field content` |
| 2 | `triage`（语义兜底另记 `triage_semantic`）；`reference_lookup` 两条：`purpose: signature` 与 `background` |
| 3 | `load_index`、`quickly_check`、`load_full`；`reference_lookup` 的 `collect` / `fix` |
| 4 | `run_check`、`hit` 或 `miss`；读了设备面条目记 `reference_lookup` 的 `cross_domain` |
| 5 | `reference_lookup` 的 `procedure` + `procedure_follow`、`tier3`、`source_analysis`、`external_lookup` |
| 6 | `report`（修订报告再记一条）；`resume` 续接时第一条 |

`attribution`（误诊归因）在工程师回报没解决时记：`verdict` 取 `case_error` / `execution_error`，`component` 写 `reference:<id>` / `entry:<id>`，`attribution_scope` 取 `procedure` / `entry_action` / `fix_basis`。`feedback` 事件由 `--field report` 产生，不手写。

## 行文要求

- `output` 给用户看：本步对用户意味着什么。`reason` 记决策依据：为什么命中此分支、比对了哪些候选、为何排除、证据链。两者分开写，缺一不可；没有 `reason` 的结论无法归因。
- `summary` 按五块写：现象（含读数）、排除链、根因、处置、状态，没有的块跳过；第一句先写能单独读懂的问题与结论。
- 读者没有会话上下文也没读过报告：首次出现的简称当场展开；证据原值（case / issue 编号、`文件:行号`、命令、数字、报错原文）照抄，不翻译。
- `hit` 的 `case` 只写真实 case id；上游定案、跨队说明写进 `output`。顶层 `active_case` 同理，占位串 `pending-investigation` 只属于 `feedback.case`。
- 完整条目与必须保留的四类原值见 `report-template.md` 的「行文规范」；论证层见 `docs/spec/writing-norms.md`。

## 证据原件纪律

- `user` 事件 `{role: user, step, content, evidence}` 仍手写。短原文 → `evidence.inline` 存完整原文；长命令 / 配置 / 日志块 / 附件 → 先写 `traces/evidence/<session_id>/<名>.txt`，`evidence.files` 用相对路径引用，`inline` 只留一行指向。不写摘要，不把原文压成指纹。
- 不手写不存在的引文：工程师交来原件时才填 `evidence.quotes: [{file, line, quote}]`，`quote` 逐字复制，长行截断显式标 `...`；粘贴件不填 `quotes`，写一句「无原件可核」。写报告前跑 `python3 scripts/verify_evidence.py <trace> --root <原件根>`，核不过的引文不能支撑结论。
- 外部获取（`web_search` / `gh api` / 源码 grep）记到 agent 事件：`source_analysis` 的 `tool_calls` 写 `[<工具>: <拿到什么事实 / 失败原因>]`，记「用了哪个事实」而非「抓了整页」，失败的源也记；取过源码时 `repo` / `ref` / `fetch_exit` 与 `verify` 齐写。
- 值里含 ` #` 或 `: ` 必须加引号，否则被当注释或新键、值被静默截断；`external_evidence` 的 `on` / `off` 也要引号，裸写 `on` 会解析成布尔。

维护者口径（`origin` / `harness_session` / `kb_rev` 等派生字段、零执行评估三项记录、成本窗口的关联键）见 `docs/mechanism/records.md` §3.8。
