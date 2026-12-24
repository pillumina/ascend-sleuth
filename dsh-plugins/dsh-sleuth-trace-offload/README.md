# dsh-sleuth-trace-offload

DeepSeek Harness（DSH）插件：按 issue #794 的设计，把诊断 trace 中的两类内容分开记录。

- **主代理当场判断**：通过 `trace_note` 工具写下只有此刻才知道的判断：走了哪条路、排除了哪个候选、命中哪个 case、怎么理解用户反馈、如何收尾。工具只校验参数格式并立即回执，不写文件；判断随 assistant 消息提交进 DSH 会话日志。
- **后台确定性收集**：`lib/collector.js` 从会话日志读取用户原话、工具参数与结果、`trace_note` 参数，复制有上限的逐字摘录和事件指针；`py/trace_offload_store.py` 在每会话写锁内用临时文件整体替换 `traces/<slug>.yaml`。
- **后台报告**：全路收尾时后台模型读取固定快照（判断记录 + 原始会话切片），返回 `report.md` 和面板需要的结构化字段；`report_lint.py` 通过后由写入器写回 trace，失败只重试报告并标 `report_failed`／`report_status: failed`。
- **沉淀状态回写**：`/to-postmortem` 产出草稿后由主代理调用 `trace_sediment_state` 工具，把来源 trace 的 `sedimented.state` 置 `submitted`（`/knowledge-groom` 转正后置 `knowledge` 或 `archived` 并可带 `case_id`）；工具走 `trace_transition.py` 的词表、后台写入器同一把按会话锁，并追加 `sediment_history` 审计。手工模式继续用 `trace_transition.py`。

## 实现范围与兼容性

本插件只实现 DeepSeek Harness（DSH）的 profile 插件接口，依赖 DSH 的会话事件日志、`ctx.tools.register`、`systemPrompt.context`、`tools.guard` 与 `agent/turn-stopping`。当前只在 DSH 0.3.0-rc.2 上做过自动化测试和真实 headless diagnose replay；`engines.dsh` 为 `>=0.3.0-rc.2 <0.4.0`；0.3.x 内小版本升级仍需复验上述接口，0.2.x 不作为兼容范围。其他 agent 运行时不能直接安装本插件，继续使用现有手工 trace 路径；移植需要独立的会话事件、工具注册和回合生命周期适配层。

## 安装

在 ascend-sleuth 仓库的 DSH 会话里执行 `/preload-panel` 会按默认包清单安装本插件（第七个包）；也可以用下列命令单独安装或补装：

```bash
<dsh> plugin --profile <profile> add "<仓库绝对路径>/dsh-plugins/dsh-sleuth-trace-offload"
```

插件默认关闭，安装后不会改变原手工 trace 路径；在 DSH 设置页的 Ascend Sleuth → Async Trace 里开启。当前只支持 DSH 0.3.0-rc.2 到 <0.4.0。`scripts/panel_install.js --all` 也会把它与面板包等其余六个包一起安装。

## 模块边界

| 模块 | 职责 |
|---|---|
| `lib/collector.js` | 验证 `trace_note`、提取判断、从会话事件推导事实、证据默认绑定、缺口结构检查、报告快照切片 |
| `py/trace_offload_store.py` | YAML 写入器：每会话锁、原子替换、保留面板/工作流字段、判断效果只应用一次、报告字段与修订记录写回、旧手工 trace 冲突保护 |
| `lib/report.js` | 报告提示词、严格 JSON 解析与结构化字段校验；报告模型不直接写 YAML |
| `lib/index.js` | DSH 接线：动态注册 `trace_note` 与 `trace_sediment_state`、订阅 `session/event`、旁路提示词、写保护、设置页接口、单并发报告任务 |
| `lib/dsh-adapter.js` / `lib/sleuth-contract.js` / `lib/core.js` | 宿主适配、仓根与动作词表/写保护契约、配置读写 |

## 运行机制

