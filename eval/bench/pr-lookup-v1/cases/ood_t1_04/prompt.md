# [Bug]: A2机器上使用部署Qwen3.6-35B-A3B，开启--VLLM_ASCEND_ENABLE_FLASHCOMM1配置后启动失败

### Your current environment

机器：A2
镜像：quay.io/ascend/vllm-ascend:v0.18.0rc1


### 🐛 Describe the bug

模型服务启动配置：
```sh
export VLLM_USE_V1=1
export TASK_QUEUE_ENABLE=1
export HCCL_OP_EXPANSION_MODE="AIV"
export HCCL_BUFFSIZE=1024
export OMP_NUM_THREADS=1
export PYTORCH_NPU_ALLOC_CONF=expandable_segments:True

export VLLM_ASCEND_ENABLE_FUSED_MC2=1
export VLLM_ASCEND_ENABLE_FLASHCOMM1=1
export VLLM_ASCEND_BALANCE_SCHEDULING=1

export ASCEND_RT_VISIBLE_DEVICES=4,5,6,7
python -m vllm.entrypoints.openai.api_server \
  --model=/mnt/public/models/huggface_models/Qwen/Qwen3.6-35B-A3B \
  --served-model-name qwen36_35B \
  --trust-remote-code \
  --no-enable-prefix-caching \
  --tensor-parallel-size 4 \
  --gpu-memory-utilization 0.9 \
  --max-num-batched-tokens 8192 \
  --max-num-seqs 128 \
  --async-scheduling \
  --allowed-local-media-path / \
  --enable-expert-parallel \
  --mm-processor-cache-gb 0 \
  --additional-config '{"enable_cpu_binding":true, "multistream_overlap_shared_expert": true}' \
  --compilation-config '{"cudagraph_mode": "FULL_DECODE_ONLY"}' \
  **--speculative-config '{"method":"qwen3_next_mtp","num_speculative_tokens":3}' \**
  --port 7000 > op.log 2>&1 &
```
同样的容器镜像和启动命令A3上可以正常启动，A2上模型服务启动失败，报错如下，
```
(Worker_TP0_EP0 pid=25808)   warnings.warn(
(Worker_TP0_EP0 pid=25808) INFO 04-22 04:49:03 [backends.py:387] Compiling a graph for compile range (1, 8192) takes 32.81 s
(Worker_TP0_EP0 pid=25808) INFO 04-22 04:49:08 [monitor.py:48] torch.compile and initial profiling/warmup run together took 50.84 s in total
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932] WorkerProc hit an exception.
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932] Traceback (most recent call last):
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/v1/executor/multiproc_executor.py", line 927, in worker_busy_loop
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     output = func(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]              ^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/utils/_contextlib.py", line 120, in decorate_context
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return func(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/worker/worker.py", line 343, in determine_available_memory
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     self.model_runner.profile_run()
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/worker/model_runner_v1.py", line 2550, in profile_run
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     super().profile_run()
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/v1/worker/gpu_model_runner.py", line 5516, in profile_run
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     hidden_states, last_hidden_states = self._dummy_run(
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                                         ^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/utils/_contextlib.py", line 120, in decorate_context
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return func(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/worker/model_runner_v1.py", line 2502, in _dummy_run
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     self.drafter.dummy_run(
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/utils/_contextlib.py", line 120, in decorate_context
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return func(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/spec_decode/eagle_proposer.py", line 447, in dummy_run
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     self._runnable(
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/spec_decode/eagle_proposer.py", line 744, in _run_merged_draft
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     ret_hidden_states = self.model(**model_kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                         ^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/compilation/decorators.py", line 439, in __call__
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return self.forward(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/model_executor/models/qwen3_5_mtp.py", line 412, in forward
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     hidden_states = self.model(
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                     ^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/compilation/decorators.py", line 439, in __call__
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return self.forward(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/model_executor/models/qwen3_5_mtp.py", line 136, in forward
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     hidden_states, residual = self.layers[current_step_idx](
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/nn/modules/module.py", line 1775, in _wrapped_call_impl
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return self._call_impl(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/nn/modules/module.py", line 1786, in _call_impl
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return forward_call(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/patch/worker/patch_qwen3_5.py", line 431, in forward
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     hidden_states = self.mlp(hidden_states)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                     ^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/nn/modules/module.py", line 1775, in _wrapped_call_impl
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return self._call_impl(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/nn/modules/module.py", line 1786, in _call_impl
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return forward_call(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/model_executor/models/qwen3_next.py", line 358, in forward
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     final_hidden_states = final_hidden_states[0] + final_hidden_states[1]
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                           ~~~~~~~~~~~~~~~~~~~~~~~^~~~~~~~~~~~~~~~~~~~~~~~
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932] RuntimeError: The size of tensor a (2048) must match the size of tensor b (8192) at non-singleton dimension 0
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932] Traceback (most recent call last):
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/v1/executor/multiproc_executor.py", line 927, in worker_busy_loop
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     output = func(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]              ^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/utils/_contextlib.py", line 120, in decorate_context
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return func(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/worker/worker.py", line 343, in determine_available_memory
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     self.model_runner.profile_run()
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/worker/model_runner_v1.py", line 2550, in profile_run
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     super().profile_run()
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/v1/worker/gpu_model_runner.py", line 5516, in profile_run
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     hidden_states, last_hidden_states = self._dummy_run(
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                                         ^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/utils/_contextlib.py", line 120, in decorate_context
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return func(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/worker/model_runner_v1.py", line 2502, in _dummy_run
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     self.drafter.dummy_run(
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/utils/_contextlib.py", line 120, in decorate_context
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return func(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/spec_decode/eagle_proposer.py", line 447, in dummy_run
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     self._runnable(
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/spec_decode/eagle_proposer.py", line 744, in _run_merged_draft
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     ret_hidden_states = self.model(**model_kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                         ^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/compilation/decorators.py", line 439, in __call__
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return self.forward(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/model_executor/models/qwen3_5_mtp.py", line 412, in forward
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     hidden_states = self.model(
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                     ^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/compilation/decorators.py", line 439, in __call__
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return self.forward(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/model_executor/models/qwen3_5_mtp.py", line 136, in forward
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     hidden_states, residual = self.layers[current_step_idx](
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/nn/modules/module.py", line 1775, in _wrapped_call_impl
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return self._call_impl(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/nn/modules/module.py", line 1786, in _call_impl
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return forward_call(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/patch/worker/patch_qwen3_5.py", line 431, in forward
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     hidden_states = self.mlp(hidden_states)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                     ^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/nn/modules/module.py", line 1775, in _wrapped_call_impl
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return self._call_impl(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/nn/modules/module.py", line 1786, in _call_impl
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return forward_call(*args, **kwargs)
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/model_executor/models/qwen3_next.py", line 358, in forward
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     final_hidden_states = final_hidden_states[0] + final_hidden_states[1]
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                           ~~~~~~~~~~~~~~~~~~~~~~~^~~~~~~~~~~~~~~~~~~~~~~~
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932] RuntimeError: The size of tensor a (2048) must match the size of tensor b (8192) at non-singleton dimension 0
(Worker_TP2_EP2 pid=25810) ERROR 04-22 04:49:08 [multiproc_executor.py:932]
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932] WorkerProc hit an exception.
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932] Traceback (most recent call last):
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/v1/executor/multiproc_executor.py", line 927, in worker_busy_loop
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     output = func(*args, **kwargs)
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]              ^^^^^^^^^^^^^^^^^^^^^
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/utils/_contextlib.py", line 120, in decorate_context
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return func(*args, **kwargs)
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/worker/worker.py", line 343, in determine_available_memory
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     self.model_runner.profile_run()
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/worker/model_runner_v1.py", line 2550, in profile_run
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     super().profile_run()
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/v1/worker/gpu_model_runner.py", line 5516, in profile_run
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     hidden_states, last_hidden_states = self._dummy_run(
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                                         ^^^^^^^^^^^^^^^^
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/utils/_contextlib.py", line 120, in decorate_context
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return func(*args, **kwargs)
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/worker/model_runner_v1.py", line 2502, in _dummy_run
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     self.drafter.dummy_run(
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/utils/_contextlib.py", line 120, in decorate_context
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return func(*args, **kwargs)
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/spec_decode/eagle_proposer.py", line 447, in dummy_run
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     self._runnable(
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/spec_decode/eagle_proposer.py", line 744, in _run_merged_draft
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     ret_hidden_states = self.model(**model_kwargs)
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                         ^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/compilation/decorators.py", line 439, in __call__
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return self.forward(*args, **kwargs)
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/model_executor/models/qwen3_5_mtp.py", line 412, in forward
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     hidden_states = self.model(
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                     ^^^^^^^^^^^
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/compilation/decorators.py", line 439, in __call__
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return self.forward(*args, **kwargs)
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/model_executor/models/qwen3_5_mtp.py", line 136, in forward
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     hidden_states, residual = self.layers[current_step_idx](
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                               ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/nn/modules/module.py", line 1775, in _wrapped_call_impl
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return self._call_impl(*args, **kwargs)
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/nn/modules/module.py", line 1786, in _call_impl
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return forward_call(*args, **kwargs)
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm-ascend/vllm_ascend/patch/worker/patch_qwen3_5.py", line 431, in forward
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     hidden_states = self.mlp(hidden_states)
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                     ^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/nn/modules/module.py", line 1775, in _wrapped_call_impl
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return self._call_impl(*args, **kwargs)
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/nn/modules/module.py", line 1786, in _call_impl
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     return forward_call(*args, **kwargs)
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]            ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]   File "/vllm-workspace/vllm/vllm/model_executor/models/qwen3_next.py", line 358, in forward
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]     final_hidden_states = final_hidden_states[0] + final_hidden_states[1]
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932]                           ~~~~~~~~~~~~~~~~~~~~~~~^~~~~~~~~~~~~~~~~~~~~~~~
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932] RuntimeError: The size of tensor a (2048) must match the size of tensor b (8192) at non-singleton dimension 0
(Worker_TP3_EP3 pid=25811) ERROR 04-22 04:49:08 [multiproc_executor.py:932] Traceback (most recent call last):

```
去掉--speculative-config '{"method":"qwen3_next_mtp","num_speculative_tokens":3}'配置后，启动成功，麻烦答复下A2上该问题怎样处理？

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-04-22T09:21:41Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.18.0rc1`
- **目标**：
  1. 判断该故障在截至 `2026-04-22T09:21:41Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。
