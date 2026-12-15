# [Bug]: 310P + W8A8S + FULL_DECODE_ONLY graph mode: QuantBatchMatmulV3 expects ND format but receives FRACTAL_NZ at runtime

### Your current environment

<details>
<summary>The output of `python collect_env.py`</summary>

```text
PyTorch version: 2.9.0+cpu
Is debug build: False

OS: Ubuntu 20.04.6 LTS (aarch64)
GCC version: (GCC) 15.1.0
Clang version: 18.1.8 (https://gh-proxy.com/https://github.com/root-project/llvm-project.git 156e947058a46ecc1785f98aa9abb8cbfaa45aa7)
CMake version: version 4.3.2
Libc version: glibc-2.31

Python version: 3.10.20 (main, Mar 11 2026, 17:41:27) [GCC 14.3.0] (64-bit runtime)
Python platform: Linux-5.4.0-125-generic-aarch64-with-glibc2.31

CPU:
Architecture:                    aarch64
CPU op-mode(s):                  64-bit
Byte Order:                      Little Endian
CPU(s):                          64
On-line CPU(s) list:             0-63
Thread(s) per core:              1
Core(s) per socket:              32
Socket(s):                       2
NUMA node(s):                    2
Vendor ID:                       0x48
Model:                           0
Stepping:                        0x1
CPU max MHz:                     2600.0000
CPU min MHz:                     200.0000
BogoMIPS:                        200.00
L1d cache:                       4 MiB
L1i cache:                       4 MiB
L2 cache:                        32 MiB
L3 cache:                        64 MiB
NUMA node0 CPU(s):               0-31
NUMA node1 CPU(s):               32-63
Vulnerability Itlb multihit:     Not affected
Vulnerability L1tf:              Not affected
Vulnerability Mds:               Not affected
Vulnerability Meltdown:          Not affected
Vulnerability Mmio stale data:   Not affected
Vulnerability Spec store bypass: Not affected
Vulnerability Spectre v1:        Mitigation; __user pointer sanitization
Vulnerability Spectre v2:        Not affected
Vulnerability Srbds:             Not affected
Vulnerability Tsx async abort:   Not affected
Flags:                           fp asimd evtstrm aes pmull sha1 sha2 crc32 atomics fphp asimdhp cpuid asimdrdm jscvt fcma dcpop asimddp asimdfhm

Versions of relevant libraries:
[pip3] numpy==1.26.4
[pip3] pyzmq==27.1.0
[pip3] torch==2.9.0
[pip3] torch_npu==2.9.0
[pip3] torchaudio==2.9.0
[pip3] torchvision==0.24.0
[pip3] transformers==5.5.3
[pip3] triton-ascend==3.2.0
[conda] numpy                     1.26.4                   pypi_0    pypi
[conda] pyzmq                     27.1.0                   pypi_0    pypi
[conda] torch                     2.9.0                    pypi_0    pypi
[conda] torch-npu                 2.9.0                    pypi_0    pypi
[conda] torchaudio                2.9.0                    pypi_0    pypi
[conda] torchvision               0.24.0                   pypi_0    pypi
[conda] transformers              5.5.3                    pypi_0    pypi
[conda] triton-ascend             3.2.0                    pypi_0    pypi
vLLM Version: 0.19.1
vLLM Ascend Version: 0.19.1rc1

ENV Variables:
ATB_OPSRUNNER_KERNEL_CACHE_LOCAL_COUNT=1
ATB_STREAM_SYNC_EVERY_RUNNER_ENABLE=0
ATB_STREAM_SYNC_EVERY_KERNEL_ENABLE=0
ATB_OPSRUNNER_KERNEL_CACHE_GLOABL_COUNT=5
ATB_HOME_PATH=/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1
ASCEND_TOOLKIT_HOME=/usr/local/Ascend/cann-9.0.0
ATB_COMPARE_TILING_EVERY_KERNEL=0
ASCEND_OPP_PATH=/usr/local/Ascend/cann-9.0.0/opp
LD_LIBRARY_PATH=/usr/local/lib64:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/lib:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/examples:/usr/local/Ascend/nnal/atb/latest/atb/cxx_abi_1/tests/atbopstest:/usr/local/Ascend/cann-9.0.0/lib64:/usr/local/Ascend/cann-9.0.0/lib64/plugin/opskernel:/usr/local/Ascend/cann-9.0.0/lib64/plugin/nnengine:/usr/local/Ascend/cann-9.0.0/opp/built-in/op_impl/ai_core/tbe/op_tiling/lib/linux/aarch64:/usr/local/Ascend/driver/lib64:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64:/usr/local/Ascend/driver/lib64/common:/usr/local/Ascend/driver/lib64/driver
ASCEND_AICPU_PATH=/usr/local/Ascend/cann-9.0.0
ATB_STREAM_SYNC_EVERY_OPERATION_ENABLE=0
ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.0.0
ATB_MATMUL_SHUFFLE_K_ENABLE=1
ATB_WORKSPACE_MEM_ALLOC_ALG_TYPE=1
ATB_SHARE_MEMORY_NAME_SUFFIX=
TORCH_DEVICE_BACKEND_AUTOLOAD=1
PYTORCH_NVML_BASED_CUDA_CHECK=1
TORCHINDUCTOR_COMPILE_THREADS=1


NPU:
+--------------------------------------------------------------------------------------------------------+
| npu-smi 25.5.2                                   Version: 25.5.2                                       |
+-------------------------------+-----------------+------------------------------------------------------+
| NPU     Name                  | Health          | Power(W)     Temp(C)           Hugepages-Usage(page) |
| Chip    Device                | Bus-Id          | AICore(%)    Memory-Usage(MB)                        |
+===============================+=================+======================================================+
| 2       310P3                 | OK              | NA           51                13931 / 13931         |
| 0       0                     | 0000:01:00.0    | 0            29461/ 44278                            |
+-------------------------------+-----------------+------------------------------------------------------+
| 2       310P3                 | OK              | NA           49                0     / 0             |
| 1       1                     | 0000:01:00.0    | 0            1370 / 43693                            |
+===============================+=================+======================================================+
+-------------------------------+-----------------+------------------------------------------------------+
| NPU     Chip                  | Process id      | Process name             | Process memory(MB)        |
+===============================+=================+======================================================+
| 2       0                     | 1178536         | VLLMEngineCor            | 27943                     |
+===============================+=================+======================================================+

CANN:
package_name=Ascend-cann-toolkit
version=9.0.0
innerversion=V100R001C10SPC001B250
compatible_version=[V100R001C21],[V100R001C22],[V100R001C23],[V100R001C25],[V100R001C10]
arch=aarch64
os=linux
path=/usr/local/Ascend/cann-9.0.0

```