1. 默认关闭（保守档）。配置来自仓库根目录 `.local/settings.json` 的 `trace_offload` 段；`enabled: false` 时不注册 `trace_note` / `trace_sediment_state`、不写 trace，主代理按原手工路径写 trace 和报告。
2. 开启后默认 `report: full`：诊断中主代理只调用 `trace_note`（一次可传多条 `notes`），后台生成 trace，全路收尾后生成报告；用户显式发起 `/to-postmortem` 或 `/knowledge-groom` 后，用 `trace_sediment_state` 回写来源 trace 的沉淀状态。设置 `report: off` 可切到轻量档：仍记录判断和事实，但不调用报告模型，不生成 `report.md` 或后台报告字段；trace 写入 `report_mode: off`，面板显示轻量档未生成报告。轻量档下收尾不要求 `report: true`；此前已生成的旧报告保留，但不再更新。
3. `trace_note` 字段不合法当场拒绝；收集器按 `toolCallId` 关联回执，被拒绝的调用整条跳过，回执未到的先不落、等下一次 flush。调用所在回合已经结束（调用之后出现 `turn/end` 或 `turn/start`）仍没有回执的，说明进程可能在回执落盘前退出：判断照常写进 trace，并记一条 `missing_note_receipt` 缺口；回执已到且被拒的调用整条跳过。没有回执且回合已结束的 resume 调用按失败处理——不设 `resume_from`、不再阻塞后续写入，也照记缺口。resume 会话的 `resume_from` 还在未确认的 `trace_note` 里时也先不落盘，避免先按新会话建出第二份 trace，之后若已有普通成功判断则改按新会话继续。合法调用之间漏写关键判断进入 `gaps`，不自动生成 `hit`、`feedback` 或收尾事件。`report_file` 只接受 `traces/<单文件名>.report.md`，不合规的从判断里剥离并记入 `gaps`。
4. `step` 按 1–6 原样保存，不做单调钳制；`current_step` 取最后一条主代理判断。隐藏 `[//]: # (step:N)` 标记和旧模型补丁路径已删除。收尾 `summary` 全路按手工五块写、合计不超过 600 字（第一句作标题句），快路一句话即可；同一条 note 同时写 note 级 `summary` 与 `transition.summary` 时以 note 级为准，后者只作旧调用的兜底。
5. 写入器只重算会话派生字段（`trace[]`、`gaps`、`current_step` 等），原始事实摘录写入 `traces/.offload/<slug>.facts.jsonl` 旁路文件，trace 只保留 `facts_file` 与 `facts_count`；面板和指标不读旁路文件，主 trace 保持在接近手工 trace 的量级。写入器原样保留 `status`、`summary`、`feedback`、`reports`、`sedimented`、`sediment_history` 等工作流字段，并保留面板脚本与 `trace_sediment_state` 通过 `trace_transition.py` 写入的值。
6. 面板需要的 `incident_env`、`incident_timeline`、`failure_process`、`upstream_timeline` 继续留在 trace，由报告任务返回结构化结果写入；`revisions` 由写入器在字段变化时追加。报告过期时旧字段保留并标 `report_status: stale`。
7. 旧的手工 trace 不被覆盖：同会话已有 trace 且没有 `trace_producer` 标记时，写入器返回 `E_MANUAL_TRACE`，插件把该会话退回手工模式：停止该会话的后台写入与报告，撤销该会话的 `traces/` 写保护并停止注入外置提示词，改为注入一份稳定的手工回退说明（含冲突文件名与恢复外置的路径）。DSH 把运行时上下文作为持久快照只记录一次，文本不变不会重复发送，压缩移出后会重新注入。仓库级 `enabled` 和其他会话不受影响；回退状态不落盘，重启后会重新检测。
8. 报告单任务、按固定快照生成。任务开始时写入 `report_status: running` 与 `report_started_at`，这一步失败会立刻重试一次；仍失败就把 `report_status: failed` 与 `report_error: "report-start: …"` 写进 trace，然后继续生成（最终成功时 `apply-report` 会写回 `ok`）。成功写 `ok`（生成期间已有新记录则写 `stale` 并把新增记录数留在 `report_new_records`），失败写 `failed` 与 `report_error`；成功后追加带 `source: background_report` 的 `report` 事件，该事件不把报告自己标回过期。失败重试次数与间隔来自 `trace_offload.maxReportAttempts` / `reportBackoffMs`。强制重跑走本地 `POST /trace-offload/api/report-retry`（JSON `{"sessionId": "<DSH 会话号>"}`，只认当前进程里还有状态的会话）。
9. 只有显式进入诊断的会话才注入外置提示词、才写 trace：用户发 `/diagnose` 或 `/resume-diagnosis`、宿主激活对应技能，或调用 `vllm_kb_*` 检索工具。在同一个仓库里修 issue、改插件，或用 grep/read 碰到 `triage-tree.yaml`、诊断 `SKILL.md` 的会话不算诊断会话；助手自己的推理文本和 `trace_note` 调用本身也不再触发诊断会话判定。
10. 写保护：只作用于已进入诊断/外置 trace 的会话（同一仓库里的普通维护会话不受影响）。诊断会话里主代理不能直接写 `traces/*.yaml`、`traces/*.report.md` 或执行 `trace_*.py`；用结构化文件工具写 `traces/evidence/**` 放行（按解析后的路径判定，`..` 越界、大小写变体与符号链接仍拒），shell 对 `traces/` 的常见写入方式（重定向、tee/touch、PowerShell 写命令、内联 Python 等）仍拒并提示改用文件工具。写保护按路径正则启发式匹配，不拦截所有 shell 写入形式；沉淀状态回写走 `trace_sediment_state` 工具，不再给 shell 里的 `trace_transition.py` 开白名单。

