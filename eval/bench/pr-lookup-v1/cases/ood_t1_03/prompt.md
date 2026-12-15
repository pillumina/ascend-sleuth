# [Bug]: A2双机 0.17.0rc1 qwen3.5 配置专家并行后在拉起服务时抛出异常退出

### Your current environment

镜像：vllm-ascend:0.17.0rc1
模型：Qwen3.5-397B-A17B-w8a8

### 🐛 Describe the bug

A2双机，十六卡混部。使用vllm-ascend 0.17.0rc1拉起Qwen3.5-397B-A17B-w8a8服务，如果开启专家并行--enable-expert-parallel，会在拉起服务时报错退出。报错信息如下，

```bash
(EngineCore_DP0 pid=8980) INFO 03-25 01:51:58 [shm_broadcast.py:548] No available shared memory broadcast block found in 60 seconds. This typically happens when some processes are hanging or doing some time-consuming work (e.g. compilation, weight/kv cache quantization).
(Worker pid=9042) (Worker_DP0_TP0_EP0 pid=9042) INFO 03-25 01:52:18 [backends.py:366] Compiling a graph for compile range (1, 4096) takes 56.31 s
(Worker pid=9042) (Worker_DP0_TP0_EP0 pid=9042) INFO 03-25 01:52:18 [monitor.py:35] torch.compile takes 79.22 s in total
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880] WorkerProc hit an exception.
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880] Traceback (most recent call last):
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]   File "/vllm-workspace/vllm/vllm/v1/executor/multiproc_executor.py", line 875, in worker_busy_loop
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]     output = func(*args, **kwargs)
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]              ^^^^^^^^^^^^^^^^^^^^^
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/utils/_contextlib.py", line 120, in decorate_context
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]     return func(*args, **kwargs)
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]            ^^^^^^^^^^^^^^^^^^^^^
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]   File "/vllm-workspace/vllm-ascend/vllm_ascend/worker/worker.py", line 343, in determine_available_memory
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]     self.model_runner.profile_run()
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]   File "/vllm-workspace/vllm-ascend/vllm_ascend/worker/model_runner_v1.py", line 2503, in profile_run
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]     self._dummy_run(mc2_tokens_capacity, with_prefill=True, is_profile=True)
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/utils/_contextlib.py", line 120, in decorate_context
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]     return func(*args, **kwargs)
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]            ^^^^^^^^^^^^^^^^^^^^^
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]   File "/vllm-workspace/vllm-ascend/vllm_ascend/worker/model_runner_v1.py", line 2451, in _dummy_run
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]     outputs = self._model_forward(

...

(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/_ops.py", line 841, in __call__
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]     return self._op(*args, **kwargs)
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]            ^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]   File "/vllm-workspace/vllm/vllm/model_executor/layers/fused_moe/runner/default_moe_runner.py", line 108, in _moe_forward_shared
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]     return layer.runner.forward_impl(
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]            ^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]   File "/vllm-workspace/vllm-ascend/vllm_ascend/ops/fused_moe/fused_moe.py", line 230, in forward_impl
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]     result = layer.forward_impl(hidden_states, router_logits)
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]              ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]   File "/vllm-workspace/vllm-ascend/vllm_ascend/ops/fused_moe/fused_moe.py", line 677, in forward_impl
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]     fused_moe_results = AscendFusedMoE.forward_impl(
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]                         ^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]   File "/vllm-workspace/vllm-ascend/vllm_ascend/ops/fused_moe/fused_moe.py", line 459, in forward_impl
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]     fused_experts_results: FusedExpertsResult = self.quant_method.apply(
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]                                                 ^^^^^^^^^^^^^^^^^^^^^^^^
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]   File "/vllm-workspace/vllm-ascend/vllm_ascend/quantization/method_adapters.py", line 260, in apply
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]     return self.quant_method.apply(
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]            ^^^^^^^^^^^^^^^^^^^^^^^^
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]   File "/vllm-workspace/vllm-ascend/vllm_ascend/quantization/methods/w8a8_dynamic.py", line 251, in apply
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]     final_hidden_states = moe_comm_method.fused_experts(
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]                           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]   File "/vllm-workspace/vllm-ascend/vllm_ascend/ops/fused_moe/moe_comm_method.py", line 172, in fused_experts
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]     dispatch_results = self.token_dispatcher.token_dispatch(**dispatch_kwargs)
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]                        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]   File "/vllm-workspace/vllm-ascend/vllm_ascend/ops/fused_moe/token_dispatcher.py", line 215, in token_dispatch
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]     torch_npu.npu_moe_distribute_dispatch_v2(**kwargs_mc2)
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]   File "/usr/local/python3.11.14/lib/python3.11/site-packages/torch/_ops.py", line 1255, in __call__
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]     return self._op(*args, **kwargs)
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]            ^^^^^^^^^^^^^^^^^^^^^^^^^
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880] RuntimeError: npu_moe_distribute_dispatch_v2:build/CMakeFiles/torch_npu.dir/compiler_depend.ts:162 NPU function error: call aclnnMoeDistributeDispatchV4 failed, error code is 561002
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880] [ERROR] 2026-03-25-01:52:21 (PID:9411, Device:6, RankID:-1) ERR00100 PTA call acl api failed.
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880] E29999: Inner Error!
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880] E29999[PID: 9411] 2026-03-25-01:50:48.960.720 (E29999):  [InitOpInfoLib][InitOpKernel] Inconsistent format size [1] and data type size [2]![FUNC:InitUnknownFormatAndDtype][FILE:op_kernel_info_constructor.cc][LINE:959]
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]         TraceBack (most recent call last):
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]        [InitOpInfoLib][InitOpKernel] Node[TransposeKvCacheByBlock]: failed to initialize unknown shape dtype and format. The input or output is input2.blockIDs.[FUNC:InitFormatAndDtypeForSingleInputAndOutput][FILE:op_kernel_info_constructor.cc][LINE:555]
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]        [InitOpInfoLib][InitOpKernel] Initialization of Op TransposeKvCacheByBlock with input_desc_info input2 failed.[FUNC:ParseInputAndOutputFromOpContent][FILE:op_kernel_info_constructor.cc][LINE:485]
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]        [InitOpInfoLib][InitOpKernel] Failed to initialize inputs and outputs for Op TransposeKvCacheByBlock.[FUNC:InitializeOpKernelInfo][FILE:op_kernel_info_constructor.cc][LINE:225]
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]        [GraphOpt][Init][ConstructOpKernelInfo] OpKernelInfo TransposeKvCacheByBlock initialization failed.[FUNC:ConstructOpKernelInfo][FILE:sub_op_info_store.cc][LINE:199]
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]        moeExpertNum is 32, in case of unlayered, it must no more than 24.[FUNC:MoeDistributeDispatchA2CheckAttrAndSetTiling][FILE:moe_distribute_dispatch_v2_tiling.cpp][LINE:1152]
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]        op[MoeDistributeDispatchV2], MoeDistributeDispatchA2 CheckAttrAndSetTiling Failed[FUNC:MoeDistributeDispatchA2TilingFuncImpl][FILE:moe_distribute_dispatch_v2_tiling.cpp][LINE:1413]
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]        MoeDistributeDispatchV2 do tiling failed, ret is -1.
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]        Check NnopbaseExecutorDoTiling(executor) failed
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]        Check NnopbaseExecutorTilingAndUpdateBinInfo(executor) failed
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]        Check NnopbaseExecutorMatchCache(executor) failed
(Worker pid=9411) (Worker_DP0_TP6_EP6 pid=9411) ERROR 03-25 01:52:21 [multiproc_executor.py:880]        Check NnopbaseRunForWorkspace(*executor, workspaceSize) failed
```