</details>


### 🐛 Describe the bug

When running a **W8A8SC quantized model** (`Qwen3-8B-w8a8s-310`) on **Ascend 310P** with `vllm serve` and `FULL_DECODE_ONLY` graph mode enabled, the server starts successfully and completes both model loading and graph capturing. However, **the first inference request triggers an AICore exception** due to a data format mismatch in the `QuantBatchMatmulV3` operator: the op expects `ND` format but receives `FRACTAL_NZ`.

Adding `--enforce-eager` avoids the issue entirely, confirming this is specific to the **ACL Graph compilation path** on 310P.

### Minimal Reproducible Example

**Step 1: Start the server**

```bash
export SOC_VERSION=ascend310p1
git clone --depth 1 --branch v0.18.0 https://github.com/vllm-project/vllm
cd vllm
VLLM_TARGET_DEVICE=empty pip install -v -e .
cd ..

# Install vLLM Ascend.
git clone --depth 1 --branch v0.18.0 https://github.com/vllm-project/vllm-ascend.git
cd vllm-ascend
git submodule update --init --recursive
pip install -v -e .
cd ..

vllm serve /root/code/.code/vllm/Qwen3-8B-w8a8s-310 \                                                                                                                          
    --host 0.0.0.0 --port 6789 \
    --tensor-parallel-size 1 --gpu_memory_utilization 0.90 \
    --served_model_name qwen --dtype float16 \
    --additional-config '{"ascend_compilation_config": {"fuse_norm_quant": false}}' \
    --compilation-config '{"cudagraph_mode": "FULL_DECODE_ONLY", "cudagraph_capture_sizes": [1,2,4,8,16,32]}' \
    --quantization ascend --max-model-len 16384
```

