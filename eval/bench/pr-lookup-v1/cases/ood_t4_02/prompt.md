# [Bug]: Graph capture fails with "capture model contains a stream that was not joined to the original stream" on newer torch_npu

### Problem

With newer `torch_npu`/torchair versions, the following test may fail during NPU graph capture:

```bash
pytest -sv tests/e2e/pull_request/two_card/test_flashcomm_distributed.py::test_qwen3_dense_fc1_tp2
```

The original error is:

```text
(Worker_TP1 pid=29932) ERROR 08-07 16:23:01 [multiproc_executor.py:1018] RuntimeError: NPUModelRunner init failed, error is NPUModelRunner failed, error is capture_end:../torch_npu/csrc/core/npu/NPUGraph.cpp:240 NPU function error: c10_npu::acl::AclmdlRICaptureEnd(capture_stream_, &model_ri), error code is 107025
(Worker_TP1 pid=29932) ERROR 08-07 16:23:01 [multiproc_executor.py:1018] [ERROR] 2026-08-07-16:23:00 (PID:29932, Device:1, RankID:-1) ERR00100 PTA call acl api failed.
(Worker_TP1 pid=29932) ERROR 08-07 16:23:01 [multiproc_executor.py:1018] EE9999: Inner Error!
(Worker_TP1 pid=29932) ERROR 08-07 16:23:01 [multiproc_executor.py:1018] EE9999[PID: 29932] 2026-08-07-16:23:00.333.923 (EE9999): rtStreamEndCapture execution failed, reason=capture model contains a stream that was not joined to the original stream[FUNC:FuncErrorReason][FILE:error_message_manage.cc][LINE:65]
```

The issue appeared after [torchair PR 2781](https://gitcode.com/Ascend/torchair/pull/2781/diffs), which added capture-stream core control, pre-created capture streams, and assigned one capture stream per graph. This makes collisions between capture streams and communication streams more likely. PIECEWISE mode creates more graphs, further increasing the probability of triggering the stream-not-joined error.

A complete fix requires HCCL/RTS to correctly handle cases where a communication stream is also used as the capture stream.

### Why the vLLM Ascend mitigation did not take effect

As a mitigation, vLLM Ascend disables `npugraph_ex` when `cudagraph_mode` contains PIECEWISE. However, `NPUPlatform.check_and_update_config()` only modified the process-local `AscendConfig`, while the previous value had already been copied into `vllm_config.additional_config`.

Spawned EngineCore/worker processes reconstructed `AscendConfig` from the stale `additional_config`, causing `enable_npugraph_ex` to become `True` again.

The single-card reproduction reported in [issue #13776](https://github.com/vllm-project/vllm-ascend/issues/13776) is consistent with this behavior. `tensor_parallel_size=1` uses `UniProcExecutor`, but `vllm serve` still runs the API server and EngineCore in separate processes.

### Current status

We are fixing the vLLM Ascend configuration propagation so that disabling `npugraph_ex` updates both the current `AscendConfig` and the configuration used by spawned EngineCore/worker processes. This ensures that PIECEWISE and FULL_AND_PIECEWISE modes consistently avoid the affected `npugraph_ex` path while the underlying HCCL/RTS stream-capture issue is being resolved.

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-08-07T09:16:35Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.23.0`
- **目标**：
  1. 判断该故障在截至 `2026-08-07T09:16:35Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。
