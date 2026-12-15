# [Bug]: Host memory keeps increasing during long-running decode with dynamic AICPU task inputs

### Your current environment

### Environment

- vLLM-Ascend: 0.25
- CANN: 9.0.1
- Workload: Long-running DeepSeek-V4 decode stress test
- Scenario: Dynamic input shapes/attributes/argument combinations triggering AICPU operators

### 🐛 Describe the bug

### Problem description

During long-running decode or stress testing, the host memory usage of the vLLM worker/daemon process keeps increasing and may eventually cause host OOM.

The issue is more likely to occur when the workload continuously generates new AICPU task combinations through changing input shapes, attributes, or arguments.

Observed behavior:

- Host RSS increases continuously with the runtime and number of requests.
- Host memory does not return to its previous level after the related requests complete.
- NPU device-side memory remains relatively stable.
- The issue becomes more obvious during long-duration or high-concurrency stress tests.
- Backend metadata/cache objects may continue increasing until the process is affected by host memory pressure.

### Expected behavior

AICPU tasks should be reused when the cache key matches. When the number of dynamic task combinations exceeds the cache capacity, newly created tasks should follow a temporary or one-shot execution path and release their associated resources after execution.

Host memory should remain bounded instead of increasing continuously with the number of dynamic AICPU task combinations.

### Suspected cause

The issue appears to be related to AICPU task cache overflow handling and the lifecycle management of temporary tasks or their parameter contexts.

When the workload generates a large number of unique task combinations, some tasks enter the temporary execution path. In the affected version, the temporary task or parameter context may not be released correctly, causing host-side memory growth.

### Reproduction conditions

1. Start a long-running decode workload.
2. Continuously vary the input shape, attributes, or arguments to generate different AICPU task combinations.
3. Monitor the worker process RSS/PSS and NPU device memory over time.
4. Compare the memory trend with a workload that repeatedly uses the same input shape and attributes.

The issue is easier to reproduce by lowering the AICPU task cache limit in a test environment:

```bash
export ACLNN_CACHE_LIMIT=8

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-10-20T09:00:48Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.25.1rc1`
- **目标**：
  1. 判断该故障在截至 `2026-10-20T09:00:48Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。