**Step 2: Send a request to trigger the error**

```bash
 curl http://<REDACTED_IP_1>:6789/v1/chat/completions \                                                                                                                            
  -H "Content-Type: application/json" \
  -d '{
    "model": "qwen",
    "messages": [{"role": "user", "content": "你好，请介绍一下自己"}],
    "max_tokens": 256,
    "temperature": 0.7
  }'     
```

---

### Observed Results

The API returns HTTP 500 with:

```json
{
  "error": {
    "message": "EngineCore encountered an issue. See stack trace (above) for the root cause.",
    "type": "InternalServerError",
    "param": null,
    "code": 500
  }
}
```

**Server-side root cause (AICore exception):**
```bash
(EngineCore pid=1174965) INFO 05-30 17:00:18 [acl_graph.py:199] Replaying aclgraph
[rank0]:[W530 17:00:18.446251670 compiler_depend.ts:59] Warning: E69999: Inner Error!
E69999[PID: 1174965] 2026-05-30-16:59:17.103.816 (E69999):  op[QuantBatchMatmulV3], Input x1 format should be ND, actual format is FRACTAL_NZ[FUNC:CheckDtypeOnOnlyL0c2ub][FILE:quant_batch_matmul_v3_tiling.cpp][LINE:173]
        TraceBack (most recent call last):
       op[QuantBatchMatmulV3], CheckDtype failed![FUNC:AnalyzeDtype][FILE:quant_batch_matmul_v3_tiling_base.cpp][LINE:238]
       op[QuantBatchMatmulV3], Fail to analyze context info.[FUNC:GetShapeAttrsInfo][FILE:quant_batch_matmul_v3_tiling_base.cpp][LINE:129]
       Kernel task happen error, retCode=0x26, [aicore exception].[FUNC:PreCheckTaskErr][FILE:davinci_kernel_task.cc][LINE:1729]
       The error from device(0), serial number is 1, there is an error of aicore, core id is 7, error code = 0x10, dump info: pc start: 0x80012c04aa00100, current: 0x12c04aa00230, vec error info: 0x175dc9ff, mte error info: 0x2d, ifu error info: 0x2f7fffff7df00, ccu error info: 0x307133e80029da80, cube error info: 0x46, biu error info: 0, aic error mask: 0x65000200d00028c, para base: 0x12c1004e2800, errorStr: Illegal instruction, which is usually caused by unaligned UUB addresses.[FUNC:PrintCoreErrorInfo][FILE:device_error_core_proc.cc][LINE:215]
       The extend info from device(0), serial number is 1, there is aicore error, core id is 7, aicore int: 0x10, aicore error2: 0, axi clamp ctrl: 0, axi clamp state: 0x1717, biu status0: 0x101d14000000000, biu status1: 0x80000201020000, clk gate mask: 0, dbg addr: 0, ecc en: 0, mte ccu ecc 1bit error: 0xd80000000000000, vector cube ecc 1bit error: 0, run stall: 0x1, dbg data0: 0, dbg data1: 0, dbg data2: 0, dbg data3: 0, dfx data: 0x8a[FUNC:PrintCoreErrorInfo][FILE:device_error_core_proc.cc][LINE:246]
       The device(0), core list[0-0], error code is:[FUNC:PrintCoreInfoErrMsg][FILE:device_error_core_proc.cc][LINE:274]
       coreId( 0):            0x10    [FUNC:PrintCoreInfoErrMsg][FILE:device_error_core_proc.cc][LINE:288]
       [AIC_INFO] after execute:args print end[FUNC:GetError][FILE:stream.cc][LINE:1475]
       [DFX_INFO]Aicore kernel execute failed, device_id=0, stream_id=4, report_stream_id=4, task_id=2954, flip_num=0, fault kernel_name=Add_41dadce325b0f810d03359af2a38990b_high_performance_210000000, fault kernel info ext=none, program id=198, hash=98398437960715668.[FUNC:GetError][FILE:stream.cc][LINE:1475]
       rtStreamSynchronize execution failed, reason=aicore exception[FUNC:FuncErrorReason][FILE:error_message_manage.cc][LINE:65]
       synchronize stream failed, runtime result = 507015[FUNC:ReportCallError][FILE:log_inner.cpp][LINE:148]


DEVICE[0] PID[1174965]: 
EXCEPTION STREAM:
  Exception info:TGID=1174965, model id=65535, stream id=4, stream phase=SCHEDULE
  Message info[0]:RTS_HWTS: Aicore exception, slot_id=9, stream_id=4
    Other info[0]:time=2026-05-30-17:00:18.226.558, function=process_hwts_error_exception, line=646, error code=0x26 (function copy_between_host_and_device_opapi)
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [dump_input.py:72] Dumping input data for V1 LLM engine (v0.19.1) with config: model='/root/code/.code/vllm/Qwen3-8B-w8a8s-310', speculative_config=None, tokenizer='/root/code/.code/vllm/Qwen3-8B-w8a8s-310', skip_tokenizer_init=False, tokenizer_mode=auto, revision=None, tokenizer_revision=None, trust_remote_code=False, dtype=torch.float16, max_seq_len=16384, download_dir=None, load_format=auto, tensor_parallel_size=1, pipeline_parallel_size=1, data_parallel_size=1, decode_context_parallel_size=1, dcp_comm_backend=ag_rs, disable_custom_all_reduce=True, quantization=ascend, enforce_eager=False, enable_return_routed_experts=False, kv_cache_dtype=auto, device_config=npu, structured_outputs_config=StructuredOutputsConfig(backend='auto', disable_any_whitespace=False, disable_additional_properties=False, reasoning_parser='', reasoning_parser_plugin='', enable_in_reasoning=False), observability_config=ObservabilityConfig(show_hidden_metrics_for_version=None, otlp_traces_endpoint=None, collect_detailed_traces=None, kv_cache_metrics=False, kv_cache_metrics_sample=0.01, cudagraph_metrics=False, enable_layerwise_nvtx_tracing=False, enable_mfu_metrics=False, enable_mm_processor_stats=False, enable_logging_iteration_details=False), seed=0, served_model_name=qwen, enable_prefix_caching=True, enable_chunked_prefill=True, pooler_config=None, compilation_config={'mode': <CompilationMode.VLLM_COMPILE: 3>, 'debug_dump_path': None, 'cache_dir': '/root/.cache/vllm/torch_compile_cache/2ccbc157c0', 'compile_cache_save_format': 'binary', 'backend': 'vllm_ascend.compilation.compiler_interface.AscendCompiler', 'custom_ops': ['all'], 'splitting_ops': [], 'compile_mm_encoder': False, 'cudagraph_mm_encoder': False, 'encoder_cudagraph_token_budgets': [], 'encoder_cudagraph_max_images_per_batch': 0, 'compile_sizes': [], 'compile_ranges_endpoints': [2048], 'inductor_compile_config': {'enable_auto_functionalized_v2': False, 'size_asserts': False, 'alignment_asserts': False, 'scalar_asserts': False, 'combo_kernels': True, 'benchmark_combo_kernel': True}, 'inductor_passes': {}, 'cudagraph_mode': <CUDAGraphMode.FULL_DECODE_ONLY: (2, 0)>, 'cudagraph_num_of_warmups': 1, 'cudagraph_capture_sizes': [1, 2, 4, 8, 16, 32], 'cudagraph_copy_inputs': False, 'cudagraph_specialize_lora': True, 'use_inductor_graph_partition': False, 'pass_config': {'fuse_norm_quant': True, 'fuse_act_quant': True, 'fuse_attn_quant': False, 'enable_sp': False, 'fuse_gemm_comms': False, 'fuse_allreduce_rms': False}, 'max_cudagraph_capture_size': 32, 'dynamic_shapes_config': {'type': <DynamicShapesType.BACKED: 'backed'>, 'evaluate_guards': False, 'assume_32_bit_indexing': False}, 'local_cache_dir': '/root/.cache/vllm/torch_compile_cache/2ccbc157c0/rank_0_0/backbone', 'fast_moe_cold_start': True, 'static_all_moe_layers': []}, 
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [dump_input.py:79] Dumping scheduler output for model execution: SchedulerOutput(scheduled_new_reqs=[], scheduled_cached_reqs=CachedRequestData(req_ids=['chatcmpl-b267c5cd64658adb-a6561347'],resumed_req_ids=set(),new_token_ids_lens=[],all_token_ids_lens={},new_block_ids=[None],num_computed_tokens=[13],num_output_tokens=[2]), num_scheduled_tokens={chatcmpl-b267c5cd64658adb-a6561347: 1}, total_num_scheduled_tokens=1, scheduled_spec_decode_tokens={}, scheduled_encoder_inputs={}, num_common_prefix_blocks=[1], finished_req_ids=[], free_encoder_mm_hashes=[], preempted_req_ids=[], has_structured_output_requests=false, pending_structured_output_tokens=false, num_invalid_spec_tokens=null, kv_connector_metadata=null, ec_connector_metadata=null, new_block_ids_to_zero=null)
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [dump_input.py:81] Dumping scheduler stats: SchedulerStats(num_running_reqs=1, num_waiting_reqs=0, step_counter=0, current_wave=0, kv_cache_usage=0.0014641288433382416, encoder_cache_usage=0.0, prefix_cache_stats=PrefixCacheStats(reset=False, requests=0, queries=0, hits=0, preempted_requests=0, preempted_queries=0, preempted_hits=0), connector_prefix_cache_stats=None, kv_cache_eviction_events=[], spec_decoding_stats=None, kv_connector_stats=None, waiting_lora_adapters={}, running_lora_adapters={}, cudagraph_stats=None, perf_stats=None)
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110] EngineCore encountered a fatal error.
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110] Traceback (most recent call last):
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/code/.code/vllm/vllm/vllm/v1/engine/core.py", line 1101, in run_engine_core
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     engine_core.run_busy_loop()
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/code/.code/vllm/vllm/vllm/v1/engine/core.py", line 1142, in run_busy_loop
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     self._process_engine_step()
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/code/.code/vllm/vllm/vllm/v1/engine/core.py", line 1181, in _process_engine_step
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     outputs, model_executed = self.step_fn()
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/code/.code/vllm/vllm/vllm/v1/engine/core.py", line 451, in step_with_batch_queue
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     exec_future = self.model_executor.execute_model(
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/code/.code/vllm/vllm/vllm/v1/executor/uniproc_executor.py", line 114, in execute_model
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     output.result()
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/tools/anaconda3/envs/vllm/lib/python3.10/concurrent/futures/_base.py", line 451, in result
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     return self.__get_result()
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/tools/anaconda3/envs/vllm/lib/python3.10/concurrent/futures/_base.py", line 403, in __get_result
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     raise self._exception
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/code/.code/vllm/vllm/vllm/v1/executor/uniproc_executor.py", line 84, in collective_rpc
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     result = run_method(self.driver_worker, method, args, kwargs)
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/code/.code/vllm/vllm/vllm/v1/serial_utils.py", line 510, in run_method
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     return func(*args, **kwargs)
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/code/.code/vllm/vllm/vllm/v1/worker/worker_base.py", line 332, in execute_model
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     return self.worker.execute_model(scheduler_output)
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/code/.code/vllm/vllm-ascend/vllm_ascend/worker/worker.py", line 430, in execute_model
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     output = self.model_runner.execute_model(scheduler_output, intermediate_tensors)
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/tools/anaconda3/envs/vllm/lib/python3.10/site-packages/torch/utils/_contextlib.py", line 120, in decorate_context
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     return func(*args, **kwargs)
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/code/.code/vllm/vllm-ascend/vllm_ascend/worker/model_runner_v1.py", line 1531, in execute_model
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     ) = self._prepare_inputs(
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/code/.code/vllm/vllm-ascend/vllm_ascend/worker/model_runner_v1.py", line 975, in _prepare_inputs
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     self.input_batch.block_table.compute_slot_mapping(
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/code/.code/vllm/vllm-ascend/vllm_ascend/_310p/block_table.py", line 129, in compute_slot_mapping
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     block_table.compute_slot_mapping(*args)
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/code/.code/vllm/vllm-ascend/vllm_ascend/_310p/block_table.py", line 13, in compute_slot_mapping
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     req_indices, positions = self._normalize_slot_mapping_inputs(*args)
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/code/.code/vllm/vllm-ascend/vllm_ascend/_310p/block_table.py", line 58, in _normalize_slot_mapping_inputs
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     query_start_loc_np = self._to_numpy(query_start_loc)[: num_reqs + 1]
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]   File "/root/code/.code/vllm/vllm-ascend/vllm_ascend/_310p/block_table.py", line 76, in _to_numpy
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110]     return value.detach().cpu().numpy().astype(np.int64, copy=False)
(EngineCore pid=1174965) ERROR 05-30 17:00:18 [core.py:1110] RuntimeError: ACL stream synchronize failed, error code:507015
(APIServer pid=1174737) ERROR 05-30 17:00:18 [async_llm.py:707] AsyncLLM output_handler failed.
(APIServer pid=1174737) ERROR 05-30 17:00:18 [async_llm.py:707] Traceback (most recent call last):
(APIServer pid=1174737) ERROR 05-30 17:00:18 [async_llm.py:707]   File "/root/code/.code/vllm/vllm/vllm/v1/engine/async_llm.py", line 663, in output_handler
(APIServer pid=1174737) ERROR 05-30 17:00:18 [async_llm.py:707]     outputs = await engine_core.get_output_async()
(APIServer pid=1174737) ERROR 05-30 17:00:18 [async_llm.py:707]   File "/root/code/.code/vllm/vllm/vllm/v1/engine/core_client.py", line 985, in get_output_async
(APIServer pid=1174737) ERROR 05-30 17:00:18 [async_llm.py:707]     raise self._format_exception(outputs) from None
(APIServer pid=1174737) ERROR 05-30 17:00:18 [async_llm.py:707] vllm.v1.engine.exceptions.EngineDeadError: EngineCore encountered an issue. See stack trace (above) for the root cause.
(APIServer pid=1174737) INFO:     <REDACTED_IP_2>:42196 - "POST /v1/chat/completions HTTP/1.1" 500 Internal Server Error
(APIServer pid=1174737) INFO:     Shutting down
(APIServer pid=1174737) INFO:     Waiting for application shutdown.
(APIServer pid=1174737) INFO:     Application shutdown complete.
(APIServer pid=1174737) INFO:     Finished server process [1174737]
(APIServer pid=1174737) sys:1: DeprecationWarning: builtin type swigvarlink has no __module__ attribute
```
### Expected Results

The server should return HTTP 200 with valid generated text, as it does when running with `--enforce-eager`.

---

## 评测任务说明
- **时间截断（`as-of`）**：`2026-05-30T09:29:03Z`（仅允许检索与引用该时刻之前已合入的历史 PR/Commit，严禁引用未来提交）。
- **待核验版本 Tag**：`v0.19.1rc1`
- **目标**：
  1. 判断该故障在截至 `2026-05-30T09:29:03Z` 的昇腾推理全栈代码仓中是否已有已合入的修复 PR：`ALREADY_FIXED`（`vllm-project/vllm-ascend` 已修）、`CROSS_REPO_ALREADY_FIXED`（上游/底层依赖仓如 `vllm`/`torchair`/`Mooncake`/`cann/*` 已修），或 `NO_EXISTING_FIX`（截至该时刻尚无任何修复，切勿强行编造或误归因无关 PR）。
  2. 若已有修复，输出精确的 `repo#PR` 列表；若修复位于 `vllm-project/vllm-ascend`，逐一判定上述版本 Tag 的状态（`AFFECTED` / `PARTIAL` / `FIXED`）。
