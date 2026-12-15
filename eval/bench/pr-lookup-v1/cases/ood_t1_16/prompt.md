# [Bug]: Qwen2.5-vl-7B encountered an error when using Eagle3 features.

### Your current environment

Qwen2.5-vl-7B encountered an error when using Eagle3 features. The command to initiate vllm-ascend server is as follows:

```text
vllm serve /data1/Qwen2.5-VL-7B-Instruct \
        --trust-remote-code \
        --port 8114 \
        --compilation-config '{"cudagraph_mode": "FULL"}' \
        --gpu-memory-utilization 0.8 \
        --max-model-len 16384 \
        --max-num-batched-tokens 16384 \
        --served-model-name "qwen" \
        --async-scheduling \
        --block-size 128 \
        --enable-prefix-caching \
        --mm-encoder-tp-mode 'data' \
        --profiler-config '{"profiler": "torch", "torch_profiler_dir": "./vllm_profile_qwen2.5", "torch_profiler_with_stack": false}' \
        --speculative_config '{"method":"eagle3","model":"/data1/qwen2.5-vl-7b-eagle3","draft_tensor_parallel_size":1,"num_speculative_tokens":2}' \
        --additional-config='{
                "ascend_scheduler_config": {
                        "chunked_prefill_enabled": true
                }
        }'
```


### 🐛 Describe the bug

The error log as follows:

(EngineCore_DP0 pid=7320)   warnings.warn(
(EngineCore_DP0 pid=7320) INFO 03-19 13:48:54 [backends.py:319] Compiling a graph for compile range (1, 16384) takes 1.07 s
(EngineCore_DP0 pid=7320) INFO 03-19 13:48:54 [monitor.py:34] torch.compile takes 21.11 s in total
(EngineCore_DP0 pid=7320) INFO 03-19 13:48:56 [worker.py:359] Available KV cache memory: 27.86 GiB
(EngineCore_DP0 pid=7320) INFO 03-19 13:48:56 [kv_cache_utils.py:1307] GPU KV cache size: 503,680 tokens
(EngineCore_DP0 pid=7320) INFO 03-19 13:48:56 [kv_cache_utils.py:1312] Maximum concurrency for 16,384 tokens per request: 30.74x
Capturing CUDA graphs (mixed prefill-decode, FULL):   0%|                                                                                                       | 0/51 [00:00<?, ?it/s]
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946] EngineCore failed to start.
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946] Traceback (most recent call last):
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]   File "/vllm-workspace/vllm-ascend/vllm_ascend/worker/model_runner_v1.py", line 2986, in _torch_cuda_wrapper
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]     yield
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]   File "/vllm-workspace/vllm-ascend/vllm_ascend/worker/model_runner_v1.py", line 2928, in capture_model
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]     GPUModelRunner.capture_model(self)
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]   File "/vllm-workspace/vllm/vllm/v1/worker/gpu_model_runner.py", line 5028, in capture_model
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]     self._capture_cudagraphs(
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]   File "/vllm-workspace/vllm/vllm/v1/worker/gpu_model_runner.py", line 5128, in _capture_cudagraphs
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]     dummy_run(
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/utils/_contextlib.py", line 120, in decorate_context
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]     return func(*args, **kwargs)
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]            ^^^^^^^^^^^^^^^^^^^^^
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]   File "/vllm-workspace/vllm-ascend/vllm_ascend/worker/model_runner_v1.py", line 2277, in _dummy_run
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]     self.drafter.dummy_run(
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/utils/_contextlib.py", line 120, in decorate_context
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]     return func(*args, **kwargs)
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]            ^^^^^^^^^^^^^^^^^^^^^
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]   File "/vllm-workspace/vllm-ascend/vllm_ascend/spec_decode/eagle_proposer.py", line 306, in dummy_run
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]     self.query_start_loc.cpu[: num_reqs + 1] = torch.tensor(
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946]     ~~~~~~~~~~~~~~~~~~~~~~~~^^^^^^^^^^^^^^^^
(EngineCore_DP0 pid=7320) ERROR 03-19 13:48:57 [core.py:946] RuntimeError: The expanded size of the tensor (257) must match the existing size (258) at non-singleton dimension 0.  Target sizes: [257].  Tensor sizes: [258]

PS: the eagle3 model is coming from https://huggingface.co/Rayzl/qwen2.5-vl-7b-eagle3-sgl

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-03-20T02:51:18Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.16.0rc1`
- **目标**：
  1. 判断该故障在截至 `2026-03-20T02:51:18Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。