## 测试与验收实验

```bash
python3 -m unittest discover -s dsh-plugins/dsh-sleuth-trace-offload/test -p "test_*.py" -v
SLEUTH_TEST_PYTHON=python3 node dsh-plugins/dsh-sleuth-trace-offload/test/host-smoke.mjs
SLEUTH_TEST_PYTHON=python3 node dsh-plugins/dsh-sleuth-trace-offload/test/acceptance-experiment.mjs
```

`host-smoke.mjs` 覆盖 `trace_note` 校验、收集器缺口与步骤回退、迟到事实不改判断、面板字段保留、证据写入白名单和手工 trace 冲突回退。它还覆盖报告 JSON 校验、copilot 读端投影、带假 DSH 宿主的 `turn/end` 报告成功/失败路径，以及 `report: off` 轻量档不调用报告模型并在面板标出报告模式。`acceptance-experiment.mjs` 是固定样例验收实验：输出场景断言、报告结构检查结果和主代理 note 参数/工具 schema 的字符数，用于比较主代理开销。

## 真实案例回放对照（手工执行）

```bash
REPO_ROOT=$(git rev-parse --show-toplevel)
SLEUTH_TEST_PYTHON=python3 node dsh-plugins/dsh-sleuth-trace-offload/test/real-case-experiment.mjs \
  --trace "$REPO_ROOT/traces/2026-11-19-run3-np-eager.yaml" \
  --report "$REPO_ROOT/traces/2026-11-19-run3-np-eager.report.md" \
  --out "$REPO_ROOT/.local/trace-offload-realcase-run3"
```

脚本读取该案例真实的 DSH 会话日志：默认在 `~/.dsh/sessions/` 下按会话编号查找，也可以用 `--session-log` 指定文件。它把手工 trace 里的主代理判断按原时间戳还原为 `trace_note` 调用。它把真实会话事件和这些判断一起送进收集器/写入器，输出 `comparison.json`、候选 trace、还原出的判断记录和报告提示词快照。报告对比由后台报告模型按 `report-prompt.txt` 写出 `generated-report.json`，再运行 `real-case-report-compare.mjs --out <目录>` 完成。

## 新会话续接旧诊断（resume-diagnosis）

新 DSH 会话开启 `/resume-diagnosis` 时，第一条 `trace_note` 带 `action: "resume"`、`resume_from: "<旧 trace 的 session_id 或文件名>"`、`step: 旧 current_step+1`、`scope: "full"`。写入器按 `resume_from` 找到旧 trace，保留顶层 `session_id` / `harness_session` / `created_at` 和原有事件，追加新会话的事件与 `resume` 事件（事件的 `harness_session` 是当前会话）；旧报告文件在同一文件上修订。`offload_session_seq` / `offload_substantive_seq` 用续接后的累计序号，报告依据序号也按累计值比较，避免新会话序号从 1 开始把旧报告误判为最新。

旧的手工 trace 也可以作为续接目标：保留旧事件并补上插件来源标记。只有普通的新诊断命中已有手工 trace（没有 `resume_from`）时，才继续报 `E_MANUAL_TRACE` 冲突。