关闭--enable-expert-parallel后能够正常拉起服务。

目前有多处出现该问题，且发生此异常时使用的并行参数均为DP2TP8。一个复现参考的启动命令如下，

```bash
nic_name="xxx"  
local_ip="xx.xx.xx.xx"  
  
# node0_ip 的值必须与节点0（主节点）中设置的 local_ip 一致  
node0_ip="xx.xx.xx.xx"  
  
export HCCL_IF_IP=$local_ip  
export GLOO_SOCKET_IFNAME=$nic_name  
export TP_SOCKET_IFNAME=$nic_name  
export HCCL_SOCKET_IFNAME=$nic_name  
export OMP_PROC_BIND=false  
export OMP_NUM_THREADS=10  
export HCCL_BUFFSIZE=200  
export ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7  
export VLLM_USE_V1=1  
export TASK_QUEUE_ENABLE=1  
export PYTORCH_NPU_ALLOC_CONF="expandable_segments:True"  
export HCCL_OP_EXPANSION_MODE="AIV"  
export LD_PRELOAD=/usr/lib/aarch64-linux-gnu/libjemalloc.so.2:$LD_PRELOAD  
  
vllm serve /Qwen3.5-397B-A17B-w8a8/ \  
--served-model-name "qwen3.5" \  
--host 0.0.0.0 \  
--port 8010 \  
--tensor-parallel-size 8 \  
--data-parallel-size 2 \  
--data-parallel-size-local 1 \  
--data-parallel-start-rank 0 \  
--data-parallel-address $node0_ip \  
--data-parallel-rpc-port 51000 \  
--max-num-seqs 128 \  
--max-model-len 32768 \  
--max-num-batched-tokens 4096 \  
--gpu-memory-utilization 0.95 \  
--enable-chunked-prefill \  
--enable-expert-parallel \  
--enable-prefix-caching \  
--async-scheduling \  
--trust-remote-code \  
--compilation-config '{"cudagraph_capture_sizes":[1,4,8,12,16,20,24,28,32,36,40,48,56,64,80,96,128,192,256], "cudagraph_mode": "FULL_DECODE_ONLY"}' \  
--mm_processor_cache_type="shm" \  
--quantization ascend \  
--allowed-local-media-path / \  
--additional-config '{"enable_cpu_binding":true, "multistream_overlap_shared_expert":true}'
```

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-03-25T08:46:42Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.17.0rc1`
- **目标**：
  1. 判断该故障在截至 `2026-03-25T08:46:42Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。
