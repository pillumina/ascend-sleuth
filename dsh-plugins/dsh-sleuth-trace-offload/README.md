# dsh-sleuth-trace-offload

DeepSeek Harness（DSH）Desktop 插件：主代理专注定位并跳过耗费上下文的 `traces/` 写入流程，后台通过直连 `ctx.llm.stream()` 维护每会话独立的多轮补丁跟踪器，仅产出结构化 JSON 补丁，由宿主通过 Python helper 调用仓库脚本确定性落盘。

## 模块边界

| 模块 | 职责 | 上游变动时的修改范围 |
|---|---|---|
| `lib/dsh-adapter.js` | DSH 宿主适配层：Cordis 事件与服务注入、`ctx.llm.stream()` 直连调用、`startActivation`/`start` one-shot 降级、宿主杂项与结算通知过滤 | DSH 改变事件结构、LLM 流式接口或子代理 API 时只改此文件 |
| `lib/sleuth-contract.js` | ascend-sleuth 读侧与主代理侧契约：仓根探测、主代理旁路指令（含 `<!-- step:N -->` 标记）、`KNOWN_ACTIONS`、诊断信号判定 | sleuth 调整诊断入口或只读约束时只改此文件 |
| `lib/sleuth-writer.js` + `py/trace_offload_apply.py` | ascend-sleuth 写侧契约：防编造铁律与三段时间线内层 schema、KB 路径硬拦截、精简续投提示、`evidence_files` 展开、`trace_begin.py --no-sync`、`trace[]` 追加与 `external_evidence` 填充 | sleuth 调整 trace YAML 字段、`--field content` 或状态转移入口时只改这两处 |
| `lib/core.js` | 状态与分段引擎：配置与断点原子读写、`<!-- step:N -->` 单调解析、`clampPatchEventSteps`、纯噪声批判定、按字节切批、按 `ts` 对齐 | 与宿主和业务协议解耦 |
| `lib/index.js` + `client.js` | 调度编排与设置页：单仓串行锁、每会话内存多轮 `messages[]` 跟踪器与 one-shot 降级、同上下文修复轮、超时熔断、`/trace-offload/api/*` | 编排逻辑与面板展示层 |

## 运行机制

1. **直连 `ctx.llm.stream()` 内存多轮跟踪器 + one-shot 降级**：每个诊断会话在内存维护独立 `messages[]`（达到 26 条消息或 120000 字符自动按当前 `digest` 滚动重建）。完全不调 `subagents.prompt`，彻底避免子代理完成通知反灌主会话引起自持循环；当 `ctx.llm` 或模型路由不可用、或流式调用失败时，自动降级为 `startActivation({ delivery: 'caller' })` one-shot 子代理。
2. **防编造铁律与 KB 路径硬拦截**：`TRACE_PATCH_PERSONA` 明确禁止把主代理检索到的 `knowledge/` case、`references/` 词条或异地 `field_test` 改写成 `incident_env`/`incident_timeline`/`failure_process` 现场事实；`validatePatchShape` 硬拦截指向 `knowledge/` 或 `references/` 的现场证据引用。
3. **代码级 `step` 单调钳制与 `<!-- step:N -->`**：主代理每轮末尾附隐藏标记 `<!-- step:N -->`；送入 helper 前由 `clampPatchEventSteps` 做确定性单调钳制（受标记步号或未收尾上限 `5` 约束），杜绝虚高到步骤 `6`。
4. **纯噪声批静默跳过**：除 `turn/start`/`turn/end` 外无实质事件的切片不唤醒 LLM，直接推进 `lastSyncedSeq`。
5. **按字节切批、按 `ts` 对齐与 Python 依赖**：受 `maxEventsPerBatch`（默认 `80`）与 `maxBatchBytes`（默认 `24000`）双上限切批；按 `digest.maxTs` 对齐断点；helper 固定传入 `--no-sync` 并自动填充 `external_evidence`。

## 已知边界

1. **主代理在诊断收尾触发知识库沉淀**：插件注入的旁路文本仅作建议性提示，不拦截主代理工具调用；因 `skills/diagnose/references/steps/6-deliver.md` 允许在收尾阶段顺带沉淀，业务场景下主代理收到已解决回报后仍可能按仓库规范建 worktree 提交 case 更新。插件刻意不改动上游 skill 正文也不增加写拦截，以保持业务场景可用；如需强隔离须由 DSH 侧 pre-tool 机制或独立沉淀流程提供。
2. **虚拟 `sessionId` 多轮回放限制**：部分 DSH 版本对直连 `ctx.llm.stream()` 使用虚拟 `sessionId` 的多轮续聊会报 `Cannot read properties of undefined (reading 'replayState')`，插件遇到一次后会自动记入 `singleTurnTargets` 并切换为单轮直连（仍复用 `TRACE_PATCH_PERSONA` 系统前缀缓存）。

## 后续可替换点

- 当前由插件内 `py/trace_offload_apply.py` 持有 `.transition-write` 锁并向 `trace[]` 块追加事件；若 ascend-sleuth 后续提供官方的 `trace[]` 事件追加写入口，只需替换 `py/trace_offload_apply.py` 内的对应分支，补丁协议与调度层保持不变。

## 测试

```powershell
# Python helper 单元测试（需含 PyYAML 的 Python）
python -m unittest discover -s dsh-plugins/dsh-sleuth-trace-offload/test -p "test_*.py" -v

# 宿主冒烟、契约一致性与集成测试（设 SLEUTH_TEST_PYTHON 后执行真实 helper 集成用例）
$env:SLEUTH_TEST_PYTHON = "<path-to-python-with-pyyaml>"
node dsh-plugins/dsh-sleuth-trace-offload/test/host-smoke.mjs
```
